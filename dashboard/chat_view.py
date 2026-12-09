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


def _block(block: Mapping[str, Any], key: str) -> None:
    kind = block.get("type")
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


def _tools(tools: list[Mapping[str, Any]]) -> None:
    if not tools:
        return
    failed = sum(1 for t in tools if not t.get("ok"))
    label = f"Backend calls: {len(tools)}" + (f", {failed} failed" if failed else "")
    with st.expander(label, expanded=False):
        rows = [{"call": t["call"], "result": "ok" if t.get("ok") else f"failed: {t.get('detail')}"} for t in tools]
        c.table((("call", "Call"), ("result", "Result")), rows,
                renderers={"call": c.mono_cell, "result": lambda v, _r: c.badge_html("ok" if v == "ok" else "error", label=str(v))})


def render_message(message: Mapping[str, Any], index: int, go: Any = None) -> None:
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
            _block(block, f"{index}_{n}")
        _tools(message.get("tools") or [])
        meta, copy, jump = st.columns([4, 1, 1], vertical_alignment="center")
        with meta:
            st.caption(f"Interpreted as: {message.get('interpretation') or '—'} · {message.get('at', '')}")
        with copy:
            with st.popover("Copy", help="Copy this response as plain text"):
                st.code(message.get("plain") or message["markdown"], language="markdown")
        target = message.get("go_to")
        if target and go is not None:
            with jump:
                if st.button("Open", key=f"chat_go_{index}", icon=":material/open_in_new:",
                             help=f"Open the {target} section"):
                    go(target)


# ------------------------------------------------------------------------------------------------ the view
def add_user_turn(text: str) -> str | None:
    """Append the user's message so its bubble shows before the answer is computed."""
    conversation = active_conversation()
    text = " ".join(text.split())[:MAX_MESSAGE]
    if not text:
        return None
    conversation["messages"].append({"role": "user", "markdown": text, "at": _now()})
    if conversation["title"] == "New conversation":
        conversation["title"] = text[:48]
    return text


def answer_turn(client: Any, text: str) -> None:
    """Call the engine under a status panel (a loading state, not streaming) and append the assistant's reply."""
    with st.chat_message("assistant"):
        with st.status("Working on it…", expanded=True) as panel:
            def tell(line: str) -> None:
                panel.write(line)
            try:
                reply = engine.answer(client, text, poll_seconds=float(st.session_state.get(POLL_KEY, 20.0)), on_status=tell)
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
            render_message(message, index, go)
        if asked:
            answer_turn(client, asked)
            st.rerun()
    text = st.chat_input("Ask about pipelines, incidents, operations, approvals or governance…", key=INPUT_KEY,
                         max_chars=MAX_MESSAGE)
    if text:
        st.session_state[PENDING] = text
        st.rerun()
