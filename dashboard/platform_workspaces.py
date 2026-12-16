"""The 7.8 composite workspaces: DataOps Assistant, Operations Monitor and Governed Actions & Audit.

Each is a thin shell that arranges renderers that already exist, so every earlier screen keeps working:

* **DataOps Assistant**: Conversation, Tools and pipelines, Execution history, Results and reports.
* **Governance Agent**: its own page under Control & Assurance (read-only).
* **Operations Monitor**: Execution and Verification.
* **Governed Actions & Audit**: exactly two views, Action Monitor and VerbaLedger Explorer.

Views are chosen with a segmented control (not ``st.tabs``) so the chat composer stays at top level and is pinned to the
bottom of the page, and so only the selected view makes API calls.
"""

from __future__ import annotations

from typing import Any, Sequence

import streamlit as st

from dashboard import chat_engine as engine
from dashboard import chat_view
from dashboard import components as c
from dashboard import platform_ui as ui
from dashboard.platform_governance import render_execution_monitor, render_verification_centre
from dashboard.platform_ledger import render_verbaledger
from dashboard.platform_sections import (render_dataops_history, render_dataops_tools, render_governance_centre,
                                         render_verba_agent)

SECTION_KEY = "vsl_section"


def navigate(section: str) -> None:
    """Open another section from inside a view (the app shell owns the list of valid sections)."""
    st.session_state[SECTION_KEY] = section
    try:
        st.query_params["section"] = section
    except Exception:  # noqa: BLE001 - navigation must work even when the URL cannot be updated
        pass
    st.rerun()


def choose_view(key: str, views: Sequence[str]) -> str:
    """One selected view; falls back to the first when the control is cleared."""
    picked = st.segmented_control("View", list(views), default=views[0], key=key, label_visibility="collapsed")
    return picked if picked in views else views[0]


# ------------------------------------------------------------------------------------------------ DataOps Assistant
ASSISTANT_VIEWS = ("Conversation", "Tools and pipelines", "Execution history", "Results and reports")


def render_reports(client: Any, search: str = "") -> None:
    """Completed investigation reports, one incident at a time, rendered with the same blocks the chat uses."""
    st.markdown("### Results and reports")
    listed = ui.cached("reports_incidents", lambda: client.incidents(limit=100))
    if not ui.guard(listed, "the incident list"):
        return
    rows = ui.items_of(listed)
    if not rows:
        c.empty_state("No incidents have been recorded.", "Reports appear here once an investigation has completed.")
        return
    shown = ui.paged_table("reports_incidents", (("incident_id", "Incident"), ("title", "Title"), ("severity", "Severity"),
                                                 ("status", "Status"), ("workflow_status", "Workflow"), ("created_at", "Created")),
                           [dict(r) for r in rows], renderers={"incident_id": c.id_cell, "severity": c.badge_cell,
                                                               "status": c.badge_cell, "workflow_status": c.badge_cell,
                                                               "created_at": c.time_cell},
                           sort_keys=("created_at", "severity"), search=search, search_keys=("incident_id", "title", "severity"),
                           empty="No incidents match.")
    chosen = ui.pick("Incident", [str(r["incident_id"]) for r in shown], "reports_pick")
    if not chosen:
        return
    report = ui.cached(f"report_{chosen}", lambda: client.incident_report(chosen))
    if not report.ok:
        if report.problem is not None and report.problem.status == 404:
            c.empty_state("No completed investigation exists for this incident.",
                          "Ask the DataOps Assistant to investigate it (needs the investigation:run permission).")
        else:
            c.show_problem(report.problem, f"the report for {chosen}")
        return
    body = report.data if isinstance(report.data, dict) else {}
    inner = body.get("report") if isinstance(body.get("report"), dict) else {}
    with st.container(border=True):
        st.markdown(f"#### Report for {chosen}")
        st.markdown(c.badge_html(body.get("status")) + " " + c.badge_html(body.get("report_status")), unsafe_allow_html=True)
        st.write(str(body.get("summary") or inner.get("summary") or ""))
        for n, block in enumerate(engine._report_blocks(inner)):
            chat_view._block(block, f"report_{n}")


def render_assistant(client: Any, search: str = "") -> None:
    view = choose_view("assistant_view", ASSISTANT_VIEWS)
    if view == "Conversation":
        chat_view.render_conversation(client, go=navigate)
    elif view == "Tools and pipelines":
        render_dataops_tools(client, search)
    elif view == "Execution history":
        render_dataops_history(client, search)
    else:
        render_reports(client, search)


def render_governance_agent(client: Any, search: str = "") -> None:
    """The read-only Governance Agent as its own page (it was a DataOps Assistant tab before). Same renderer, no new access."""
    st.markdown("### Governance oversight")
    st.caption("The Governance Agent watches the control layer: it reads the VerbaLedger, governance decisions, approvals, "
               "operation records, recovery governance and audit traces. It is read-only, holds no write credential, and "
               "cannot approve, execute or verify anything.")
    render_verba_agent(client, search)


# ------------------------------------------------------------------------------------------------ Operations Monitor
OPERATIONS_VIEWS = ("Execution", "Verification")


def render_operations(client: Any, search: str = "") -> None:
    view = choose_view("operations_view", OPERATIONS_VIEWS)
    (render_execution_monitor if view == "Execution" else render_verification_centre)(client, search)


# ------------------------------------------------------------------------------------------------ Governed Actions & Audit
AUDIT_VIEWS = ("Action Monitor", "VerbaLedger Explorer")


def render_audit(client: Any, search: str = "") -> None:
    view = choose_view("audit_view", AUDIT_VIEWS)
    (render_governance_centre if view == "Action Monitor" else render_verbaledger)(client, search)
