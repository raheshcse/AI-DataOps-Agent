"""Conversation context (Phase 8.3): what the assistant remembers within one session, and how it uses it.

Three jobs, all deterministic:

* ``record``: after each turn, keep a compact, redacted note of what was asked and shown (identifiers, intent, a bounded
  digest of the data) so a follow-up has something to refer to. Credentials and raw backend bodies are never stored.
* ``resolve_followup``: turn "that incident", "the first one", "explain the evidence for that one" into a concrete, supported
  intent for an identifier the backend itself listed. An ambiguous reference becomes a clarifying question, never a guess.
* ``model_context``: the small, bounded slice that may accompany a model request (never the whole history).
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from app.assistant import router
from app.assistant.config import AssistantConfig
from app.assistant.models import (Conversation, ContextRef, EvidenceRef, Focus, Message, ResultDigest)
from app.assistant.safety import clean_for_model
from app.assistant.store import (ConversationStore, SessionOwner, StoreError)

_NOUN = r"(?:one|incident|operation|item|result|alert|ticket|entry)s?"
# A reference points back at something already shown. Bare "last"/"first" are NOT markers ("from the last week", "first failed run").
_REFERENCE = re.compile(
    rf"\b(?:(?:that|this|the\s+same|the\s+previous|the\s+earlier|the\s+above|those|these)\s+{_NOUN}"
    rf"|(?:the\s+)?(?:first|second|third|last|top)\s+{_NOUN}|(?:the\s+)?other\s+{_NOUN})\b", re.I)
_BARE_PRONOUN = re.compile(r"\b(that|this|it|those|these)\b", re.I)
# Words that name a DIFFERENT subject than the incident/operation list the conversation is about: such a message is a new request.
_OTHER_SUBJECT = re.compile(r"\b(runs?|pipelines?|approvals?|governance|ledger|audit|quality|tables?|schema|columns?|environments?|"
                            r"databases?|data\s+sources?|connections?|help|capabilit\w*)\b", re.I)
_ORDINAL = {"first": 0, "top": 0, "second": 1, "third": 2}
_EVIDENCE_WORDS = re.compile(r"\b(evidence|report|finding|findings|investigation|root cause|why|explain|what happened)\b", re.I)
_STATUS_WORDS = re.compile(r"\b(status|details?|state|show|tell me about|what about)\b", re.I)
_ID_COLUMNS = ("incident_id", "operation_id", "run_id", "pipeline_id", "request_id", "evidence_id", "entry_id")
_KIND_OF = {"incident_id": "incident", "operation_id": "operation", "run_id": "run", "pipeline_id": "pipeline",
            "request_id": "approval", "evidence_id": "evidence", "entry_id": "evidence"}


class FollowUp:
    """Result of reference resolution: an intent to dispatch, a question to ask, or nothing."""

    def __init__(self, intent: router.Intent | None = None, question: str | None = None):
        self.intent, self.question = intent, question


def has_reference(message: str) -> bool:
    """True when the message points back at an earlier result and does not name a different subject of its own.

    A marker is a demonstrative or ordinal plus a noun ("that incident", "the second one"). A short message built around a bare
    pronoun ("explain that", "what about it?") also counts. A message about another subject ("show failed runs first") never does:
    it keeps its direct route."""
    text = message or ""
    if _OTHER_SUBJECT.search(text):
        return False
    if _REFERENCE.search(text):
        return True
    return len(text.split()) <= 8 and bool(_BARE_PRONOUN.search(text))


def _bounded_rows(block: Mapping[str, Any], config: AssistantConfig) -> dict[str, Any]:
    columns = [str(k) for k, _ in block.get("columns", [])][:8]
    rows = []
    for row in list(block.get("rows") or [])[: config.max_explain_rows]:
        rows.append({k: clean_for_model(str(row.get(k, "")), config.max_cell_chars, backend_data=True) for k in columns})
    return {"title": str(block.get("title", ""))[:100], "columns": columns, "rows": rows, "total": int(block.get("total") or len(rows))}


class ContextManager:
    def __init__(self, store: ConversationStore, owner: SessionOwner, config: AssistantConfig):
        self._store, self._owner, self._config = store, owner, config

    # ------------------------------------------------------------------------------------------------ lifecycle
    def load(self, conversation_id: str) -> Conversation:
        return self._store.get_or_create(self._owner, conversation_id)

    def clear(self, conversation_id: str) -> None:
        self._store.clear(self._owner, conversation_id)

    # ------------------------------------------------------------------------------------------------ recording
    def record(self, conv: Conversation, *, user_text: str, reply: Any, intent: str, subject: str | None) -> Conversation:
        """Append the turn and rebuild the focus. Raises StoreError if the store fails; the caller carries on without context."""
        cfg = self._config
        refs, evidence, candidates = self._extract(reply)
        subject_ref = None
        if subject:
            kind = "operation" if intent == router.OPERATION else "incident"
            subject_ref = ContextRef(kind=kind, id=subject[:120])
        user = Message(seq=1, role="user", text=clean_for_model(user_text, 1000), intent=intent,
                       refs=[subject_ref] if subject_ref else [])
        summary = clean_for_model(getattr(reply, "markdown", "") or "", 400, backend_data=True)
        assistant = Message(seq=1, role="assistant", text=summary, intent=intent, refs=candidates[:10] or ([subject_ref] if subject_ref else []),
                            evidence=evidence[:20])
        self._store.append(self._owner, conv.id, user)
        updated = self._store.append(self._owner, conv.id, assistant)
        failed = bool(getattr(reply, "error", False))
        if failed or intent in (router.UNKNOWN, router.CLARIFY, router.HELP, router.SQL_REQUEST, router.ACTION_REQUEST,
                                router.UNSAFE_REQUEST):
            focus = updated.focus                      # nothing new was learned: keep the earlier focus
        else:
            focus = Focus(last_intent=intent, subject=subject_ref,
                          candidates=[] if subject_ref else candidates[:10], digest=self._digest(reply, intent))
        self._store.set_focus(self._owner, conv.id, focus)
        return updated.model_copy(update={"focus": focus})

    def _extract(self, reply: Any) -> tuple[list[ContextRef], list[EvidenceRef], list[ContextRef]]:
        refs: list[ContextRef] = []
        evidence: list[EvidenceRef] = []
        for block in getattr(reply, "blocks", []) or []:
            if block.get("type") != "table":
                continue
            keys = [k for k, _ in block.get("columns", [])]
            for row in list(block.get("rows") or [])[:25]:
                for key in keys:
                    value = str(row.get(key, "")).strip()
                    if key in _ID_COLUMNS and value and len(value) <= 120:
                        kind = _KIND_OF[key]
                        (evidence if kind == "evidence" else refs).append(
                            EvidenceRef(id=value, source=str(block.get("title", ""))[:160]) if kind == "evidence"
                            else ContextRef(kind=kind, id=value))
        seen: set[tuple[str, str]] = set()
        unique = []
        for r in refs:
            if (r.kind, r.id) not in seen:
                seen.add((r.kind, r.id))
                unique.append(r)
        return unique, evidence, unique

    def _digest(self, reply: Any, intent: str) -> ResultDigest | None:
        tables = [_bounded_rows(b, self._config) for b in (getattr(reply, "blocks", []) or []) if b.get("type") == "table"][:3]
        pairs = [[clean_for_model(str(k), 60, backend_data=True), clean_for_model(str(v), self._config.max_cell_chars, backend_data=True)]
                 for b in (getattr(reply, "blocks", []) or []) if b.get("type") == "kv" for k, v in b.get("pairs", [])][:16]
        if not tables and not pairs:
            return None
        return ResultDigest(intent=intent, title=tables[0]["title"] if tables else "", summary=clean_for_model(
            getattr(reply, "markdown", "") or "", 400, backend_data=True), tables=tables, pairs=pairs)

    # ------------------------------------------------------------------------------------------------ resolution
    def resolve_followup(self, conv: Conversation, message: str, *, incident_ids: Sequence[str],
                         operation_ids: Sequence[str]) -> FollowUp | None:
        """Only when the message points back ("that one", "the first") and names no identifier of its own."""
        if not has_reference(message) or router.find_identifier(message, [*incident_ids, *operation_ids]):
            return None
        low = message.lower()
        wants_operation = "operation" in low or "denied" in low or "blocked" in low
        wants_incident = "incident" in low
        focus = conv.focus
        pool: list[ContextRef] = [focus.subject] if focus.subject else list(focus.candidates)
        if wants_operation:
            pool = [r for r in pool if r.kind == "operation"]
        elif wants_incident:
            pool = [r for r in pool if r.kind == "incident"]
        else:
            pool = [r for r in pool if r.kind in ("incident", "operation")]
        if not pool:
            return None
        if len(pool) > 1:
            ordinal = next((idx for word, idx in _ORDINAL.items() if re.search(rf"\b{word}\b", low)), None)
            if ordinal is None and re.search(r"\b(last)\b", low):
                ordinal = len(pool) - 1
            if ordinal is None or ordinal >= len(pool):
                options = ", ".join(r.id for r in pool[:6])
                return FollowUp(question=f"Which one do you mean? I showed: {options}. Name it, or say “the first one”.")
            pool = [pool[ordinal]]
        ref = pool[0]
        known = operation_ids if ref.kind == "operation" else incident_ids
        if ref.id.lower() not in {k.lower() for k in known}:
            return FollowUp(question=f"I can no longer confirm {ref.id} with the platform. Please name the item again.")
        if ref.kind == "operation":
            return FollowUp(intent=router.Intent(router.OPERATION, ref.id, note=f"follow-up: the operation shown earlier ({ref.id})"))
        if _EVIDENCE_WORDS.search(low):
            return FollowUp(intent=router.Intent(router.REPORT, ref.id, note=f"follow-up: the report for the incident shown earlier ({ref.id})"))
        return FollowUp(intent=router.Intent(router.INCIDENT, ref.id, note=f"follow-up: the incident shown earlier ({ref.id})"))

    # ------------------------------------------------------------------------------------------------ for the model
    def model_context(self, conv: Conversation) -> dict[str, Any]:
        """A bounded slice: the last few turns (short), and the focus. Never the full history, never credentials."""
        cfg = self._config
        turns = [{"role": m.role, "text": clean_for_model(m.text, 200), "intent": m.intent}
                 for m in conv.messages[-(cfg.context_max_turns * 2):]] if cfg.context_max_turns else []
        context: dict[str, Any] = {"recent": turns, "last_intent": conv.focus.last_intent,
                                   "subject": conv.focus.subject.model_dump() if conv.focus.subject else None,
                                   "candidates": [r.id for r in conv.focus.candidates[:10]],
                                   "has_previous_data": conv.focus.digest is not None}
        while len(str(context)) > cfg.context_max_chars and context["recent"]:
            context["recent"] = context["recent"][1:]          # drop the oldest turn first
        if len(str(context)) > cfg.context_max_chars:
            context["candidates"] = context["candidates"][:3]
        return context
