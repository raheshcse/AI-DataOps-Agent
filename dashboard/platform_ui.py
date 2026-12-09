"""Stateful UI helpers shared by the platform sections (Phase 7.8): per-run caching, sortable and paged tables, the
operation and approval detail panels, and the confirmation flow for the three governed, state-changing calls.

The confirmation flow is deliberately an inline two-step panel rather than a modal: it is keyboard reachable, it cannot
be dismissed half-way by a stray click, it is covered end to end by the Streamlit AppTest suite, and the operator can
read the full binding while typing their own token. Nothing is reported as done until the API answers; a request whose
outcome cannot be known is reported as unknown, never as success and never as failure.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

import streamlit as st

from dashboard import components as c
from dashboard import platform_data as pd
from dashboard.http_core import Result
from dashboard.platform_client import new_idempotency_key

CACHE_PREFIX = "vsl_cache_"
DEFAULT_PAGE_SIZE = 10


# ---------------------------------------------------------------------------------------------- loading
def cached(key: str, loader: Callable[[], Any]) -> Any:
    """Read once per interaction, not once per widget. Cleared by the sidebar's Refresh button."""
    slot = CACHE_PREFIX + key
    if slot not in st.session_state:
        st.session_state[slot] = loader()
    return st.session_state[slot]


def invalidate(prefix: str = "") -> None:
    for key in [k for k in list(st.session_state) if str(k).startswith(CACHE_PREFIX + prefix)]:
        st.session_state.pop(key, None)


def guard(result: Result, what: str) -> bool:
    """Render the failure and return False, or return True when there is data to draw."""
    if result.ok:
        return True
    if result.problem is not None and result.problem.kind == "unavailable":
        c.unavailable(f"{what[:1].upper()}{what[1:]} is unavailable",
                      result.problem.message,
                      how_to_fix="This is a configuration state reported by the API, not a failure of this screen.")
    else:
        c.show_problem(result.problem, what)
    return False


def items_of(result: Result) -> list[Mapping[str, Any]]:
    """The ``items`` list of a paged response, or the list itself when the endpoint returns a bare array."""
    body = result.data
    if isinstance(body, dict):
        body = body.get("items")
    return [i for i in (body or []) if isinstance(i, Mapping)]


# ---------------------------------------------------------------------------------------------- tables
def paged_table(name: str, columns: Sequence[tuple[str, str]], rows: Sequence[Mapping[str, Any]], *,
                renderers: Mapping[str, Any] | None = None, sort_keys: Sequence[str] = (), search: str = "",
                search_keys: Sequence[str] = (), empty: str = "Nothing to show yet.", page_size: int | None = None,
                caption: str = "") -> list[Mapping[str, Any]]:
    """Search, sort and page one table. Returns the rows actually shown, so a caller can offer a detail view of them."""
    page_size = page_size or int(st.session_state.get("vsl_page_size", DEFAULT_PAGE_SIZE))
    filtered = pd.filter_rows(rows, search, search_keys or [k for k, _ in columns])
    if sort_keys:
        left, right = st.columns([3, 2], vertical_alignment="bottom")
        with left:
            field = st.selectbox("Sort by", list(sort_keys), key=f"{name}_sort",
                                 format_func=lambda k: c.human(k), label_visibility="collapsed")
        with right:
            newest = st.toggle("Descending", value=True, key=f"{name}_desc")
        filtered = pd.sort_rows(filtered, field, newest)
    page_key = f"{name}_page"
    shown, pages = pd.paginate(filtered, int(st.session_state.get(page_key, 1)), page_size)
    note = caption
    if search and len(filtered) != len(rows):
        note = (note + " · " if note else "") + f"{len(filtered)} of {len(rows)} match “{search}”"
    c.table(columns, shown, renderers=renderers, empty=empty if not search else f"Nothing matches “{search}”.",
            caption=note)
    if pages > 1:
        back, where, forward = st.columns([1, 3, 1], vertical_alignment="center")
        current = min(max(int(st.session_state.get(page_key, 1)), 1), pages)
        with back:
            if st.button("Previous", key=f"{name}_prev", disabled=current <= 1, use_container_width=True):
                st.session_state[page_key] = current - 1
                st.rerun()
        with where:
            st.markdown(f'<p class="vsl-card-note" style="text-align:center;margin:0">Page {current} of {pages} '
                        f"· {len(filtered):,} rows</p>", unsafe_allow_html=True)
        with forward:
            if st.button("Next", key=f"{name}_next", disabled=current >= pages, use_container_width=True):
                st.session_state[page_key] = current + 1
                st.rerun()
    return list(shown)


OPERATION_COLUMNS = (("operation_id", "Operation"), ("requested_by", "Requested by"), ("action_type", "Action"),
                     ("environment", "Environment"), ("risk_class", "Risk"), ("state", "State"),
                     ("execution_status", "Execution"), ("verification_status", "Verification"),
                     ("created_at", "Created"))
OPERATION_RENDERERS = {"operation_id": c.id_cell, "state": c.badge_cell, "risk_class": c.badge_cell,
                       "execution_status": c.badge_cell, "verification_status": c.badge_cell,
                       "created_at": c.time_cell, "requested_by": c.mono_cell}


def operation_rows(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{
        "operation_id": i.get("operation_id"), "requested_by": i.get("requested_by"), "action_type": i.get("action_type"),
        "environment": (i.get("environment") or {}).get("id"), "risk_class": i.get("risk_class"), "state": i.get("state"),
        "execution_status": i.get("execution_status"), "verification_status": i.get("verification_status"),
        "created_at": i.get("created_at"), "kind": i.get("kind"), "uncertain_kind": i.get("uncertain_kind"),
        "approval_request_id": i.get("approval_request_id"), "ledger_commit_state": i.get("ledger_commit_state"),
        "state_reason": i.get("state_reason"), "policy_set_version": i.get("policy_set_version"),
        "risk_rule": i.get("risk_rule"), "parameters": i.get("parameters"), "parameters_masked": i.get("parameters_masked"),
        "target": i.get("target"), "evidence_refs": i.get("evidence_refs"), "on_behalf_of": i.get("on_behalf_of"),
    } for i in items]


def pick(label: str, options: Sequence[str], key: str) -> str | None:
    """A selector for a detail view. Returns None when there is nothing to choose."""
    if not options:
        return None
    return st.selectbox(label, options, key=key)


# ---------------------------------------------------------------------------------------------- detail panels
def operation_detail(client: Any, operation_id: str, *, show_evidence: bool = True) -> None:
    """One operation, exactly as the backend reports it: state, binding, execution, verification and evidence."""
    result = cached(f"op_{operation_id}", lambda: client.operation(operation_id))
    if not guard(result, f"operation {operation_id}"):
        return
    op = result.data if isinstance(result.data, dict) else {}
    tabs = st.tabs(["Summary", "Binding", "Execution & verification", "Evidence"] if show_evidence
                   else ["Summary", "Binding", "Execution & verification"])
    with tabs[0]:
        st.markdown(c.badge_html(op.get("state")) + " " + c.badge_html(op.get("risk_class")), unsafe_allow_html=True)
        c.kv([("Operation", op.get("operation_id")), ("Kind", op.get("kind")), ("Action", op.get("action_type")),
              ("State reason", op.get("state_reason")), ("Risk rule", op.get("risk_rule")),
              ("Policy set", op.get("policy_set_version")), ("Requested by", op.get("requested_by")),
              ("On behalf of", op.get("on_behalf_of")), ("Approval", op.get("approval_request_id")),
              ("Approval status", op.get("approval_status")), ("Created", c.when(op.get("created_at")))])
        if op.get("uncertain_kind"):
            c.unavailable("This operation is UNCERTAIN",
                          f"The backend recorded uncertain kind “{op.get('uncertain_kind')}”. Only a person can "
                          "close an uncertain operation; this interface cannot.",
                          how_to_fix="Read the evidence tab, then reconcile through the backend.")
    with tabs[1]:
        env = op.get("environment") or {}
        target = op.get("target") or {}
        c.kv([("Environment", env.get("id")), ("Environment class", env.get("class")),
              ("Database", target.get("database")), ("Schema", target.get("schema")), ("Table", target.get("table")),
              ("Evidence refs", ", ".join(str(r) for r in (op.get("evidence_refs") or [])) or None)])
        if op.get("parameters_masked"):
            c.unavailable("Parameter values are masked",
                          "This token may not see approval values (OD6-05). The shape is shown; the values are not.")
        st.json(op.get("parameters") or {}, expanded=False)
    with tabs[2]:
        c.kv([("Execution status", op.get("execution_status")), ("Verification status", op.get("verification_status")),
              ("Uncertain kind", op.get("uncertain_kind")), ("Ledger commit state", op.get("ledger_commit_state"))])
        st.markdown(" ".join(c.badge_html(op.get(k)) for k in ("execution_status", "verification_status")),
                    unsafe_allow_html=True)
    if show_evidence:
        with tabs[3]:
            evidence_panel(client, operation_id)


def evidence_panel(client: Any, operation_id: str) -> None:
    """The correlated VerbaLedger trail of one operation and its honest audit status (milestone 7.7)."""
    result = cached(f"ev_{operation_id}", lambda: client.operation_evidence(operation_id))
    if not guard(result, f"evidence for {operation_id}"):
        return
    body = result.data if isinstance(result.data, dict) else {}
    status = body.get("audit_status")
    st.markdown(c.badge_html(status, label=f"Audit status: {c.human(status)}"), unsafe_allow_html=True)
    if status != "complete":
        c.unavailable("This operation is not fully evidenced",
                      {"incomplete_pending_outbox": "Some evidence is still queued in the ledger outbox and has not been "
                                                    "published yet.",
                       "unverifiable": "The ledger chain does not currently verify, so its evidence cannot be trusted.",
                       "no_evidence": "No ledger events are recorded for this operation."}.get(
                          str(status), "The backend did not report a complete audit trail."),
                      how_to_fix="Governance status and the outbox are shown on the VerbaLedger section.")
    grant = body.get("grant")
    c.kv([("Chain verified", body.get("chain_verified")), ("Verify reason", body.get("verify_reason")),
          ("Decision ids", ", ".join(str(d) for d in (body.get("decision_ids") or [])) or None),
          ("Grant", (grant or {}).get("grant_id")), ("Grant state", (grant or {}).get("state"))])
    events = [{"event": e.get("event"), "outcome": e.get("outcome"), "entry_type": e.get("entry_type"),
               "sequence": e.get("sequence"), "entry_id": e.get("entry_id"), "timestamp": e.get("timestamp")}
              for e in (body.get("ledger_entries") or []) if isinstance(e, Mapping)]
    c.table((("sequence", "#"), ("event", "Event"), ("outcome", "Outcome"), ("entry_type", "Entry type"),
             ("entry_id", "Entry"), ("timestamp", "Recorded")), events,
            renderers={"entry_id": c.id_cell, "timestamp": c.time_cell},
            empty="No ledger events are recorded for this operation.")
    outbox = [o for o in (body.get("outbox") or []) if isinstance(o, Mapping)]
    if outbox:
        st.markdown('<p class="vsl-card-note">Outbox</p>', unsafe_allow_html=True)
        c.table((("event_code", "Event"), ("state", "State"), ("attempts", "Attempts"), ("last_error", "Last error")),
                outbox, renderers={"state": c.badge_cell})
    transitions = [t for t in (body.get("transitions") or []) if isinstance(t, Mapping)]
    if transitions:
        st.markdown('<p class="vsl-card-note">State transitions</p>', unsafe_allow_html=True)
        c.table((("from", "From"), ("to", "To"), ("reason", "Reason"), ("at", "At")), transitions,
                renderers={"to": c.badge_cell, "at": c.time_cell})


def approval_detail(client: Any, request_id: str) -> Mapping[str, Any]:
    """One approval request as the backend reports it. Returns the record so a caller can offer a decision."""
    result = cached(f"apr_{request_id}", lambda: client.approval(request_id))
    if not guard(result, f"approval {request_id}"):
        return {}
    record = result.data if isinstance(result.data, dict) else {}
    effective = record.get("effective_status") or record.get("status")
    st.markdown(" ".join([c.badge_html(effective), c.badge_html(record.get("risk_class") or record.get("risk_label"))]),
                unsafe_allow_html=True)
    env = record.get("environment") or {}
    c.kv([("Request", record.get("request_id")), ("Digest version", record.get("digest_version")),
          ("Operation", record.get("operation_id")), ("Incident", record.get("incident_id")),
          ("Action", record.get("action_type")), ("Target", record.get("target")),
          ("Environment", env.get("id") if isinstance(env, Mapping) else env),
          ("Policy set", record.get("policy_set_version")), ("Requested by", record.get("requested_by")),
          ("On behalf of", record.get("on_behalf_of")), ("Stored status", record.get("status")),
          ("Reason", record.get("reason"))])
    if record.get("status") != effective:
        c.unavailable("The stored status and the effective status differ",
                      f"Stored “{record.get('status')}”, effective “{effective}”. The effective status "
                      "accounts for expiry; the backend decides, and a decision on an expired request is refused.")
    return record


# ---------------------------------------------------------------------------------------------- governed actions
ACTIONS: dict[str, tuple[str, str, str]] = {
    # key -> (button label, past tense, what the backend will be asked to do)
    "approve": ("Approve", "approved", "record a human approval for this exact binding"),
    "reject": ("Reject", "rejected", "record a human rejection for this request"),
    "cancel_approval": ("Withdraw request", "withdrawn", "withdraw this approval request before any execution claim"),
    "cancel_operation": ("Cancel operation", "cancelled", "cancel this operation before any execution claim"),
}


def confirm_panel(name: str, subject_id: str, action: str, client: Any, *, allowed: bool = True,
                  blocked_reason: str = "") -> None:
    """The two-step confirmation for one governed call: what will happen, the approver's own token, a reason, then an
    explicit confirm. The platform token is never used for a decision."""
    label, past, description = ACTIONS[action]
    state_key = f"{name}_armed_{action}"
    if not allowed:
        c.unavailable(f"{label} is not available", blocked_reason or "The backend reports this action as unavailable.")
        return
    if not st.session_state.get(state_key):
        if st.button(label, key=f"{name}_start_{action}", type="primary" if action == "approve" else "secondary",
                     use_container_width=True):
            st.session_state[state_key] = new_idempotency_key()
            st.rerun()
        return
    with st.container(border=True):
        st.markdown(f"**Confirm: {label.lower()}**")
        st.caption(f"The API will be asked to {description}. It applies the permission check and separation of duties; "
                   "this screen cannot approve anything by itself. The request is sent once and never retried.")
        token = st.text_input("Your own API token", key=f"{name}_token_{action}", type="password",
                              help="The approver's token, not the platform's read-only token. It is sent to the API for "
                                   "this one request and is never stored or displayed.")
        reason = st.text_input("Reason (recorded in the ledger)", key=f"{name}_reason_{action}", max_chars=300)
        ok, cancel = st.columns(2)
        with ok:
            submit = st.button(f"Confirm {label.lower()}", key=f"{name}_confirm_{action}", type="primary",
                               use_container_width=True, disabled=not token.strip() or not reason.strip())
        with cancel:
            if st.button("Keep as it is", key=f"{name}_abort_{action}", use_container_width=True):
                st.session_state.pop(state_key, None)
                st.rerun()
        if not token.strip() or not reason.strip():
            st.caption("A token and a reason are both required before this can be confirmed.")
        if submit:
            key = st.session_state.get(state_key) or new_idempotency_key()
            result = _send(client, action, subject_id, reason.strip(), token.strip(), key)
            _report(result, action, past)
            if result.ok:
                st.session_state.pop(state_key, None)
                invalidate()
                st.session_state.pop("vsl_alerts_value", None)


def _send(client: Any, action: str, subject_id: str, reason: str, token: str, key: str) -> Result:
    if action == "approve":
        return client.decide(subject_id, "approve", reason, token=token, idempotency_key=key)
    if action == "reject":
        return client.decide(subject_id, "reject", reason, token=token, idempotency_key=key)
    if action == "cancel_approval":
        return client.cancel_approval(subject_id, reason, token=token, idempotency_key=key)
    return client.cancel_operation(subject_id, reason, token=token, idempotency_key=key)


def _report(result: Result, action: str, past: str) -> None:
    """Report only what the API actually said. An unknown outcome is never shown as success or failure."""
    if result.ok:
        st.success(f"The API recorded the request as {past}.", icon=":material/check_circle:")
        body = result.data if isinstance(result.data, dict) else {}
        operation = body.get("operation") if isinstance(body.get("operation"), Mapping) else None
        if operation:
            st.markdown("Operation is now " + c.badge_html(operation.get("state")), unsafe_allow_html=True)
        if body.get("executed") is False:
            st.caption("Nothing was executed by this decision: the Gateway worker runs approved operations separately, "
                       "and real writes stay disabled until a writer identity is approved.")
        return
    problem = result.problem
    if problem is not None and problem.outcome_unknown:
        c.outcome_unknown(problem, f"the {action.replace('_', ' ')} request")
        return
    detail = problem.details.get("reason") if problem and isinstance(problem.details, Mapping) else None
    c.error_state("The API refused this request",
                  f"{problem.message}{f' (reason: {detail})' if detail else ''}" if problem else "unknown error",
                  hint="Nothing was changed. The backend decides every approval; this screen only relays the request.")
