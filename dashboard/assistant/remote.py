"""The dashboard's thin client of the CENTRAL assistant service (Phase 10.1).

In server mode (``PLATFORM_ASSISTANT_MODE=server``) the dashboard sends the user's message to ``POST /api/v1/assistant/conversations/{id}/messages``
and renders the typed blocks that come back. It contains no language-model code, no provider, no classifier and no redaction rules of its own:
those live in ``app.assistant`` on the server. It never reads a block's text to find a remediation or an approval: it uses the typed blocks.

This module only converts the server's blocks to the dashboard's existing card types; it holds no authority and calls no endpoint itself
(the caller passes the client).
"""

from __future__ import annotations

import uuid
from typing import Any, Mapping

from dashboard import chat_engine as engine
from dashboard import config
from dashboard import remediation
from dashboard.http_core import Problem

MODE_ENV = "PLATFORM_ASSISTANT_MODE"           # "server" opts in; anything else keeps the in-process (local) assistant


def _pairs(points: list[Any]) -> list[tuple[str, str]]:
    out = []
    for p in points:
        head, sep, tail = str(p).partition(": ")
        out.append((head, tail) if sep else ("", str(p)))
    return out


def _notice(tone: str, title: str, body: str) -> dict[str, Any]:
    return {"type": "notice", "tone": tone, "title": title, "body": body}


def convert(blocks: list[Mapping[str, Any]], text: str) -> tuple[str, list[dict[str, Any]], bool]:
    """(markdown, ui blocks, is_error) from the server's typed blocks. Status wording comes from the server's blocks, never from guesses here."""
    md: list[str] = []
    ui: list[dict[str, Any]] = []
    error = False
    finding: Mapping[str, Any] | None = None
    incident_id = ""
    for b in blocks:
        kind = b.get("type")
        if kind == "text":
            md.append(str(b.get("text") or ""))
        elif kind == "summary":
            ui.append({"type": "kv", "title": b.get("title"), "pairs": _pairs(list(b.get("points") or []))})
        elif kind == "finding":
            finding = b.get("finding") if isinstance(b.get("finding"), Mapping) else None
            f = b.get("finding") or {}
            ui.append({"type": "kv", "title": "Finding", "pairs": [(str(k), str(v)) for k, v in f.items() if not isinstance(v, (list, dict))][:12]})
        elif kind == "evidence":
            items = list(b.get("items") or [])
            cols = [(k, k.replace("_", " ").title()) for k in ("evidence_id", "tool", "status", "severity", "summary")]
            ui.append({"type": "table", "title": "Evidence", "columns": cols, "rows": items, "total": len(items)})
        elif kind == "table":
            cols = [(str(c), str(c).replace("_", " ").title()) for c in b.get("columns") or []]
            rows = [dict(zip([c for c, _ in cols], r)) for r in b.get("rows") or []]
            ui.append({"type": "table", "title": b.get("title"), "columns": cols, "rows": rows, "total": b.get("total") or len(rows)})
        elif kind == "remediation_preview":
            incident_id = str(b.get("incident_id") or "")
            card = remediation.draft_card("suggest a fix", remediation.classify("fix the data"), incident_id=incident_id, finding=finding)
            ui.append(card)
        elif kind in ("approval_status", "execution_status", "verification_result"):
            ui.append(_notice("info", {"approval_status": "Approval", "execution_status": "Execution", "verification_result": "Verification"}[kind],
                              str(b.get("plain") or "")))
        elif kind == "explanation":
            ai = bool(b.get("ai_generated"))
            lines = [f"{label}: {x.get('statement')} [{', '.join(x.get('refs') or [])}]" for label, group in
                     (("Observed", b.get("observed")), ("Derived", b.get("derived")), ("Possible (not established)", b.get("hypotheses"))) for x in group or []]
            if b.get("missing_evidence"):
                lines.append("Missing evidence: " + "; ".join(b["missing_evidence"]))
            if b.get("recommendations"):
                lines.append("For a person to consider: " + "; ".join(b["recommendations"]))
            ui.append(_notice("info", "AI-generated explanation (secondary to the platform's records)" if ai else "Recorded facts (no AI wording)",
                              "\n".join([str(b.get("answer") or ""), *lines, *([str(b["note"])] if b.get("note") else [])])))
            ui.append({"type": "kv", "title": "Evidence", "pairs": [(str(e.get("id")), str(e.get("text"))) for e in (b.get("evidence") or [])[:20]]})
        elif kind == "incident_created":
            ui.append({"type": "kv", "title": "Incident created", "pairs": [("incident id", str(b.get("incident_id"))), ("status", str(b.get("status"))),
                                                                              ("title", str(b.get("title")))]})
        elif kind == "incident_draft":
            d = b.get("draft") or {}
            ui.append({"type": "kv", "title": "Incident draft (not created)", "pairs": [(str(k), str(v)) for k, v in d.items()]})
        elif kind == "warning":
            ui.append(_notice("warning", "Note", str(b.get("text") or "")))
        elif kind == "error":
            error = True
            ui.append(_notice("danger", str(b.get("code") or "error"), str(b.get("message") or "")))
    return "\n\n".join(m for m in md if m) or ("" if ui else text), ui, error


def _problem_reply(problem: Problem) -> engine.Reply:
    body = {"unauthenticated": "The dashboard's credential was rejected.", "forbidden": "The dashboard's role may not use the assistant.",
            "rate_limited": "Too many messages. Try again shortly.", "unreachable": "The assistant service could not be reached.",
            "timeout": "The assistant service did not answer in time."}.get(problem.kind, "The assistant service could not answer.")
    return engine.Reply(markdown=body, error=True, blocks=[_notice("danger", "Assistant service", body)], intent="unknown")


def _not_isolated_reply() -> engine.Reply:
    body = ("The server-side assistant is not used from this dashboard: it signs in with ONE shared credential, so every person using it would "
            "share the same private conversations. Use the API with each person's own token, or, for single-user development only, set "
            "PLATFORM_ASSISTANT_SHARED_IDENTITY=acknowledged.")
    return engine.Reply(markdown=body, error=True, blocks=[_notice("warning", "Conversation isolation", body)], intent="unknown")


def _reply_from(got: Any, text: str) -> engine.Reply:
    msg = got.data.get("assistant_message") or {}
    markdown, blocks, error = convert(list(msg.get("blocks") or []), text)
    meta = msg.get("meta") or {}
    draft = next((b for b in msg.get("blocks") or [] if b.get("type") == "incident_draft"), None)
    return engine.Reply(markdown=markdown, blocks=blocks, intent=str(msg.get("intent") or "unknown"), error=error,
                        interpretation=f"central assistant: {msg.get('intent')}",
                        assistant={"mode": meta.get("mode"), "usage": [{"prompt_tokens": meta.get("tokens", 0), "completion_tokens": 0}] if meta.get("tokens") else [],
                                   "correlation_id": meta.get("correlation_id"), "server": True,
                                   "draft_message_id": msg.get("id") if draft else None,
                                   "server_conversation_id": (got.data.get("conversation") or {}).get("id")})


def respond_draft(client: Any, conversation: dict[str, Any], message_id: str, action: str) -> engine.Reply:
    """Confirm or discard an incident draft through the central service (an explicit user click; the server creates the incident)."""
    if not config.assistant_shared_identity_acknowledged():
        return _not_isolated_reply()
    got = client.assistant_draft_decision(str(conversation.get("server_id") or ""), message_id, action)
    if not got.ok or not isinstance(got.data, Mapping):
        return _problem_reply(got.problem or Problem("error", "no answer"))
    return _reply_from(got, action)


def respond(client: Any, text: str, conversation: dict[str, Any]) -> engine.Reply:
    """One turn through the central service. ``conversation`` is the dashboard's own record; its ``server_id`` is created on first use."""
    if not config.assistant_shared_identity_acknowledged():
        return _not_isolated_reply()
    if not conversation.get("server_id"):
        made = client.assistant_new_conversation()
        if not made.ok or not isinstance(made.data, Mapping):
            return _problem_reply(made.problem or Problem("error", "no conversation"))
        conversation["server_id"] = str(made.data["id"])
    key = uuid.uuid4().hex
    got = client.assistant_send_message(conversation["server_id"], text, idempotency_key=key)
    if not got.ok or not isinstance(got.data, Mapping):
        return _problem_reply(got.problem or Problem("error", "no answer"))
    return _reply_from(got, text)
