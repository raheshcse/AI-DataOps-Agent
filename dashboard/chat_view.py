"""The DataOps Assistant conversation view (Phase 7.8): history, bubbles, structured results, composer.

State lives in ``st.session_state`` only. There is no server-side conversation store in the platform API, so a
conversation survives page interactions in this browser session and is gone when the session ends; the screen says so.
Answers come from :mod:`dashboard.chat_engine` (real read-only API calls). Streaming is not offered because the backend
has no streaming endpoint: a status panel shows each step while the call runs, then the whole answer appears.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from html import escape
from typing import Any, Mapping

import streamlit as st

from dashboard import chat_engine as engine
from dashboard import chat_router as router
from dashboard import components as c
from dashboard import remediation, remediation_submit, runtime
from dashboard.assistant.dispatcher import governed_client
from dashboard.assistant.redaction import redact_secrets
from dashboard.assistant.service import AssistantService
from dashboard.assistant.config import load_assistant_config

STORE = "vsl_chat"
POLL_KEY = "vsl_chat_poll_seconds"
PENDING = "vsl_chat_pending"
INPUT_KEY = "vsl_chat_input"
MAX_MESSAGE = 1000
SUGGESTED = (router.PIPELINES, router.RUNS, router.QUALITY, router.INCIDENTS, router.OPERATIONS, router.APPROVALS,
             router.GOVERNANCE)


# ------------------------------------------------------------------------------------------------ store
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def store() -> dict[str, Any]:
    if STORE not in st.session_state:
        first = new_conversation_record()
        st.session_state[STORE] = {"active": first["id"], "conversations": {first["id"]: first}}
    return st.session_state[STORE]


def new_conversation_record() -> dict[str, Any]:
    return {"id": uuid.uuid4().hex[:8], "title": "New conversation", "created_at": _now(), "messages": []}


def active_conversation() -> dict[str, Any]:
    s = store()
    return s["conversations"].setdefault(s["active"], new_conversation_record())


def start_new() -> None:
    s = store()
    record = new_conversation_record()
    s["conversations"][record["id"]] = record
    s["active"] = record["id"]
    st.session_state["chat_history_pick"] = record["id"]     # the history radio must follow, or it would switch back


def suggested_prompts() -> list[str]:
    """Only prompts the router can answer, taken from the same capability table the router uses."""
    return [ask for kind, ask, _, _ in router.CAPABILITIES if kind in SUGGESTED]


# ------------------------------------------------------------------------------------------------ rendering
def _lifecycle(block: Mapping[str, Any]) -> None:
    cells = []
    active = int(block.get("stage", 0))
    for index, name in enumerate(engine.STAGES):
        tone = block.get("tone", "primary") if index == active else "neutral"
        if index:
            cells.append('<div class="vsl-flow-arrow" aria-hidden="true">→</div>')
        mark = "●" if index == active else ("✓" if index < active and active < 7 else "○")
        cells.append(f'<div class="vsl-stage" style="{c.tone_vars(tone)}"><div class="vsl-stage-icon" aria-hidden="true">'
                     f'{escape(mark)}</div><div class="vsl-stage-name">{escape(name)}</div></div>')
    st.markdown(f'<div class="vsl-flow" role="img" aria-label="Current stage: {escape(str(block.get("label")))}">'
                f'{"".join(cells)}</div>', unsafe_allow_html=True)
    st.markdown(c.badge_html(block.get("tone"), label=str(block.get("label"))), unsafe_allow_html=True)
    if block.get("detail"):
        st.caption(str(block["detail"]))


def _block(block: Mapping[str, Any], key: str, go: Any = None, client: Any = None) -> None:
    kind = block.get("type")
    if kind == "remediation":
        _remediation(block, key, go, client)
        return
    if kind == "table":
        rows = block.get("rows") or []
        total = int(block.get("total") or len(rows))
        renderers = {k: c.badge_cell for k in block.get("badge") or []}
        for k in ("created_at", "started_at", "expires_at", "recorded_at"):
            renderers.setdefault(k, c.time_cell)
        label = f"{block.get('title')} ({total})"
        with st.expander(label, expanded=total <= 6):
            c.table([tuple(col) for col in block["columns"]], rows, renderers=renderers)
            if total > len(rows):
                st.caption(f"Showing the first {len(rows)} of {total}. Open the section for the full list.")
    elif kind == "kv":
        st.markdown(f"**{escape(str(block.get('title')))}**")
        c.kv([tuple(p) for p in block["pairs"]])
    elif kind == "notice":
        tone = block.get("tone")
        (c.error_state if tone == "danger" else c.unavailable)(str(block.get("title")), str(block.get("body")))
    elif kind == "lifecycle":
        _lifecycle(block)
    elif kind == "steps":
        st.markdown(f"**{escape(str(block.get('title')))}**")
        st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(block.get("steps") or [], 1)))


REFRESHED = "vsl_remediation_refreshed"


def fetch_status(client: Any, operation_id: str) -> dict[str, Any] | None:
    """Re-read one operation (and its approval) from the backend through the governed dispatcher. A manual refresh only:
    there is no background polling. None when the backend could not be reached."""
    gov = governed_client(client)
    op = gov.operation(operation_id)
    if not op.ok or not isinstance(op.data, dict):
        return None
    approval = None
    if op.data.get("approval_request_id"):
        got = gov.approval(str(op.data["approval_request_id"]))
        approval = got.data if got.ok and isinstance(got.data, dict) else None
    return remediation.card_from_backend(op.data, approval)


def _remediation(block: Mapping[str, Any], key: str, go: Any = None, client: Any = None) -> None:
    """The remediation card. Status words and a glyph carry the state, so it never depends on colour alone."""
    refreshed = (st.session_state.get(REFRESHED) or {}).get(block.get("operation_id") or "")
    if refreshed:
        block = refreshed
    title = remediation.awaiting_title(block) or ("Remediation draft" if block.get("source") == "draft" else "Remediation status")
    with st.container(border=True):
        st.markdown(f"#### {escape(title)}")
        status_label = "{} {}".format(block.get("glyph", ""), block.get("status", ""))
        st.markdown(c.badge_html(block.get("tone"), label=status_label), unsafe_allow_html=True)
        if remediation.awaiting_title(block):
            st.write("Your proposed remediation has been submitted successfully and is waiting for an authorised human reviewer.")
            st.markdown(f"**Approval reference:** `{escape(str(block.get('approval_request_id')))}`")
            st.write("No changes have been executed yet.")
        c.kv([("Original issue", block.get("issue")),
              ("Supporting evidence", ", ".join(block.get("evidence") or []) or "None recorded"),
              ("Proposed action", block.get("proposed_action")), ("Affected resource", block.get("resource")),
              ("Risk / autonomy class", block.get("classification")), ("Approval requirement", block.get("approval_requirement")),
              ("Submission", block.get("submission")), ("Approval", block.get("approval")),
              ("Execution", block.get("execution")), ("Independent verification", block.get("verification"))])
        for note in block.get("notes") or []:
            st.caption(str(note))
        st.caption("A recommendation is not an executed action. Status shown here is what the backend recorded, not a model's claim.")
        left, right = st.columns(2)
        target = block.get("go")
        if target and go is not None and block.get("source") == "backend":
            with left:
                if st.button("Review in Approvals" if target == "approvals" else "Open Operations Monitor", key=f"rem_go_{key}",
                             icon=":material/open_in_new:", use_container_width=True):
                    go(target)
        elif go is not None and block.get("source") == "draft" and block.get("state") == "DRAFT" and "Human approval" in str(block.get("approval_requirement")):
            with left:
                if st.button("Open Approvals", key=f"rem_go_{key}", icon=":material/open_in_new:", use_container_width=True):
                    go("approvals")
        finding = remediation_submit.finding_of(block) if block.get("source") == "draft" else None
        if finding is not None:
            _submit_controls(finding, key)
        if block.get("operation_id") and client is not None:
            with right:
                if st.button("Refresh status", key=f"rem_refresh_{key}", icon=":material/refresh:", use_container_width=True,
                             help="Re-reads this operation from the backend once. Nothing updates in the background."):
                    fresh = fetch_status(client, str(block["operation_id"]))
                    if fresh is None:
                        st.warning("The backend status could not be read. The card above may be out of date.")
                    else:
                        st.session_state.setdefault(REFRESHED, {})[str(block["operation_id"])] = fresh
                        st.rerun()


def _submit_controls(finding: Mapping[str, Any], key: str) -> None:
    """A person previews the exact change, then submits it for approval. The backend plans, governs and records; nothing is
    executed here and the outcome shown is only what the backend returned."""
    submitter = runtime.remediation_client()
    if st.button("Preview the exact change", key=f"rem_preview_{key}", icon=":material/preview:", use_container_width=True):
        got = submitter.preview(finding)
        if got.ok:
            for change in (got.data or {}).get("proposal", {}).get("changes", []):
                st.info(f"Record {change.get('key')}: {change.get('field')} {change.get('current')} → {change.get('proposed')}")
        else:
            st.warning(_problem_text(got.problem))
    if st.button("Submit for approval", key=f"rem_submit_{key}", icon=":material/send:", use_container_width=True,
                 help="Creates a pending approval request. Nothing is executed until an authorised person approves it."):
        got = submitter.submit(finding)
        if got.ok:
            data = got.data or {}
            st.success(f"Submitted. Approval reference: {data.get('approval_request_id') or 'none (blocked by governance)'}. "
                       f"State: {data.get('state')}. Nothing has been executed.")
        else:
            st.warning(_problem_text(got.problem))


def _problem_text(problem: Any) -> str:
    if problem is None:
        return "Unknown problem."
    if getattr(problem, "kind", "") == "forbidden":
        return "Your account is not permitted to submit remediations. Nothing was sent to governance."
    if getattr(problem, "code", "") == remediation_submit.TOKEN_MISSING:
        return "No token is configured for submitting remediations. Nothing was sent."
    details = getattr(problem, "details", None) or {}
    reason = details.get("reason") if isinstance(details, dict) else None
    return f"Not submitted: {reason or getattr(problem, 'message', 'the backend refused the request')}. Nothing was executed."


def _tools(tools: list[Mapping[str, Any]]) -> None:
    if not tools:
        return
    failed = sum(1 for t in tools if not t.get("ok"))
    label = f"Backend calls: {len(tools)}" + (f", {failed} failed" if failed else "")
    with st.expander(label, expanded=False):
        rows = [{"call": t["call"], "result": "ok" if t.get("ok") else f"failed: {t.get('detail')}"} for t in tools]
        c.table((("call", "Call"), ("result", "Result")), rows,
                renderers={"call": c.mono_cell, "result": lambda v, _r: c.badge_html("ok" if v == "ok" else "error", label=str(v))})


DENIAL_TEXT = {
    "permission_missing": "Your token does not hold the permission this needs. Nothing was run.",
    "capability_not_registered": "That is not a capability the assistant has. Nothing was run.",
    "class_c_handoff_only": "That needs a person. Use the Approvals or Operations section; the assistant only explains it.",
    "class_d_prohibited": "That is prohibited for the assistant (it cannot run SQL, shell or code, or approve or edit anything).",
    "class_b_disabled": "That kind of action is disabled until identity and policy approval exist. Nothing was run.",
    "rate_exceeded": "Too many requests for that capability just now. Try again shortly.",
    "cooldown_active": "An investigation was started very recently. Wait for the cooldown before starting another.",
    "concurrency_exceeded": "That capability is already running. Wait for it to finish.",
    "target_not_found": "That identifier does not exist in the platform, so nothing was started.",
    "duplicate_investigation": "An investigation is already running for that incident.",
    "event_vocabulary_not_ratified": "Assistant tool use is switched off until the owner ratifies the audit event codes.",
    "ledger_degraded": "The audit ledger is degraded, so the assistant is not running tools until a person restores it.",
    "outbox_unavailable": "The audit record could not be queued, so nothing was run.",
    "governance_unavailable": "Governance could not be consulted, so nothing was run.",
    "governance_error": "Governance failed, so the request was refused (it never defaults to allowed).",
}
OUTCOME_TONE = {"completed": "ok", "failed": "error", "denied": "warning", "handoff": "info", "prohibited": "error"}


def explain_denial(reasons: list[str]) -> str:
    for r in reasons:
        if r in DENIAL_TEXT:
            return DENIAL_TEXT[r]
    return "Governance did not admit the request, so nothing was run." if reasons else ""


def _governance(items: list[Mapping[str, Any]]) -> None:
    """Governance decisions, shown separately from the answer. Codes only; never arguments or data."""
    if not items:
        return
    denied = sum(1 for g in items if g.get("outcome") not in ("completed",))
    label = f"Governance decisions: {len(items)}" + (f", {denied} not run" if denied else "")
    with st.expander(label, expanded=bool(denied)):
        st.caption("Decided by backend governance, not by the language model. Recommendations are never actions; "
                   "an approval is complete only when the Approvals section says so.")
        rows = []
        for g in items:
            outcome = str(g.get("outcome"))
            evidence = {"complete": "recorded", "pending": "recorded, delivery pending", "not_recorded": "not recorded"}.get(
                str(g.get("evidence")), "unknown")
            rows.append({"capability": g.get("capability") or "unknown", "decision": outcome,
                         "why": explain_denial(list(g.get("reasons") or [])) if outcome != "completed" else "Read-only or bounded, within its limits.",
                         "evidence": evidence})
        c.table((("capability", "Capability"), ("decision", "Decision"), ("why", "Explanation"), ("evidence", "Audit evidence")), rows,
                renderers={"capability": c.mono_cell,
                           "decision": lambda v, _r: c.badge_html(OUTCOME_TONE.get(str(v), "neutral"), label=str(v))})


def render_message(message: Mapping[str, Any], index: int, go: Any = None, client: Any = None) -> None:
    if message["role"] == "user":
        with st.chat_message("user"):
            st.markdown(message["markdown"])
            st.caption(message.get("at", ""))
        return
    with st.chat_message("assistant"):
        if message.get("error"):
            st.markdown(c.badge_html("error", label="Could not complete"), unsafe_allow_html=True)
        st.markdown(message["markdown"])
        for n, block in enumerate(message.get("blocks") or []):
            _block(block, f"{index}_{n}", go, client)
        _draft_actions(message, index, client)
        _tools(message.get("tools") or [])
        _governance((message.get("assistant") or {}).get("governance") or [])
        meta, copy, jump = st.columns([4, 1, 1], vertical_alignment="center")
        with meta:
            a = message.get("assistant") or {}
            how = {"model": "language model", "fallback": "language model unavailable, deterministic fallback",
                   "refused": "refused", "deterministic": "deterministic"}.get(a.get("mode", ""), "")
            tokens = sum(u.get("prompt_tokens", 0) + u.get("completion_tokens", 0) for u in a.get("usage", []))
            extra = (f" · {how}" if how else "") + (f" · ~{tokens} tokens" if tokens else "")
            st.caption(f"Interpreted as: {message.get('interpretation') or '—'}{extra} · {message.get('at', '')}")
        with copy:
            with st.popover("Copy", help="Copy this response as plain text"):
                st.code(message.get("plain") or message["markdown"], language="markdown")
        target = message.get("go_to")
        if target and go is not None:
            with jump:
                if st.button("Open", key=f"chat_go_{index}", icon=":material/open_in_new:",
                             help=f"Open the {target} section"):
                    go(target)


def _draft_actions(message: Mapping[str, Any], index: int, client: Any) -> None:
    """Server mode only: an incident DRAFT shows two explicit buttons. Nothing is created until the user presses "Create incident"."""
    a = message.get("assistant") or {}
    mid = a.get("draft_message_id")
    if not (a.get("server") and mid) or a.get("draft_resolved") or client is None or not hasattr(client, "assistant_draft_decision"):
        return
    create, discard = st.columns(2)
    for col, action, label in ((create, "confirm", "Create incident"), (discard, "discard", "Discard draft")):
        with col:
            if st.button(label, key=f"chat_draft_{action}_{index}", type="primary" if action == "confirm" else "secondary"):
                from dashboard.assistant import remote

                reply = remote.respond_draft(client, active_conversation(), str(mid), action)
                if not reply.error:
                    message["assistant"]["draft_resolved"] = True            # type: ignore[index]
                record = asdict(reply)
                record.update({"role": "assistant", "at": _now(), "plain": reply.plain_text()})
                active_conversation()["messages"].append(record)
                st.rerun()


# ------------------------------------------------------------------------------------------------ the view
def add_user_turn(text: str) -> str | None:
    """Append the user's message so its bubble shows before the answer is computed."""
    conversation = active_conversation()
    text = redact_secrets(" ".join(text.split())).text[:MAX_MESSAGE]      # the bubble and the history never keep a pasted secret
    if not text:
        return None
    conversation["messages"].append({"role": "user", "markdown": text, "at": _now()})
    if conversation["title"] == "New conversation":
        conversation["title"] = text[:48]
    return text


SERVICE_KEY = "vsl_assistant_service"
SERVICE_OVERRIDE: list = []          # tests append a prepared AssistantService; an empty list means "build from the environment"


def assistant_service() -> AssistantService:
    """One service per browser session: its owner token is the session's conversation owner (not a user identity)."""
    if SERVICE_KEY not in st.session_state:
        st.session_state[SERVICE_KEY] = SERVICE_OVERRIDE[-1] if SERVICE_OVERRIDE else AssistantService(load_assistant_config())
    return st.session_state[SERVICE_KEY]


def server_mode() -> bool:
    """True when the dashboard should use the CENTRAL assistant service (PLATFORM_ASSISTANT_MODE=server). Default: the in-process assistant."""
    from dashboard import config

    return config.assistant_mode() == "server"


def answer_turn(client: Any, text: str) -> None:
    """Call the engine under a status panel (a loading state, not streaming) and append the assistant's reply."""
    if server_mode() and hasattr(client, "assistant_send_message"):
        from dashboard.assistant import remote

        with st.chat_message("assistant"):
            with st.status("Working on it…", expanded=False) as panel:
                reply = remote.respond(client, text, active_conversation())
                panel.update(label="Done" if not reply.error else "Finished with a problem", state="complete" if not reply.error else "error")
        record = asdict(reply)
        record.update({"role": "assistant", "at": _now(), "plain": reply.plain_text()})
        active_conversation()["messages"].append(record)
        return
    client = governed_client(client)
    with st.chat_message("assistant"):
        with st.status("Working on it…", expanded=True) as panel:
            def tell(line: str) -> None:
                panel.write(line)
            try:
                reply = assistant_service().respond(client, text, conversation_id=active_conversation()["id"],
                                                    poll_seconds=float(st.session_state.get(POLL_KEY, 20.0)), on_status=tell)
                panel.update(label="Done" if not reply.error else "Finished with a problem",
                             state="complete" if not reply.error else "error", expanded=False)
            except Exception as exc:  # noqa: BLE001 - a UI bug must not look like an answer
                reply = engine.Reply(markdown="Something went wrong inside the interface while answering.", error=True,
                                     blocks=[{"type": "notice", "tone": "danger", "title": "Interface error",
                                              "body": type(exc).__name__}])
                panel.update(label="Error", state="error")
    record = asdict(reply)
    record.update({"role": "assistant", "at": _now(), "plain": reply.plain_text()})
    active_conversation()["messages"].append(record)


def render_conversation(client: Any, go: Any = None) -> None:
    s = store()
    history, thread = st.columns([1, 3], gap="medium")
    with history:
        with st.container(border=True):
            st.markdown("**Conversations**")
            if st.button("New conversation", key="chat_new", icon=":material/add:", use_container_width=True,
                         type="primary"):
                start_new()
                st.rerun()
            ids = list(s["conversations"])
            titles = {i: f"{s['conversations'][i]['title']}" for i in ids}
            chosen = st.radio("History", ids, index=ids.index(s["active"]) if s["active"] in ids else 0,
                              format_func=lambda i: titles[i], label_visibility="collapsed", key="chat_history_pick")
            if chosen != s["active"]:
                s["active"] = chosen
                st.rerun()
            svc = assistant_service()
            if st.button("Clear conversation", key="chat_clear", icon=":material/delete:", use_container_width=True):
                svc.clear(s["active"])
                s["conversations"][s["active"]]["messages"] = []
                st.rerun()
            st.caption(svc.status() + " Conversation context is session-only and expires after inactivity.")
            st.caption("Kept in this browser session only. The platform API has no conversation store, so closing the "
                       "session clears it. Nothing here is written to the platform.")
    conversation = active_conversation()
    with thread:
        if not conversation["messages"]:
            st.markdown("### What would you like to know?")
            st.caption("I answer from the platform's real, read-only API and can start the existing investigation agent. "
                       "I never run SQL and never execute, approve or verify anything. No streaming: you will see each "
                       "step while a call runs, then the full answer.")
            cols = st.columns(2)
            for n, prompt in enumerate(suggested_prompts()):
                with cols[n % 2]:
                    if st.button(prompt, key=f"chat_suggest_{n}", use_container_width=True):
                        st.session_state[PENDING] = prompt
                        st.rerun()
        pending = st.session_state.pop(PENDING, None)
        asked = add_user_turn(pending) if pending else None
        for index, message in enumerate(conversation["messages"]):
            render_message(message, index, go, client)
        if asked:
            answer_turn(client, asked)
            st.rerun()
    text = st.chat_input("Ask about pipelines, incidents, operations, approvals or governance…", key=INPUT_KEY,
                         max_chars=MAX_MESSAGE)
    if text:
        st.session_state[PENDING] = text
        st.rerun()
