"""Approval Management, Execution Monitor and Verification Centre (Phase 7.8).

These three screens are where governance becomes visible and, for an authorised approver, actionable. Three rules hold
throughout:

* the backend decides - this package relays a decision request with the approver's own token and shows the answer;
* nothing starts execution - the API exposes no route that does, and neither does this interface;
* an uncertain or unverified outcome is shown as such, never rounded up into success.
"""

from __future__ import annotations

from typing import Any, Mapping

import streamlit as st

from dashboard import components as c
from dashboard import platform_charts as charts
from dashboard import platform_data as pd
from dashboard import platform_ui as ui
from dashboard.theme import current_theme

APPROVAL_COLUMNS = (("request_id", "Request"), ("action_type", "Action"), ("risk_class", "Risk"),
                    ("environment", "Environment"), ("requested_by", "Requested by"), ("status", "Status"),
                    ("expires_at", "Expires"))
APPROVAL_RENDERERS = {"request_id": c.id_cell, "status": c.badge_cell, "risk_class": c.badge_cell,
                      "expires_at": c.time_cell, "requested_by": c.mono_cell}
STATUSES = ("pending", "approved", "rejected", "expired", "cancelled", "consumed")


def _approval_rows(items) -> list[dict[str, Any]]:
    rows = []
    for item in items:
        env = item.get("environment")
        rows.append({
            "request_id": item.get("request_id"), "action_type": item.get("action_type"),
            "risk_class": item.get("risk_class") or item.get("risk_label"),
            "environment": env.get("id") if isinstance(env, Mapping) else env,
            "requested_by": item.get("requested_by"), "on_behalf_of": item.get("on_behalf_of"),
            "status": item.get("effective_status") or item.get("status"), "stored_status": item.get("status"),
            "expires_at": item.get("expires_at"), "operation_id": item.get("operation_id"),
            "digest_version": item.get("digest_version"), "incident_id": item.get("incident_id"),
        })
    return rows


# ============================================================================================== E. Approvals
def render_approvals(client: Any, search: str = "") -> None:
    status = st.segmented_control("Queue", STATUSES, default="pending", key="apr_status",
                                  format_func=lambda s: c.human(s)) or "pending"
    result = ui.cached(f"approvals_{status}", lambda: client.approvals(status=status, limit=100))

    counts = st.columns(4, gap="small")
    pending = ui.cached("approvals_pending_count", lambda: pd.pending_approvals(client.approvals(status="pending", limit=1)))
    with counts[0]:
        c.kpi("Pending", pending, tone="warning", icon="◔", foot="Waiting for an authorised approver.")
    if result.ok and isinstance(result.data, dict):
        rows_all = _approval_rows(ui.items_of(result))
        with counts[1]:
            c.kpi(f"In “{c.human(status)}”", result.data.get("total"), tone="primary", icon="◆",
                  foot="As reported by the approval queue.")
        with counts[2]:
            high = sum(1 for r in rows_all if str(r.get("risk_class")) in ("HIGH", "CRITICAL"))
            c.kpi("High risk in view", high, tone="danger", icon="▲",
                  foot="Requests the classifier placed in a high class.")
        with counts[3]:
            v2 = sum(1 for r in rows_all if r.get("digest_version") == 2)
            c.kpi("Digest v2 bindings", v2, tone="violet", icon="◆",
                  foot="Database updates are bound by digest v2 and need recovery_admin.")
    else:
        rows_all = []

    st.markdown("### Queue")
    if not ui.guard(result, f"the {status} approval queue"):
        return
    shown = ui.paged_table("apr_table", APPROVAL_COLUMNS, rows_all, renderers=APPROVAL_RENDERERS,
                           sort_keys=("expires_at", "risk_class", "action_type"), search=search,
                           empty=f"There are no {status} approval requests.")
    if not shown:
        return

    st.markdown("### Request detail")
    chosen = ui.pick("Approval request", [str(r["request_id"]) for r in shown], "apr_pick")
    if not chosen:
        return
    row = next((r for r in rows_all if str(r["request_id"]) == chosen), {})
    detail, actions = st.columns([3, 2], gap="medium")
    with detail:
        with st.container(border=True):
            ui.approval_detail(client, chosen)
        if row.get("operation_id"):
            with st.container(border=True):
                st.markdown("#### The operation this request authorises")
                ui.operation_detail(client, str(row["operation_id"]), show_evidence=False)
    with actions:
        with st.container(border=True):
            st.markdown("#### Decision")
            effective = str(row.get("status") or "")
            if effective != "pending":
                c.unavailable(f"This request is {c.human(effective).lower()}",
                              "Only a pending request can be decided. The backend refuses a decision on any other "
                              "status, including an expired one.")
            else:
                st.caption("A decision needs the approver's own token. The server checks the per-action permission and "
                           "separation of duties: the requester and the person an agent acted for can never approve. "
                           "Database updates need recovery_admin (D17).")
                ui.confirm_panel("apr", chosen, "approve", client)
                ui.confirm_panel("apr", chosen, "reject", client)
                st.divider()
                ui.confirm_panel("apr", chosen, "cancel_approval", client)
        with st.container(border=True):
            st.markdown("#### What a decision does not do")
            st.caption("Approving records an authorisation. It does not execute anything: the Gateway worker runs "
                       "approved operations separately, and real database writes stay disabled until an owner approves "
                       "a writer identity, its SQL grants and a write target.")


# ============================================================================================== F. Execution Monitor
def render_execution_monitor(client: Any, search: str = "") -> None:
    operations = ui.cached("exec_ops", lambda: pd.load_operations(client))
    status = ui.cached("gov_status", lambda: client.governance_status())
    theme = current_theme()

    if status.ok and isinstance(status.data, dict) and not status.data.get("writer_ready"):
        reasons = ", ".join(str(r) for r in (status.data.get("writer_reasons") or []))
        c.unavailable("Real database writes are disabled",
                      f"The backend reports the execution boundary as closed: {reasons or 'no writer approved'}.",
                      how_to_fix="This is the designed state until an owner approves a writer identity, its exact SQL "
                                 "grants, an approved non-production target and the infrastructure. Operations can still "
                                 "be proposed, governed and approved.")

    if not ui.guard(operations, "the operation list"):
        return
    rows = ui.operation_rows(operations.items)

    tiles = st.columns(5, gap="small")
    tile_specs = (("In flight", ("EXECUTING", "VERIFYING"), "cyan", "▶"),
                  ("Succeeded", ("SUCCEEDED",), "success", "✓"),
                  ("Failed", ("FAILED",), "danger", "✕"),
                  ("Uncertain", ("UNCERTAIN",), "warning", "▲"),
                  ("Blocked", ("BLOCKED",), "danger", "●"))
    for tile, (label, states, tone, icon) in zip(tiles, tile_specs):
        with tile:
            c.kpi(label, operations.count(states), tone=tone, icon=icon)

    chart_col, uncertain_col = st.columns([3, 2], gap="medium")
    with chart_col:
        with st.container(border=True):
            st.markdown("### Operations by state")
            figure = charts.states_bar(dict(operations.by_state), theme)
            if figure is not None:
                st.plotly_chart(figure, width="stretch", key="exec_states", config={"displayModeBar": False})
                st.caption(f"Counts cover {operations.coverage} operations.")
            else:
                c.empty_state("No operations have been recorded yet.")
    with uncertain_col:
        with st.container(border=True):
            st.markdown("### Uncertain outcomes")
            uncertain = [r for r in rows if r.get("state") == "UNCERTAIN"]
            if uncertain:
                c.table((("operation_id", "Operation"), ("uncertain_kind", "Uncertain kind"), ("state_reason", "Reason")),
                        uncertain, renderers={"operation_id": c.id_cell, "uncertain_kind": c.badge_cell})
                st.caption("An uncertain operation may or may not have had an effect. Only a person can close one, "
                           "through the backend; nothing here can.")
            else:
                c.empty_state("No operation is in an uncertain state.")

    st.markdown("### Operations")
    state_filter = st.multiselect("State", pd.ALL_STATES, key="exec_states_filter")
    view = [r for r in rows if not state_filter or str(r.get("state")) in state_filter]
    shown = ui.paged_table("exec_table", ui.OPERATION_COLUMNS, view, renderers=ui.OPERATION_RENDERERS,
                           sort_keys=("created_at", "state", "execution_status"), search=search,
                           caption=f"{operations.coverage} operations", empty="No operations match this filter.")
    chosen = ui.pick("Operation", [str(r["operation_id"]) for r in shown], "exec_pick")
    if not chosen:
        return
    row = next((r for r in rows if str(r["operation_id"]) == chosen), {})
    ui.operation_detail(client, chosen)
    cancellable = str(row.get("state")) in ("PROPOSED", "VALIDATING", "AUTHORISED", "PENDING_APPROVAL", "APPROVED")
    with st.container(border=True):
        st.markdown("#### Withdraw this operation")
        ui.confirm_panel("exec", chosen, "cancel_operation", client, allowed=cancellable,
                         blocked_reason=f"An operation in {row.get('state')} can no longer be cancelled: cancellation is "
                                        "only possible before an execution claim exists.")
    st.caption("There is deliberately no control here that starts, resumes or retries an execution. The API exposes no "
               "such route: approved operations are driven by the Gateway worker, which re-checks every condition.")


# ============================================================================================== G. Verification Centre
def render_verification_centre(client: Any, search: str = "") -> None:
    operations = ui.cached("ver_ops", lambda: pd.load_operations(client))
    status = ui.cached("gov_status", lambda: client.governance_status())

    if status.ok and isinstance(status.data, dict) and not status.data.get("verifier_ready"):
        reasons = ", ".join(str(r) for r in (status.data.get("verifier_reasons") or []))
        c.unavailable("Independent verification against a real database is disabled",
                      f"The backend reports the verifier as not ready: {reasons or 'no verifier approved'}.",
                      how_to_fix="A read-only verifier identity must be approved first. Verification results recorded "
                                 "by the backend are still shown below, and nothing here can mark an operation verified.")

    if not ui.guard(operations, "the operation list"):
        return
    rows = ui.operation_rows(operations.items)
    verified = [r for r in rows if r.get("verification_status") == "passed"]
    mismatched = [r for r in rows if r.get("verification_status") == "failed"]
    inconclusive = [r for r in rows if r.get("verification_status") in ("inconclusive", "unavailable")]

    tiles = st.columns(4, gap="small")
    for tile, (label, value, tone, icon, foot) in zip(tiles, (
            ("Passed", len(verified), "success", "✓", "An independent verifier confirmed the approved effect."),
            ("Mismatched", len(mismatched), "danger", "✕", "What was read does not match what was approved."),
            ("Inconclusive or unavailable", len(inconclusive), "warning", "▲", "Never counted as a pass."),
            ("Not run", sum(1 for r in rows if r.get("verification_status") == "not_run"), "neutral", "·",
             "No verification was attempted for these."))):
        with tile:
            c.kpi(label, value, tone=tone, icon=icon, foot=foot)

    st.markdown("### Verification results")
    st.caption("Verification is performed by a component with its own identity and its own read-only path. An executor's "
               "own success claim is never verification, and this interface can never mark anything verified.")
    columns = (("operation_id", "Operation"), ("action_type", "Action"), ("execution_status", "Executor said"),
               ("verification_status", "Verifier said"), ("uncertain_kind", "Uncertain kind"), ("state", "State"),
               ("created_at", "Created"))
    renderers = {"operation_id": c.id_cell, "execution_status": c.badge_cell, "verification_status": c.badge_cell,
                 "uncertain_kind": c.badge_cell, "state": c.badge_cell, "created_at": c.time_cell}
    attempted = [r for r in rows if r.get("verification_status") != "not_run" or r.get("execution_status") != "not_run"]
    shown = ui.paged_table("ver_table", columns, attempted, renderers=renderers,
                           sort_keys=("created_at", "verification_status"), search=search,
                           empty="No operation has reached verification yet.")
    chosen = ui.pick("Operation", [str(r["operation_id"]) for r in shown], "ver_pick")
    if not chosen:
        return
    row = next((r for r in rows if str(r["operation_id"]) == chosen), {})
    expected, actual = st.columns(2, gap="medium")
    with expected:
        with st.container(border=True):
            st.markdown("#### What was approved")
            target = row.get("target") or {}
            c.kv([("Action", row.get("action_type")), ("Database", target.get("database")),
                  ("Schema", target.get("schema")), ("Table", target.get("table")),
                  ("Masked", row.get("parameters_masked"))])
            st.json(row.get("parameters") or {}, expanded=False)
    with actual:
        with st.container(border=True):
            st.markdown("#### What the backend recorded")
            c.kv([("Executor status", row.get("execution_status")), ("Verifier status", row.get("verification_status")),
                  ("Uncertain kind", row.get("uncertain_kind")), ("Final state", row.get("state")),
                  ("Reason", row.get("state_reason"))])
            if row.get("verification_status") == "failed":
                c.error_state("The verifier did not find the approved effect",
                              "The backend recorded a verification mismatch, so the operation is uncertain rather than "
                              "failed: an effect may be present.",
                              hint="The evidence tab below carries the recorded findings.")
            elif row.get("verification_status") in ("inconclusive", "unavailable"):
                c.unavailable("Verification did not produce an answer",
                              "The verifier could not complete, so the outcome is uncertain. An unavailable verifier is "
                              "never treated as a pass.")
    with st.container(border=True):
        st.markdown("#### Recorded verification evidence")
        ui.evidence_panel(client, chosen)
