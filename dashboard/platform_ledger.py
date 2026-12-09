"""VerbaLedger Explorer, Environment Registry and Settings (Phase 7.8).

The Explorer presents evidence exactly as the backend reports it, including when that evidence is incomplete: a chain
that does not verify, events still waiting in the outbox, and degraded mode are shown plainly rather than smoothed over.
The Environment Registry is read-only by construction - the API exposes no route that changes a registry entry or an
allow-list, so there is no control here that could. Settings holds appearance, interface preferences and safe
configuration facts; it never displays a token, key or credential.
"""

from __future__ import annotations

from typing import Any, Mapping

import streamlit as st

from dashboard import components as c
from dashboard import config
from dashboard import platform_data as pd
from dashboard import platform_ui as ui
from dashboard.theme import DARK, LIGHT, current_theme, set_theme
from dashboard.tokens import BRAND

EVENT_COLUMNS = (("sequence", "#"), ("entry_type", "Entry type"), ("outcome", "Outcome"), ("decision_id", "Decision"),
                 ("entry_id", "Entry"), ("timestamp", "Recorded"))
EVENT_RENDERERS = {"entry_id": c.id_cell, "decision_id": c.id_cell, "outcome": c.badge_cell, "timestamp": c.time_cell}


# ============================================================================================== H. VerbaLedger
def render_verbaledger(client: Any, search: str = "") -> None:
    status = ui.cached("gov_status", lambda: client.governance_status())
    integrity = ui.cached("ledger_integrity", lambda: client.ledger_integrity())
    summary = ui.cached("ledger_summary", lambda: client.ledger_summary())

    state_col, integrity_col = st.columns([2, 3], gap="medium")
    with state_col:
        with st.container(border=True):
            st.markdown("### Ledger state")
            if ui.guard(status, "governance status"):
                body = status.data if isinstance(status.data, dict) else {}
                outbox = body.get("outbox") if isinstance(body.get("outbox"), Mapping) else {}
                pending = outbox.get("pending")
                st.markdown(" ".join([c.badge_html(body.get("mode"), label=f"Mode: {c.human(body.get('mode'))}"),
                                      c.badge_html("ok" if body.get("chain_verified") else "error",
                                                   label="Chain verified" if body.get("chain_verified") else "Chain NOT verified")]),
                            unsafe_allow_html=True)
                c.kv([("Backend", body.get("backend")), ("Entries", body.get("entries")),
                      ("Outbox pending", pending), ("Outbox delivered", outbox.get("delivered")),
                      ("Mode reason", body.get("reason")), ("Since", c.when(body.get("since")))])
                if body.get("mode") != "normal":
                    c.unavailable("The ledger is in degraded mode",
                                  "While degraded, the backend starts no new authorisation and no new execution claim. "
                                  "Only a governance authority can end degraded mode, and only once the chain verifies "
                                  "and the outbox is empty.",
                                  how_to_fix="This is done with the backend command line, not from any screen.")
                if isinstance(pending, int) and pending:
                    c.unavailable(f"{pending} event(s) are waiting in the outbox",
                                  "Evidence recorded after an effect is held in a transactional outbox until it reaches "
                                  "the ledger. Any operation whose evidence is still pending is reported as not fully "
                                  "audited, never as complete.")
    with integrity_col:
        with st.container(border=True):
            st.markdown("### Hash-chain integrity")
            if ui.guard(integrity, "the ledger integrity check"):
                body = integrity.data if isinstance(integrity.data, dict) else {}
                ok = bool(body.get("ok", body.get("verified")))
                st.markdown(c.badge_html("ok" if ok else "error",
                                         label="Integrity verified" if ok else "Integrity check FAILED"),
                            unsafe_allow_html=True)
                c.kv([(k, v) for k, v in body.items() if not isinstance(v, (dict, list))][:10])
                if not ok:
                    c.error_state("The hash chain does not verify",
                                  "Evidence from this ledger cannot be trusted while the chain is broken, and the "
                                  "backend blocks new authorisations.",
                                  hint="The first failing record is reported by the API; nothing here repairs anything.")

    if summary.ok and isinstance(summary.data, dict):
        counts = summary.data.get("by_type") if isinstance(summary.data.get("by_type"), Mapping) else {}
        if counts:
            tiles = st.columns(min(len(counts), 6), gap="small")
            for tile, (name, value) in zip(tiles, sorted(counts.items(), key=lambda kv: -kv[1])[:6]):
                with tile:
                    c.kpi(c.human(name), value, tone="violet", icon="◆")

    st.markdown("### Events")
    filters = st.columns([2, 2, 1], gap="small")
    with filters[0]:
        outcome = st.text_input("Outcome filter", key="led_outcome", placeholder="for example execution_result",
                                help="Server-side filter on the recorded outcome code.")
    with filters[1]:
        decision = st.text_input("Decision id", key="led_decision", placeholder="correlate one decision",
                                 help="Server-side filter: shows every event of one governance decision.")
    with filters[2]:
        order_newest = st.toggle("Newest first", value=True, key="led_order")

    events = ui.cached(f"led_events_{outcome}_{decision}_{order_newest}",
                       lambda: client.ledger_events(limit=100, order="desc" if order_newest else "asc",
                                                    outcome=outcome or None, decision_id=decision or None))
    if not ui.guard(events, "ledger events"):
        return
    body = events.data if isinstance(events.data, dict) else {}
    view = body.get("view") if isinstance(body.get("view"), Mapping) else {}
    if view.get("complete") is False:
        c.unavailable("This view does not cover the whole ledger",
                      "The API reports that the readable snapshot is incomplete, so counts and searches here cover only "
                      "the part it could read.")
    rows = [{"sequence": e.get("sequence"), "entry_type": e.get("entry_type"), "outcome": e.get("outcome"),
             "decision_id": e.get("decision_id"), "entry_id": e.get("entry_id"), "timestamp": e.get("timestamp"),
             "incident_id": e.get("incident_id"), "action": e.get("action")}
            for e in ui.items_of(events)]
    shown = ui.paged_table("led_table", EVENT_COLUMNS, rows, renderers=EVENT_RENDERERS,
                           sort_keys=("sequence", "timestamp", "outcome"), search=search,
                           caption=f"{body.get('total', len(rows))} events match the server-side filters",
                           empty="No ledger events match these filters.")
    chosen = ui.pick("Event", [str(r["entry_id"]) for r in shown], "led_pick")
    if not chosen:
        return
    detail, trace = st.columns([3, 2], gap="medium")
    with detail:
        with st.container(border=True):
            st.markdown("#### Event")
            record = ui.cached(f"led_event_{chosen}", lambda: client.ledger_event(chosen))
            if ui.guard(record, f"ledger event {chosen}"):
                payload = record.data.get("event") if isinstance(record.data, dict) else record.data
                st.json(payload or {}, expanded=True)
    with trace:
        with st.container(border=True):
            st.markdown("#### Correlated decision")
            row = next((r for r in rows if str(r["entry_id"]) == chosen), {})
            did = row.get("decision_id")
            if not did:
                c.empty_state("This event carries no decision id, so it cannot be correlated.")
            else:
                traced = ui.cached(f"led_trace_{did}", lambda: client.ledger_trace(decision_id=str(did)))
                if ui.guard(traced, "the causal trace"):
                    items = ui.items_of(traced) or (traced.data.get("events") if isinstance(traced.data, dict) else [])
                    c.table((("sequence", "#"), ("entry_type", "Entry type"), ("outcome", "Outcome")),
                            [dict(i) for i in (items or []) if isinstance(i, Mapping)],
                            renderers={"outcome": c.badge_cell},
                            empty="The API returned no correlated events for this decision.")


# ============================================================================================== I. Environments
def render_environments(client: Any, search: str = "") -> None:
    status = ui.cached("gov_status", lambda: client.governance_status())
    operations = ui.cached("env_ops", lambda: pd.load_operations(client))
    databases = ui.cached("databases", lambda: client.databases())

    with st.container(border=True):
        st.markdown("### Write restrictions")
        if ui.guard(status, "governance status"):
            body = status.data if isinstance(status.data, dict) else {}
            approved = body.get("write_targets_approved")
            st.markdown(" ".join([
                c.badge_html("ok" if approved else "warning", label=f"Approved write targets: {approved}"),
                c.badge_html("ok" if body.get("writer_ready") else "warning",
                             label="Writer ready" if body.get("writer_ready") else "Writer not approved"),
                c.badge_html("ok" if body.get("verifier_ready") else "warning",
                             label="Verifier ready" if body.get("verifier_ready") else "Verifier not approved")]),
                unsafe_allow_html=True)
            if not approved:
                c.unavailable("No environment accepts a governed database write",
                              "The write allow-list is empty, so the Gateway classifies every database update against an "
                              "unapproved target as CRITICAL and blocks it before any approval request is created.",
                              how_to_fix="Adding a target is an owner decision taken in backend configuration. There is "
                                         "no control on this screen that can change it.")
            c.kv([("Writer reasons", ", ".join(str(r) for r in (body.get("writer_reasons") or [])) or None),
                  ("Verifier reasons", ", ".join(str(r) for r in (body.get("verifier_reasons") or [])) or None),
                  ("Policy set", body.get("policy_set_version"))])

    st.markdown("### Environments seen by the platform")
    if operations.ok:
        rows = pd.environments_from(operations, status)
        ui.paged_table("env_table",
                       (("environment_id", "Environment"), ("environment_class", "Class"),
                        ("operations", "Operations"), ("writable", "Governed writes possible")),
                       rows, renderers={"environment_class": c.badge_cell, "writable": c.badge_cell},
                       sort_keys=("environment_id", "operations"), search=search,
                       empty="No operation has named an environment yet.",
                       caption="Classification is the backend registry's, recorded on each operation.")
        st.caption("A class of production or non_production_unapproved can never be written to. The registry itself "
                   "lives in backend configuration; this is a read-only view of what it decided.")
    else:
        c.show_problem(operations.problem, "the operation list")

    st.markdown("### Database sources")
    if ui.guard(databases, "the database source list"):
        rows = [dict(d) for d in ui.items_of(databases)]
        if not rows and isinstance(databases.data, list):
            rows = [dict(d) for d in databases.data if isinstance(d, Mapping)]
        c.table((("key", "Source"), ("database", "Database"), ("purpose", "Purpose"), ("state", "State")),
                rows, renderers={"state": c.badge_cell},
                empty="The API reported no configured database sources.")
        st.caption("Every source here is opened read-only. The Database Explorer in the Operations Dashboard lists "
                   "tables and rows; no interface in this project can write to one.")


# ============================================================================================== J. Settings
def render_settings(client: Any, search: str = "") -> None:
    appearance, interface = st.columns(2, gap="medium")
    with appearance:
        with st.container(border=True):
            st.markdown("### Appearance")
            theme = current_theme()
            chosen = st.radio("Theme", (LIGHT, DARK), index=0 if theme == LIGHT else 1, key="set_theme",
                              format_func=lambda t: "Light" if t == LIGHT else "Dark", horizontal=True,
                              help="Electric Cobalt in both themes. The choice is kept in the URL, so a reload and a "
                                   "shared link keep it.")
            if chosen != theme:
                set_theme(chosen)
                st.rerun()
            st.caption("Colour is never the only signal on this interface: every status carries a glyph and its text, "
                       "and the palette is checked against WCAG 2.2 AA contrast by the test suite.")
    with interface:
        with st.container(border=True):
            st.markdown("### Interface preferences")
            st.slider("Rows per table", min_value=5, max_value=50, value=int(st.session_state.get("vsl_page_size", 10)),
                      step=5, key="vsl_page_size",
                      help="Applies to the paged tables in this session.")
            st.toggle("Show relative times in activity feeds", value=bool(st.session_state.get("vsl_relative", True)),
                      key="vsl_relative", help="Absolute UTC times are always available in the tooltip.")
            st.caption("Preferences apply to this browser session. Nothing is written to disk by the interface.")

    with st.container(border=True):
        st.markdown("### Connection")
        health = ui.cached("settings_health", lambda: client.health())
        ready = ui.cached("settings_ready", lambda: client.ready())
        c.kv([("API base URL", client.base_url), ("Platform token", "configured" if client.has_token else "NOT configured"),
              ("Operations Dashboard", config.ops_dashboard_url()), ("VerbaLedger Explorer", config.ledger_explorer_url())])
        if health.ok and isinstance(health.data, dict):
            c.kv([("API status", health.data.get("status")), ("API version", health.data.get("version")),
                  ("Environment", health.data.get("environment") or health.data.get("app_env"))])
        else:
            c.show_problem(health.problem, "the API health endpoint")
        if ready.ok and isinstance(ready.data, dict):
            checks = ready.data.get("checks") or {}
            c.table((("check", "Readiness check"), ("value", "Value")),
                    [{"check": k, "value": v} for k, v in checks.items() if not isinstance(v, (dict, list))])
        st.caption("No token, key, credential or connection string is shown here or anywhere else in this interface.")

    with st.container(border=True):
        st.markdown("### What this token may do")
        st.caption("Measured, not assumed: each capability is one real request, and the answer is what the API returned.")
        if st.button("Run capability check", key="set_probe", icon=":material/fact_check:"):
            ui.invalidate("probe")
        probes = ui.cached("probe", lambda: _probe(client))
        c.table((("capability", "Capability"), ("permission", "Permission"), ("result", "Result")), probes,
                renderers={"result": c.badge_cell}, empty="The capability check has not been run.")

    with st.container(border=True):
        st.markdown("### About")
        c.kv([("Application", BRAND.name), ("Interface", "Phase 7.8 platform interface (Streamlit)"),
              ("Backend milestones", "7.1-7.7: approvals, operation lifecycle, Gateway, governed execution, "
                                     "independent verification, VerbaLedger"),
              ("Design identity", "Electric Cobalt, bold, light and dark")])
        st.caption("This interface decides nothing. Governance, approval, execution and verification outcomes are the "
                   "backend's; the interface shows them and relays an approver's own decision request.")


def _probe(client: Any) -> list[dict[str, Any]]:
    """One small request per capability. 200 means allowed, 403 means the role lacks it, 503 means not configured."""
    checks = (("Read incidents", "incident:read", lambda: client.incidents(limit=1)),
              ("Read operations", "operation:read", lambda: client.operations(limit=1)),
              ("List approvals", "approval:list", lambda: client.approvals(status="pending", limit=1)),
              ("Read the VerbaLedger", "ledger:read", lambda: client.ledger_summary()),
              ("Read database sources", "database:read", lambda: client.databases()))
    rows = []
    for name, permission, call in checks:
        result = call()
        if result.ok:
            outcome = "allowed"
        elif result.problem is not None and result.problem.kind == "forbidden":
            outcome = "not permitted"
        elif result.problem is not None and result.problem.kind == "unauthenticated":
            outcome = "token rejected"
        elif result.problem is not None and result.problem.kind == "unavailable":
            outcome = "not configured"
        else:
            outcome = "error"
        rows.append({"capability": name, "permission": permission, "result": outcome})
    return rows
