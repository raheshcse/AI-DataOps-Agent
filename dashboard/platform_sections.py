"""Platform sections: Overview, DataOps Agent, Verba Agent and the Governance Centre (Phase 7.8).

Every figure on these screens is read from the API. Where the platform has no endpoint for something the design shows,
the screen says so in words instead of drawing a plausible number: there is no sample data anywhere in this package.
"""

from __future__ import annotations

from typing import Any, Mapping

import streamlit as st

from dashboard import components as c
from dashboard import platform_charts as charts
from dashboard import platform_data as pd
from dashboard import platform_ui as ui
from dashboard.theme import current_theme
from dashboard.tokens import BRAND


def _chart(figure: Any, *, key: str) -> None:
    st.plotly_chart(figure, width="stretch", key=key, config={"displayModeBar": False})


# ============================================================================================== A. Overview
def render_overview(client: Any, search: str = "") -> None:
    data = ui.cached("overview", lambda: pd.load_overview(client))
    theme = current_theme()

    c.hero(BRAND.name, BRAND.tagline, pd.hero_facts(data))

    share, counted, explanation = pd.run_quality(data.runs)
    executions = data.operations.count(("EXECUTING", "VERIFYING", "SUCCEEDED", "FAILED", "UNCERTAIN"))
    verified = data.operations.count(("SUCCEEDED",))
    decisions = pd.ledger_outcome_count(data.ledger, "authorisation_decided")
    if decisions is None and data.operations.ok:
        decisions = data.operations.count(pd.DECISION_APPROVED + pd.DECISION_DENIED + pd.DECISION_UNCERTAIN)
    pending = pd.pending_approvals(data.approvals)

    tiles = st.columns(5, gap="small")
    with tiles[0]:
        c.kpi("Data quality", f"{share * 100:.1f}%" if share is not None else None, icon="▣", tone="cyan",
              foot=explanation if share is not None else "No pipeline run history is available.")
    with tiles[1]:
        c.kpi("Governance decisions", decisions, icon="◆", tone="violet",
              foot="Authorisation decisions recorded in the VerbaLedger." if decisions is not None
                   else "The ledger summary could not be read.")
    with tiles[2]:
        c.kpi("Executions", executions, icon="▶", tone="primary",
              foot=f"Operations that reached execution ({data.operations.coverage}).")
    with tiles[3]:
        c.kpi("Verified operations", verified, icon="✓", tone="success",
              foot=f"{c.percent(verified, executions)} of executions, independently verified."
                   if verified is not None and executions else "No verified operations yet.")
    with tiles[4]:
        c.kpi("Pending approvals", pending, icon="◔", tone="warning",
              foot="Waiting for an authorised approver." if pending is not None
                   else "The approval queue could not be read.")

    left, right = st.columns([3, 2], gap="medium")
    with left:
        with st.container(border=True):
            st.markdown("### Operation lifecycle")
            st.caption(f"Live counts by state · {data.operations.coverage} operations")
            if data.operations.ok:
                c.lifecycle(pd.lifecycle_counts(data.operations))
            else:
                c.show_problem(data.operations.problem, "the operation list")
    with right:
        with st.container(border=True):
            st.markdown("### Governance decision trend")
            trend = pd.decision_trend(data.operations)
            figure = charts.trend_chart(trend, theme)
            if figure is not None:
                _chart(figure, key="ov_trend")
                st.caption(trend.note)
            else:
                c.empty_state("No governance decisions have been recorded in this period.", trend.note)

    outcomes_col, agents_col, health_col = st.columns([2, 3, 3], gap="medium")
    with outcomes_col:
        with st.container(border=True):
            st.markdown("### Execution outcomes")
            slices = pd.execution_outcomes(data.operations) if data.operations.ok else []
            figure = charts.donut_chart(slices, theme, centre_label="operations")
            if figure is not None:
                _chart(figure, key="ov_donut")
                rows = [{"outcome": label, "count": value, "share": c.percent(value, sum(s[1] for s in slices))}
                        for label, value, _ in slices]
                c.table((("outcome", "Outcome"), ("count", "Count"), ("share", "Share")), rows)
            else:
                c.empty_state("No operation has reached an outcome yet.")
    with agents_col:
        with st.container(border=True):
            st.markdown("### Agent activity")
            activity = pd.agent_activity(data.operations)
            figure = charts.bars_chart(activity, theme)
            if figure is not None:
                _chart(figure, key="ov_agents")
                st.caption(activity.note)
            else:
                c.empty_state("No operations were proposed in the last 24 hours.", activity.note)
            st.caption("The Verba Agent is read-only and has no activity telemetry endpoint, so it is not charted "
                       "separately: what it reads is recorded in the VerbaLedger, not as agent activity.")
    with health_col:
        with st.container(border=True):
            st.markdown("### Platform health")
            c.health_rows(pd.platform_health(data))

    ops_col, feed_col = st.columns([3, 2], gap="medium")
    with ops_col:
        with st.container(border=True):
            st.markdown("### Recent operations")
            if data.operations.ok:
                rows = pd.recent_operations(data.operations)
                rows = pd.filter_rows(rows, search, [k for k, _ in ui.OPERATION_COLUMNS])
                c.table(ui.OPERATION_COLUMNS, rows, renderers=ui.OPERATION_RENDERERS,
                        empty="No operations have been proposed yet.")
            else:
                c.show_problem(data.operations.problem, "the operation list")
    with feed_col:
        with st.container(border=True):
            st.markdown("### Recent activity")
            events = ui.cached("ov_events", lambda: client.ledger_events(limit=12))
            if events.ok:
                c.timeline(pd.recent_activity(events))
            elif events.problem is not None and events.problem.kind in ("unavailable", "forbidden"):
                c.unavailable("The VerbaLedger feed is not available to this token", events.problem.message)
            else:
                c.show_problem(events.problem, "recent ledger activity")

    st.caption(f"Loaded {data.loaded_at}. Nothing on this screen is sample data: a metric without a source shows "
               "an em dash or an unavailable panel.")


# ============================================================================================== B. DataOps Agent
def render_dataops_tools(client: Any, search: str = "") -> None:
    """Agent status, the operations it may propose, pipelines and recent runs (preserved from the dashboard)."""
    status = ui.cached("dataops_summary", lambda: client.dashboard_summary())
    pipelines = ui.cached("pipelines", lambda: client.pipelines())
    runs = ui.cached("runs", lambda: client.runs(limit=100))

    head, tools = st.columns([3, 2], gap="medium")
    with head:
        with st.container(border=True):
            st.markdown("### Agent status")
            if ui.guard(status, "the DataOps agent summary"):
                body = status.data if isinstance(status.data, dict) else {}
                recovery = body.get("recovery_available")
                workflow = body.get("workflow") or {}
                c.kv([("Investigation workflow", "available"),
                      ("Governed recovery", "available" if recovery else "unavailable"),
                      ("Incidents recorded", body.get("workflow_incident_total")),
                      ("Investigations", (workflow.get("investigations_by_status") or {}) if isinstance(workflow, Mapping) else None)])
                if not recovery:
                    info = body.get("recovery_unavailable") or {}
                    c.unavailable("Governed recovery is switched off",
                                  str(info.get("why") or info.get("reason") or "The API reports recovery as unavailable."),
                                  how_to_fix=str(info.get("fix") or ""))
    with tools:
        with st.container(border=True):
            st.markdown("### Operations this agent may propose")
            st.caption("The catalogue is fixed in the backend. The agent can only propose; it can never authorise.")
            c.table((("action", "Action"), ("kind", "Kind"), ("approval", "Approval")), [
                {"action": "rerun_pipeline", "kind": "recovery_action", "approval": "recovery_approver or admin"},
                {"action": "remove_injected_condition", "kind": "recovery_action", "approval": "recovery_admin"},
                {"action": "apply_database_update", "kind": "database_update", "approval": "recovery_admin only (D17)"},
            ])
            c.unavailable("Read-only SQL only",
                          "There is no interface here, and no API route, that accepts SQL text. A database update is a "
                          "typed, keyed change to allow-listed columns; the writer fills a fixed statement template.")

    st.markdown("### Pipelines and data quality")
    left, right = st.columns([2, 3], gap="medium")
    with left:
        with st.container(border=True):
            st.markdown("#### Pipelines")
            if ui.guard(pipelines, "the pipeline list"):
                rows = ui.items_of(pipelines)
                c.table((("pipeline_id", "Pipeline"), ("description", "Description")),
                        pd.filter_rows(rows, search, ("pipeline_id", "description")),
                        empty="The simulator reported no pipelines.")
    with right:
        with st.container(border=True):
            st.markdown("#### Recent runs")
            if ui.guard(runs, "the pipeline run history"):
                rows = ui.items_of(runs)
                share, counted, explanation = pd.run_quality(runs)
                if share is not None:
                    st.markdown(c.badge_html("ok" if share > 0.9 else "warning",
                                             label=f"{share * 100:.1f}% of {counted} runs succeeded"),
                                unsafe_allow_html=True)
                    st.caption(explanation)
                ui.paged_table("dataops_runs",
                               (("run_id", "Run"), ("pipeline_id", "Pipeline"), ("status", "Status"),
                                ("started_at", "Started"), ("error_code", "Error")),
                               [dict(r) for r in rows], renderers={"status": c.badge_cell, "started_at": c.time_cell,
                                                                   "run_id": c.id_cell},
                               sort_keys=("started_at", "pipeline_id", "status"), search=search,
                               search_keys=("run_id", "pipeline_id", "status", "error_code"),
                               empty="No pipeline runs have been recorded.")



def render_dataops_history(client: Any, search: str = "") -> None:
    """Proposed remediation and its execution history (preserved from the dashboard)."""
    st.markdown("### Proposed remediation and execution history")
    operations = ui.cached("dataops_ops", lambda: pd.load_operations(client))
    if operations.ok:
        rows = ui.operation_rows(operations.items)
        shown = ui.paged_table("dataops_ops_table", ui.OPERATION_COLUMNS, rows, renderers=ui.OPERATION_RENDERERS,
                               sort_keys=("created_at", "state", "risk_class"), search=search,
                               caption=f"{operations.coverage} operations proposed by any requester",
                               empty="No remediation has been proposed yet.")
        chosen = ui.pick("Operation", [str(r["operation_id"]) for r in shown], "dataops_pick")
        if chosen:
            ui.operation_detail(client, chosen)
    else:
        c.show_problem(operations.problem, "the operation list")


# ============================================================================================== C. Verba Agent
def render_verba_agent(client: Any, search: str = "") -> None:
    status = ui.cached("gov_status", lambda: client.governance_status())
    summary = ui.cached("ledger_summary", lambda: client.ledger_summary())

    left, right = st.columns([2, 3], gap="medium")
    with left:
        with st.container(border=True):
            st.markdown("### Agent status")
            st.caption("The Verba Agent is the read-only governance agent. It reads the ledger, approvals and recovery "
                       "governance views; it holds no write credential and proposes nothing.")
            if ui.guard(status, "governance status"):
                body = status.data if isinstance(status.data, dict) else {}
                st.markdown(" ".join([c.badge_html(body.get("mode")),
                                      c.badge_html("ok" if body.get("chain_verified") else "error",
                                                   label="Chain verified" if body.get("chain_verified") else "Chain NOT verified")]),
                            unsafe_allow_html=True)
                c.kv([("Ledger backend", body.get("backend")), ("Policy set", body.get("policy_set_version")),
                      ("Entries", body.get("entries")), ("Mode reason", body.get("reason"))])
    with right:
        with st.container(border=True):
            st.markdown("### What this agent may read")
            c.table((("capability", "Capability"), ("permission", "Permission"), ("writes", "Can change anything")), [
                {"capability": "VerbaLedger events, integrity and trace", "permission": "ledger:read", "writes": "no"},
                {"capability": "Approval queue and requests", "permission": "approval:list", "writes": "no"},
                {"capability": "Operation records and evidence", "permission": "operation:read", "writes": "no"},
                {"capability": "Recovery governance view", "permission": "recovery:read", "writes": "no"},
            ])
            c.unavailable("No secrets are shown here",
                          "Tokens, signing keys, grant keys, credentials and connection strings are never returned by "
                          "the API to a reader and are never displayed by this interface.")

    st.markdown("### Governance activity recorded by this agent's sources")
    if ui.guard(summary, "the ledger summary"):
        body = summary.data if isinstance(summary.data, dict) else {}
        outcomes = body.get("outcomes") if isinstance(body.get("outcomes"), Mapping) else {}
        rows = [{"outcome": key, "events": value} for key, value in sorted(outcomes.items(), key=lambda kv: -kv[1])]
        rows = pd.filter_rows(rows, search, ("outcome",))
        counts, feed = st.columns([2, 3], gap="medium")
        with counts:
            with st.container(border=True):
                st.markdown("#### Recorded outcomes")
                ui.paged_table("verba_outcomes", (("outcome", "Outcome"), ("events", "Events")), rows,
                               renderers={"outcome": c.badge_cell}, page_size=8,
                               empty="The ledger has recorded no outcomes yet.")
        with feed:
            with st.container(border=True):
                st.markdown("#### Workflow activity")
                events = ui.cached("verba_events", lambda: client.ledger_events(limit=15))
                if events.ok:
                    c.timeline(pd.recent_activity(events, limit=15))
                else:
                    c.show_problem(events.problem, "ledger events")

    st.markdown("### Proposed actions and their governance outcome")
    operations = ui.cached("verba_ops", lambda: pd.load_operations(client))
    if operations.ok:
        rows = [r for r in ui.operation_rows(operations.items)]
        shown = ui.paged_table("verba_ops", ui.OPERATION_COLUMNS, rows, renderers=ui.OPERATION_RENDERERS,
                               sort_keys=("created_at", "state"), search=search,
                               empty="No actions have been proposed yet.")
        chosen = ui.pick("Trace an operation", [str(r["operation_id"]) for r in shown], "verba_pick")
        if chosen:
            ui.operation_detail(client, chosen)
    else:
        c.show_problem(operations.problem, "the operation list")


# ============================================================================================== D. Governance Centre
def render_governance_centre(client: Any, search: str = "") -> None:
    status = ui.cached("gov_status", lambda: client.governance_status())
    operations = ui.cached("gov_ops", lambda: pd.load_operations(client))

    policy_col, gate_col = st.columns([2, 3], gap="medium")
    with policy_col:
        with st.container(border=True):
            st.markdown("### Active policy set")
            if ui.guard(status, "governance status"):
                body = status.data if isinstance(status.data, dict) else {}
                st.markdown(c.badge_html("ok", label=str(body.get("policy_set_version") or "policy set unknown")),
                            unsafe_allow_html=True)
                c.kv([("Policy set", body.get("policy_set_version")),
                      ("Approved write targets", body.get("write_targets_approved")),
                      ("Writer ready", body.get("writer_ready")), ("Verifier ready", body.get("verifier_ready")),
                      ("Ledger mode", body.get("mode")), ("Chain verified", body.get("chain_verified"))])
                st.caption("The policy set is defined in backend code and bound into every approval by digest. This "
                           "screen reports it; it cannot change it.")
    with gate_col:
        with st.container(border=True):
            st.markdown("### What the Gateway decides")
            c.table((("stage", "Stage"), ("authority", "Authority"), ("on_failure", "On failure")), [
                {"stage": "Proposal validation", "authority": "Closed schema and action catalogue", "on_failure": "invalid_proposal"},
                {"stage": "Target resolution", "authority": "Environment registry", "on_failure": "BLOCKED"},
                {"stage": "Risk classification", "authority": "risk-policy-v2", "on_failure": "CRITICAL or UNKNOWN: BLOCKED"},
                {"stage": "Safety checks", "authority": "Automated governance rules", "on_failure": "BLOCKED"},
                {"stage": "Policy decision", "authority": "Policy set", "on_failure": "BLOCKED"},
                {"stage": "Approval requirement", "authority": "Approval service, digest v2", "on_failure": "BLOCKED"},
            ])
            st.caption("Deny overrides at every stage, and an error is never an approval. The backend performs all of "
                       "this; the interface never re-implements a governance rule.")

    st.markdown("### Governance decisions")
    if not operations.ok:
        c.show_problem(operations.problem, "the operation list")
        return
    counts = {"Require approval": operations.count(("PENDING_APPROVAL",)) or 0,
              "Authorised or executing": operations.count(("AUTHORISED", "APPROVED", "EXECUTING", "VERIFYING")) or 0,
              "Blocked": operations.count(("BLOCKED",)) or 0,
              "Rejected": operations.count(("REJECTED",)) or 0,
              "Completed": operations.count(("SUCCEEDED", "FAILED")) or 0}
    tiles = st.columns(len(counts), gap="small")
    tones = ("warning", "primary", "danger", "neutral", "success")
    for tile, (label, value), tone in zip(tiles, counts.items(), tones):
        with tile:
            c.kpi(label, value, tone=tone, icon="◆")

    rows = ui.operation_rows(operations.items)
    risk = st.multiselect("Risk class", sorted({str(r["risk_class"]) for r in rows if r["risk_class"]}),
                          key="gov_risk", help="Filter by the class the backend's classifier assigned.")
    if risk:
        rows = [r for r in rows if str(r["risk_class"]) in risk]
    shown = ui.paged_table("gov_table", ui.OPERATION_COLUMNS, rows, renderers=ui.OPERATION_RENDERERS,
                           sort_keys=("created_at", "risk_class", "state"), search=search,
                           caption=f"{operations.coverage} operations", empty="No proposals have been governed yet.")
    chosen = ui.pick("Explain a decision", [str(r["operation_id"]) for r in shown], "gov_pick")
    if chosen:
        row = next((r for r in rows if str(r["operation_id"]) == chosen), {})
        with st.container(border=True):
            st.markdown("#### Why the backend decided this")
            c.kv([("Decision", row.get("state")), ("Recorded reason", row.get("state_reason")),
                  ("Risk class", row.get("risk_class")), ("Risk rule", row.get("risk_rule")),
                  ("Policy set", row.get("policy_set_version")), ("Environment", row.get("environment")),
                  ("Approval", row.get("approval_request_id") or "none required or none created")])
            st.caption("These are the backend's own recorded values. The reason code names the first rule that refused, "
                       "and a blocked proposal never created an approval request.")
        ui.operation_detail(client, chosen)


def render_dataops_agent(client: Any, search: str = "") -> None:
    """The pre-7.8 DataOps dashboard in one page. The 7.8 navigation shows its two halves as views of the Assistant."""
    render_dataops_tools(client, search)
    render_dataops_history(client, search)
