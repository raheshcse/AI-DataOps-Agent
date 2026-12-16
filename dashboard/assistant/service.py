"""The assistant service (Phase 8): one entry point the chat view calls.

``respond`` runs: open context → hybrid routing → the EXISTING engine (read-only backend calls, unchanged) → optional grounded
explanation → record context → annotate the reply with how it was produced. Every model or store failure degrades to the
deterministic assistant; none can stop a question from being answered. No code path here can call a write endpoint: the only
backend access is :func:`dashboard.chat_engine.answer`, whose handlers are the Phase 7.8 ones.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from typing import Any, Callable

from dashboard import chat_engine as engine
from dashboard import chat_router as router
from dashboard.assistant.classifier import Decision, HybridRouter
from dashboard.assistant.config import AssistantConfig, load_assistant_config
from dashboard.assistant.context import ContextManager
from dashboard.assistant.egress import egress_failures
from dashboard.assistant.explain import ExplanationRejected, explain
from dashboard.assistant.models import Conversation, TokenUsage
from dashboard.assistant.provider import AssistantLLMError, AssistantModel
from dashboard.assistant.redaction import redact_secrets
from dashboard.assistant.store import ConversationStore, SessionOwner, StoreError, open_store
from dashboard.assistant.usage import UsageMeter

_INVISIBLE = re.compile("[\u200b-\u200f\u2028\u2029\u2060\ufeff]")


def _normalise(text: str | None) -> str:
    """NFKC (full-width and compatibility forms become ordinary text) and no invisible characters, BEFORE any screening, so that
    ``ＳＥＬＥＣＴ`` or ``cur\u200bl`` cannot slip past the deterministic refusals."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text or ""))


# One meter per server process so the daily limit holds across browser sessions.
_PROCESS_METERS: dict[int, UsageMeter] = {}


def process_meter(config: AssistantConfig) -> UsageMeter:
    key = hash((config.max_tokens_per_day, config.max_cost_per_day_usd, config.max_tokens_per_session, config.max_requests_per_session))
    return _PROCESS_METERS.setdefault(key, UsageMeter(config))


class AssistantService:
    def __init__(self, config: AssistantConfig | None = None, *, store: ConversationStore | None = None,
                 owner: SessionOwner | None = None, model: AssistantModel | None = None, meter: UsageMeter | None = None):
        self.config = config or load_assistant_config()
        self.owner = owner or SessionOwner.new()
        self.meter = meter or process_meter(self.config)
        self.store = store or open_store("session", ttl_seconds=self.config.context_ttl_seconds)
        self.model = model if model is not None else (AssistantModel(self.config, self.meter) if self.config.ready else None)
        self.context = ContextManager(self.store, self.owner, self.config)
        self.router = HybridRouter(self.config, self.model)

    @property
    def session_id(self) -> str:
        return self.owner.id

    def clear(self, conversation_id: str) -> None:
        """Forget one conversation's context. Deliberately does NOT touch the usage meter: clearing must not reset a budget."""
        try:
            self.context.clear(conversation_id)
        except StoreError:
            pass

    def close(self) -> None:
        """The browser session has ended: drop this session's context and its usage counters. Daily totals are untouched."""
        try:
            self.store.purge_expired()
        except StoreError:
            pass
        self.meter.forget(self.session_id)

    def _housekeeping(self) -> None:
        """Opportunistic cleanup on every turn, scoped to THIS session's store and to sessions already idle past the context TTL."""
        try:
            self.store.purge_expired()
        except StoreError:
            pass
        self.meter.prune_idle(float(self.config.context_ttl_seconds))

    def status(self) -> str:
        return self.config.status

    # -------------------------------------------------------------------------------------------------
    def respond(self, client: Any, text: str, *, conversation_id: str, poll_seconds: float = 20.0,
                on_status: Callable[[str], None] | None = None, sleep: Callable[[float], None] | None = None) -> engine.Reply:
        if getattr(type(client), "IS_PLATFORM_CLIENT", False):       # a raw platform client: refuse (the governed facade is the only client the engine may use)
            raise TypeError("assistant requests must go through the governed dispatcher")
        self._housekeeping()
        red = redact_secrets(" ".join(_normalise(text).split()))       # redact BEFORE routing, storing or sending: a pasted secret goes nowhere
        message = red.text[: self.config.max_input_chars]
        ctx_state = "none"
        try:
            conv = self.context.load(conversation_id)
            ctx_state = "expired" if conv.status == "expired" else "used" if conv.focus.last_intent else "none"
        except StoreError:
            conv, ctx_state = Conversation(id=conversation_id, owner_id=self.owner.id.ljust(8, "0")), "unavailable"
        decisions: list[Decision] = []

        def route(msg: str, incident_ids, operation_ids) -> router.Intent:
            d = self.router.decide(msg, incident_ids=incident_ids, operation_ids=operation_ids, conv=conv,
                                   context=self.context, session_id=self.session_id)
            decisions.append(d)
            return d.intent

        hints = [r.id for r in ([conv.focus.subject] if conv.focus.subject else conv.focus.candidates)]
        kwargs: dict[str, Any] = {"poll_seconds": poll_seconds, "on_status": on_status, "route": route, "hints": hints}
        if sleep is not None:
            kwargs["sleep"] = sleep
        reply = engine.answer(client, message, **kwargs)
        d = decisions[0] if decisions else Decision(router.Intent(reply.intent), "deterministic")
        usage: list[TokenUsage] = list(d.usage)
        mode = d.mode
        fallback = d.fallback_reason

        if d.answer_from_previous:
            reply, extra, fb = self._from_previous(reply, conv, message)
            usage += extra
            if fb:
                fallback = fb
        elif (self.config.explain_enabled and self.model is not None and self.config.ready and not reply.error
              and reply.intent == router.REPORT):
            digest = self.context._digest(reply, reply.intent)           # noqa: SLF001 - same package
            if digest is not None:
                reply, extra, fb = self._explain(reply, digest, message)
                usage += extra
                fallback = fb or fallback

        subject = d.intent.subject if d.intent is not None else None
        if ctx_state != "unavailable":
            try:
                self.context.record(conv, user_text=message, reply=reply, intent=reply.intent, subject=subject)
            except StoreError:
                ctx_state = "unavailable"
        if red.changed:
            reply.blocks = [*reply.blocks, {"type": "notice", "tone": "warning", "title": "A credential-like value was removed",
                                            "body": "Part of your message looked like a secret (" + ", ".join(red.kinds) + "), so it was removed "
                                                    "before processing and is not stored or sent anywhere. Detection is pattern-based "
                                                    "and imperfect: do not paste passwords, keys or connection strings into this chat."}]
        reply.assistant = {"mode": mode if not (mode == "model" and fallback and reply.error) else "fallback",
                           "fallback_reason": fallback, "correlation_id": d.correlation_id, "context": ctx_state,
                           "usage": [u.model_dump() for u in usage], "injection_markers": len(d.injection_markers), "redacted": list(red.kinds),
                           "context_used": d.context_used}
        dispatches = getattr(client, "dispatches", None)
        if isinstance(dispatches, list):             # codes only: which capability, what governance decided, how the evidence stands
            reply.assistant["governance"] = [{"capability": x.capability_id, "outcome": x.outcome, "evidence": x.evidence,
                                              "reasons": list(x.reasons)[:3]} for x in dispatches][-20:]
        return reply

    # -------------------------------------------------------------------------------------------------
    def _from_previous(self, reply: engine.Reply, conv: Conversation, message: str):
        digest = conv.focus.digest
        if digest is None:
            return reply, [], "no_previous_data"
        usage: list[TokenUsage] = []
        fb = None
        blocked = egress_failures(digest.model_dump() if hasattr(digest, "model_dump") else digest)
        if blocked:
            fb = "egress_blocked:" + blocked[0]
        elif self.config.explain_enabled and self.model is not None and self.config.ready:
            try:
                answer, blocks, call = explain(self.model, self.config, digest, message, session_id=self.session_id)
                reply.markdown, reply.blocks = answer, blocks
                return reply, [call.usage], None
            except AssistantLLMError as exc:
                fb = exc.kind
            except ExplanationRejected as exc:
                fb = f"explanation_rejected:{exc.reason}"
        reply.markdown = (f"Here is the data I showed earlier ({digest.title or digest.intent}). I answer follow-ups from it only when "
                          "the optional explanation feature is on.")
        reply.blocks = [{"type": "table", "title": t.get("title", ""), "columns": [(c, c) for c in t.get("columns", [])],
                         "rows": t.get("rows", []), "total": t.get("total", 0), "note": ""} for t in digest.tables]
        if digest.pairs:
            reply.blocks.append({"type": "kv", "title": digest.title or "Earlier result", "pairs": [tuple(p) for p in digest.pairs]})
        return reply, usage, fb

    def _explain(self, reply: engine.Reply, digest, message: str):
        blocked = egress_failures(digest.model_dump() if hasattr(digest, "model_dump") else digest)
        if blocked:                                          # AGT-PN-07: nothing goes to the provider
            return reply, [], "egress_blocked:" + blocked[0]
        try:
            answer, blocks, call = explain(self.model, self.config, digest, message, session_id=self.session_id)  # type: ignore[arg-type]
        except AssistantLLMError as exc:
            return reply, [], exc.kind
        except ExplanationRejected as exc:
            reply.blocks = [*reply.blocks, {"type": "notice", "tone": "info", "title": "Explanation not shown",
                                            "body": "An AI-written explanation was produced but did not pass the evidence checks, so it is not shown."}]
            return reply, [], f"explanation_rejected:{exc.reason}"
        reply.blocks = [*reply.blocks, *blocks]
        reply.markdown = f"{reply.markdown}\n\n{answer}"
        return reply, [call.usage], None
