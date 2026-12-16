"""VSL Governed DataOps Platform - the unified operator interface (Phase 7.8).

    streamlit run dashboard/platform_app.py --server.port 8503

One Streamlit application: a persistent sidebar, a header with search, notifications and the theme switch, and seven
sections over the authenticated ``/api/v1`` surface. It reads the backend through :class:`dashboard.platform_client.PlatformClient`
and nothing else - no database, no ledger file, no governance import - so the interface cannot decide, approve, execute
or verify anything. Every governance answer on screen was produced by the backend.

The two Phase 10 apps (Operations Dashboard, VerbaLedger Explorer) are untouched and still run on 8501 and 8502.
"""

from __future__ import annotations

from html import escape
from typing import Callable

import streamlit as st

from dashboard import runtime
from dashboard import platform_data as pd
from dashboard.components import sidebar_footer, topbar
from dashboard.theme import apply_theme, current_theme, set_theme
from dashboard.tokens import BRAND, DARK, LIGHT
from dashboard.platform_governance import render_approvals
from dashboard.platform_ledger import render_environments, render_settings
from dashboard.platform_sections import render_overview
from dashboard.platform_workspaces import render_assistant, render_audit, render_governance_agent, render_operations

# (key, label, material icon, group, subtitle). ``key`` is stable: deep links and tests use it, labels are what people read.
SECTIONS: tuple[tuple[str, str, str, str, str], ...] = (
    ("overview", "Overview", ":material/home:", "Platform",
     "Platform health, data quality, incidents, approvals and recent governed actions"),
    ("assistant", "DataOps Assistant", ":material/chat:", "Platform",
     "Ask about pipelines, incidents, operations and governance; start the read-only investigation agent"),
    ("operations", "Operations Monitor", ":material/play_circle:", "Platform",
     "Operation lifecycle, execution status, errors, uncertain outcomes and independent verification"),
    ("approvals", "Approvals", ":material/task_alt:", "Control & Assurance",
     "The approval queue, what each request binds, and decisions by authorised approvers"),
    ("audit", "Governed Actions & Audit", ":material/shield:", "Control & Assurance",
     "Action Monitor and the VerbaLedger Explorer: decisions, approvals and tamper-evident evidence"),
    ("governance_agent", "Governance Agent", ":material/verified_user:", "Control & Assurance",
     "The read-only governance agent: ledger integrity, governance decisions, approvals and operation traces"),
    ("environments", "Environments", ":material/dns:", "System",
     "Registered environments, their classification and write restrictions"),
    ("settings", "Settings", ":material/settings:", "System",
     "Appearance, interface preferences, connection and build information"),
)
RENDERERS: dict[str, Callable[..., None]] = {
    "overview": render_overview, "assistant": render_assistant, "operations": render_operations,
    "approvals": render_approvals, "audit": render_audit, "governance_agent": render_governance_agent, "environments": render_environments,
    "settings": render_settings,
}
# Pre-7.8 deep links keep working: (section, the view key that section uses, the view to open).
LEGACY: dict[str, tuple[str, str | None, str | None]] = {
    "dataops": ("assistant", "assistant_view", "Tools and pipelines"), "verba": ("governance_agent", None, None),
    "governance": ("audit", "audit_view", "Action Monitor"), "execution": ("operations", "operations_view", "Execution"),
    "verification": ("operations", "operations_view", "Verification"), "ledger": ("audit", "audit_view", "VerbaLedger Explorer"),
}
SECTION_KEY = "vsl_section"
SEARCH_KEY = "vsl_search"

st.set_page_config(page_title="VSL Governed DataOps Platform", page_icon=":material/hub:", layout="wide",
                   initial_sidebar_state="expanded")


def resolve(key: object) -> str | None:
    """A current section key, or a pre-7.8 key mapped onto its new home (which also opens the matching view)."""
    if key in RENDERERS:
        return str(key)
    if key in LEGACY:
        section, view_key, view = LEGACY[str(key)]
        if view_key and view:
            st.session_state.setdefault(view_key, view)
        return section
    return None


def current_section() -> str:
    chosen = resolve(st.session_state.get(SECTION_KEY)) or resolve(st.query_params.get("section"))
    return chosen or "overview"


def go_to(key: str) -> None:
    """Move to a section and keep the URL in step, so a page can be bookmarked and shared."""
    key = resolve(key) or ""
    if key not in RENDERERS:
        return
    st.session_state[SECTION_KEY] = key
    try:
        st.query_params["section"] = key
    except Exception:  # noqa: BLE001 - navigation must work even if the URL cannot be updated
        pass


def meta(key: str) -> tuple[str, str, str, str, str]:
    return next(s for s in SECTIONS if s[0] == key)


def sidebar(active: str) -> str | None:
    """Brand, grouped navigation and connection state. Returns a section key when one was clicked."""
    st.sidebar.markdown(
        f'<div class="vsl-brand"><div class="vsl-brand-mark" aria-hidden="true">{BRAND.short[:1]}</div>'
        f'<div class="vsl-brand-name">{BRAND.short}<span>Governed DataOps</span></div></div>',
        unsafe_allow_html=True)
    clicked: str | None = None
    group = ""
    for key, label, icon, section_group, _ in SECTIONS:
        if section_group != group:
            group = section_group
            st.sidebar.markdown(f'<div class="vsl-nav-group">{escape(group.upper())}</div>', unsafe_allow_html=True)
        if st.sidebar.button(label, key=f"nav_{key}", icon=icon, use_container_width=True,
                             type="primary" if key == active else "secondary"):
            clicked = key
    sidebar_footer()
    return clicked


def header(active: str, client, alerts: int) -> None:
    """Title and breadcrumbs, the search box, the notification count and the theme switch."""
    _, label, _, group, subtitle = meta(active)
    left, right = st.columns([3, 2], vertical_alignment="center")
    with left:
        topbar(label, subtitle, crumbs=(BRAND.name, group, label),
               user={"initials": BRAND.short[:2], "name": "Platform operator",
                     "role": "Read-only access"})
    with right:
        search_col, bell_col, theme_col = st.columns([5, 2, 2], vertical_alignment="bottom")
        with search_col:
            st.text_input("Search", key=SEARCH_KEY, placeholder="Filter this section…",
                          label_visibility="collapsed",
                          help="Filters the table in the section you are looking at. It is not a server-side search.")
        with bell_col:
            label_text = f"Alerts ({alerts})" if alerts else "Alerts"
            if st.button(label_text, key="vsl_alerts", icon=":material/notifications:", use_container_width=True,
                         help="Pending approvals and any degraded governance state. Opens Approvals."):
                go_to("approvals")
                st.rerun()
        with theme_col:
            dark = current_theme() == DARK
            if st.button("Light" if dark else "Dark", key="vsl_theme_toggle",
                         icon=":material/light_mode:" if dark else ":material/dark_mode:", use_container_width=True,
                         help="Switch between the light and dark Electric Cobalt themes. The choice is kept in the URL."):
                set_theme(LIGHT if dark else DARK)
                st.rerun()


def alert_count(client) -> int:
    """Pending approvals plus one for a degraded ledger. Read once per run and cached for this run only."""
    cached = st.session_state.get("vsl_alerts_value")
    if cached is not None:
        return int(cached)
    total = 0
    pending = pd.pending_approvals(client.approvals(status="pending", limit=1))
    total += pending or 0
    status = client.governance_status()
    if status.ok and isinstance(status.data, dict) and status.data.get("mode") != "normal":
        total += 1
    st.session_state["vsl_alerts_value"] = total
    return total


def main() -> None:
    client = runtime.platform_client()
    apply_theme()

    if "vsl_deep_link" not in st.session_state:          # ?section=...&theme=... on first load only
        st.session_state["vsl_deep_link"] = True
        landing = resolve(st.query_params.get("section"))
        if landing:
            st.session_state[SECTION_KEY] = landing

    active = current_section()
    clicked = sidebar(active)
    if clicked and clicked != active:
        go_to(clicked)
        st.session_state.pop("vsl_alerts_value", None)
        st.rerun()
    go_to(active)

    st.sidebar.divider()
    if st.sidebar.button("Refresh data", key="vsl_refresh", icon=":material/refresh:", use_container_width=True):
        for key in [k for k in st.session_state if str(k).startswith("vsl_cache_")] + ["vsl_alerts_value"]:
            st.session_state.pop(key, None)
        st.rerun()

    if not client.has_token:
        st.warning("Access to the platform service is not set up, so requests will be refused. "
                   "Ask the platform administrator to complete the setup.", icon=":material/lock:")

    header(active, client, alert_count(client))
    RENDERERS[active](client, st.session_state.get(SEARCH_KEY, ""))


main()
