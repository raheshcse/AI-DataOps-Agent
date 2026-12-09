"""Theme for the VSL Governed DataOps Platform: tokens -> CSS custom properties, Streamlit chrome, Plotly template.

Light and dark are the same stylesheet with a different ``:root`` block, so a theme change never reloads the page and no
component needs to know which theme is active. Every colour here comes from :mod:`dashboard.tokens`.

The preference is kept in ``st.query_params["theme"]`` as well as session state, so it survives a browser reload and can
be shared in a link. Streamlit's own ``.streamlit/config.toml`` theme is deliberately left alone: the two Phase 10 apps
still use it, and this app overrides the chrome it needs.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from dashboard import tokens
from dashboard.tokens import DARK, LIGHT, Palette, palette

THEME_KEY = "vsl_theme"


# ---------------------------------------------------------------------------------------------- theme state
def current_theme() -> str:
    """The active theme: session state, else the ``theme`` query parameter, else light."""
    chosen = st.session_state.get(THEME_KEY)
    if chosen not in tokens.THEMES:
        chosen = st.query_params.get("theme")
    if chosen not in tokens.THEMES:
        chosen = LIGHT
    st.session_state[THEME_KEY] = chosen
    return chosen


def set_theme(theme: str) -> None:
    """Persist the preference in session state and in the URL (so a reload keeps it)."""
    if theme not in tokens.THEMES:
        return
    st.session_state[THEME_KEY] = theme
    try:
        st.query_params["theme"] = theme
    except Exception:  # noqa: BLE001 - a URL that cannot be updated must never break rendering
        pass


def toggle_theme() -> str:
    new = DARK if current_theme() == LIGHT else LIGHT
    set_theme(new)
    return new


# ---------------------------------------------------------------------------------------------- stylesheet
def _root_vars(p: Palette) -> str:
    extra = "".join(f"--vsl-space-{k}:{v};" for k, v in tokens.SPACE.items())
    extra += "".join(f"--vsl-radius-{k}:{v};" for k, v in tokens.RADIUS.items())
    extra += "".join(f"--vsl-motion-{k}:{v};" for k, v in tokens.MOTION.items())
    extra += f"--vsl-font-sans:{tokens.FONT_SANS};--vsl-font-mono:{tokens.FONT_MONO};"
    return p.css_vars() + extra


def stylesheet(theme: str) -> str:
    """The whole stylesheet for one theme. Pure function of the tokens: no I/O, no state."""
    p = palette(theme)
    return f"""
@import url('{tokens.FONT_URL}');
:root {{ {_root_vars(p)} color-scheme: {theme}; }}

/* ---------- Streamlit chrome ---------- */
html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {{
  background: var(--vsl-bg); color: var(--vsl-text); font-family: var(--vsl-font-sans);
}}
[data-testid="stHeader"] {{ background: transparent; height: 0; }}
[data-testid="stToolbar"] {{ right: .6rem; }}
.block-container {{ padding: 1.1rem 1.6rem 3rem; max-width: 1600px; }}
[data-testid="stSidebar"] {{ background: var(--vsl-sidebar); border-right: 1px solid var(--vsl-border); }}
[data-testid="stSidebar"] * {{ color: var(--vsl-text); }}
[data-testid="stSidebarContent"] {{ padding-top: 0; }}
[data-testid="stSidebarHeader"], [data-testid="stSidebarUserContent"] {{ padding-top: .4rem; }}
h1, h2, h3, h4 {{ font-family: var(--vsl-font-sans); color: var(--vsl-text); letter-spacing: -.01em; }}
code, pre, kbd, .vsl-mono {{ font-family: var(--vsl-font-mono); font-size: .86em; }}
a {{ color: var(--vsl-link); }}
hr {{ border-color: var(--vsl-border); }}

/* inputs, selects, tabs, expanders: follow the palette in both themes */
[data-baseweb="input"] input, [data-baseweb="textarea"] textarea, [data-baseweb="select"] > div, .stTextInput input {{
  background: var(--vsl-card) !important; color: var(--vsl-text) !important;
  border-color: var(--vsl-border) !important; border-radius: var(--vsl-radius-sm) !important;
}}
[data-baseweb="popover"] li, [data-baseweb="menu"] {{ background: var(--vsl-card) !important; color: var(--vsl-text) !important; }}
.stTabs [data-baseweb="tab-list"] {{ gap: .35rem; border-bottom: 1px solid var(--vsl-border); }}
.stTabs [data-baseweb="tab"] {{ color: var(--vsl-text-muted); font-weight: 600; border-radius: var(--vsl-radius-sm) var(--vsl-radius-sm) 0 0; }}
.stTabs [aria-selected="true"] {{ color: var(--vsl-primary); background: var(--vsl-primary-soft); }}
[data-testid="stExpander"] {{ border: 1px solid var(--vsl-border); border-radius: var(--vsl-radius-md); background: var(--vsl-card); }}
[data-testid="stExpander"] summary {{ color: var(--vsl-text); }}
[data-testid="stDataFrame"], [data-testid="stTable"] {{ border: 1px solid var(--vsl-border); border-radius: var(--vsl-radius-md); }}
[data-testid="stMetric"] {{ background: var(--vsl-card); border: 1px solid var(--vsl-border);
  border-radius: var(--vsl-radius-md); padding: .7rem .9rem; }}
[data-testid="stMetricValue"] {{ font-variant-numeric: tabular-nums; color: var(--vsl-text); }}
[data-testid="stMetricLabel"] p {{ color: var(--vsl-text-muted); }}
[data-testid="stNotification"], [data-testid="stAlert"] {{ border-radius: var(--vsl-radius-md); }}

/* buttons: primary = cobalt fill, secondary = outlined card */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {{
  border-radius: var(--vsl-radius-sm); border: 1px solid var(--vsl-border); background: var(--vsl-card);
  color: var(--vsl-text); font-weight: 600; transition: background var(--vsl-motion-fast), border-color var(--vsl-motion-fast);
}}
.stButton > button:hover, .stDownloadButton > button:hover, .stFormSubmitButton > button:hover {{
  border-color: var(--vsl-primary); color: var(--vsl-primary); background: var(--vsl-primary-soft);
}}
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primary"] {{
  background: var(--vsl-primary); border-color: var(--vsl-primary); color: var(--vsl-text-inverse);
}}
.stButton > button[kind="primary"]:hover {{ background: var(--vsl-primary-hover); border-color: var(--vsl-primary-hover); color: var(--vsl-text-inverse); }}

/* visible focus everywhere (WCAG 2.2 focus appearance) */
a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible, textarea:focus-visible,
summary:focus-visible, [role="radio"]:focus-visible, [role="tab"]:focus-visible, [data-baseweb="select"]:focus-within {{
  outline: 3px solid var(--vsl-focus) !important; outline-offset: 2px; border-radius: var(--vsl-radius-sm);
}}

/* ---------- sidebar navigation ---------- */
.vsl-brand {{ display: flex; align-items: center; gap: .65rem; padding: 1rem .25rem .9rem; }}
.vsl-brand-mark {{ width: 40px; height: 40px; border-radius: var(--vsl-radius-md); flex: 0 0 40px;
  background: linear-gradient(135deg, var(--vsl-primary), var(--vsl-cyan)); color: var(--vsl-hero-text);
  display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 1.15rem;
  box-shadow: var(--vsl-shadow); }}
.vsl-brand-name {{ font-weight: 700; font-size: .98rem; line-height: 1.15; color: var(--vsl-text); }}
.vsl-brand-name span {{ display: block; font-weight: 500; color: var(--vsl-text-muted); font-size: .86rem; }}
[data-testid="stSidebar"] .stButton > button {{
  width: 100%; justify-content: flex-start; gap: .6rem; background: transparent; border: 1px solid transparent;
  color: var(--vsl-text-muted); font-weight: 600; padding: .5rem .7rem; text-align: left;
}}
[data-testid="stSidebar"] .stButton > button:hover {{ background: var(--vsl-elevated); color: var(--vsl-text); border-color: transparent; }}
[data-testid="stSidebar"] .stButton > button[kind="primary"] {{
  background: var(--vsl-primary-soft); color: var(--vsl-primary-on-soft); border-color: transparent;
  box-shadow: inset 3px 0 0 var(--vsl-primary);
}}
[data-testid="stSidebar"] .stButton > button[kind="primary"]:hover {{ background: var(--vsl-primary-soft); color: var(--vsl-primary-on-soft); }}
.vsl-nav-group {{ color: var(--vsl-text-muted); font-size: .72rem; font-weight: 700; letter-spacing: .08em;
  text-transform: uppercase; margin: .9rem 0 .25rem .7rem; }}
.vsl-sidebar-foot {{ margin-top: 1.2rem; padding: .9rem .8rem; border-radius: var(--vsl-radius-md);
  background: linear-gradient(160deg, var(--vsl-primary-soft), var(--vsl-violet-soft)); }}
.vsl-sidebar-foot strong {{ display: block; font-size: .86rem; color: var(--vsl-text); }}
.vsl-sidebar-foot span {{ font-size: .76rem; color: var(--vsl-text-muted); }}

/* ---------- top bar ---------- */
.vsl-topbar {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 1rem; flex-wrap: wrap;
  margin-bottom: 1rem; }}
.vsl-crumbs {{ font-size: .78rem; color: var(--vsl-text-muted); margin-bottom: .15rem; }}
.vsl-crumbs b {{ color: var(--vsl-text); font-weight: 600; }}
.vsl-title {{ font-size: 1.65rem; font-weight: 700; margin: 0; line-height: 1.2; }}
.vsl-subtitle {{ color: var(--vsl-text-muted); margin: .2rem 0 0; font-size: .92rem; max-width: 80ch; }}
.vsl-user {{ display: flex; align-items: center; gap: .6rem; padding: .35rem .75rem .35rem .4rem;
  border: 1px solid var(--vsl-border); border-radius: var(--vsl-radius-pill); background: var(--vsl-card); }}
.vsl-avatar {{ width: 34px; height: 34px; border-radius: 50%; display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, var(--vsl-primary), var(--vsl-violet)); color: var(--vsl-hero-text);
  font-weight: 700; font-size: .82rem; }}
.vsl-user-name {{ font-size: .84rem; font-weight: 600; line-height: 1.1; }}
.vsl-user-role {{ font-size: .74rem; color: var(--vsl-text-muted); }}

/* ---------- hero ---------- */
.vsl-hero {{ position: relative; overflow: hidden; border-radius: var(--vsl-radius-lg); padding: 1.35rem 1.6rem;
  background: linear-gradient(110deg, var(--vsl-hero-from), var(--vsl-hero-via) 48%, var(--vsl-hero-to));
  color: var(--vsl-hero-text); box-shadow: var(--vsl-shadow-lg); margin-bottom: 1.1rem;
  display: flex; align-items: center; justify-content: space-between; gap: 1.5rem; flex-wrap: wrap; }}
.vsl-hero::after {{ content: ""; position: absolute; inset: 0;
  background: radial-gradient(120% 90% at 85% 15%, rgba(255,255,255,.18), transparent 60%); pointer-events: none; }}
.vsl-hero h2 {{ color: var(--vsl-hero-text); margin: 0; font-size: 1.5rem; font-weight: 700; }}
.vsl-hero p {{ margin: .25rem 0 0; color: var(--vsl-hero-text); opacity: .92; font-size: .92rem; }}
.vsl-hero-facts {{ display: grid; gap: .3rem; position: relative; z-index: 1; }}
.vsl-hero-fact {{ display: flex; align-items: center; gap: .5rem; font-size: .88rem; font-weight: 600; }}
.vsl-hero-tick {{ width: 20px; height: 20px; border-radius: 50%; background: rgba(255,255,255,.22);
  display: inline-flex; align-items: center; justify-content: center; font-size: .72rem; }}

/* ---------- cards ---------- */
.vsl-card {{ background: var(--vsl-card); border: 1px solid var(--vsl-border); border-radius: var(--vsl-radius-lg);
  padding: 1rem 1.1rem; box-shadow: var(--vsl-shadow); height: 100%; }}
.vsl-card h3 {{ margin: 0 0 .15rem; font-size: 1rem; font-weight: 700; }}
.vsl-card-note {{ color: var(--vsl-text-muted); font-size: .8rem; margin: 0 0 .6rem; }}
.vsl-kpi {{ display: flex; gap: .8rem; align-items: flex-start; border-left: 4px solid var(--vsl-tone, var(--vsl-primary)); }}
.vsl-kpi-icon {{ width: 42px; height: 42px; flex: 0 0 42px; border-radius: var(--vsl-radius-md);
  display: flex; align-items: center; justify-content: center; font-size: 1.2rem;
  background: var(--vsl-tone-soft, var(--vsl-primary-soft)); color: var(--vsl-tone-on-soft, var(--vsl-primary-on-soft)); }}
.vsl-kpi-label {{ color: var(--vsl-text-muted); font-size: .84rem; font-weight: 600; }}
.vsl-kpi-value {{ font-size: 1.72rem; font-weight: 700; line-height: 1.15; font-variant-numeric: tabular-nums; }}
.vsl-kpi-foot {{ font-size: .78rem; color: var(--vsl-text-muted); margin-top: .1rem; }}

/* ---------- lifecycle ---------- */
.vsl-flow {{ display: flex; align-items: stretch; gap: .35rem; flex-wrap: wrap; }}
.vsl-stage {{ flex: 1 1 110px; min-width: 104px; border-radius: var(--vsl-radius-md); padding: .7rem .5rem;
  text-align: center; background: var(--vsl-tone-soft); border: 1px solid var(--vsl-border); }}
.vsl-stage-icon {{ font-size: 1.1rem; color: var(--vsl-tone-on-soft); }}
.vsl-stage-name {{ font-size: .8rem; font-weight: 600; color: var(--vsl-text-muted); margin-top: .1rem; }}
.vsl-stage-value {{ font-size: 1.25rem; font-weight: 700; font-variant-numeric: tabular-nums; }}
.vsl-flow-arrow {{ align-self: center; color: var(--vsl-text-muted); font-size: 1rem; }}

/* ---------- badges, tables, timeline ---------- */
.vsl-badge {{ display: inline-flex; align-items: center; gap: .3rem; padding: .1rem .55rem; border-radius: var(--vsl-radius-pill);
  font-size: .78rem; font-weight: 600; background: var(--vsl-tone-soft); color: var(--vsl-tone-on-soft);
  border: 1px solid transparent; white-space: nowrap; }}
.vsl-table-wrap {{ overflow-x: auto; }}
table.vsl-table {{ width: 100%; border-collapse: collapse; font-size: .85rem; }}
table.vsl-table th {{ text-align: left; font-weight: 600; color: var(--vsl-text-muted); background: var(--vsl-elevated);
  padding: .5rem .6rem; white-space: nowrap; position: sticky; top: 0; }}
table.vsl-table td {{ padding: .5rem .6rem; border-top: 1px solid var(--vsl-border); vertical-align: middle; }}
table.vsl-table tbody tr:hover td {{ background: var(--vsl-elevated); }}
table.vsl-table td.vsl-id {{ font-family: var(--vsl-font-mono); color: var(--vsl-link); font-size: .8rem; }}
table.vsl-table td.vsl-num {{ text-align: right; font-variant-numeric: tabular-nums; }}
.vsl-timeline {{ list-style: none; margin: 0; padding: 0; }}
.vsl-timeline li {{ display: flex; gap: .65rem; padding: .5rem 0; border-top: 1px solid var(--vsl-border); }}
.vsl-timeline li:first-child {{ border-top: 0; }}
.vsl-dot {{ width: 28px; height: 28px; flex: 0 0 28px; border-radius: 50%; display: flex; align-items: center;
  justify-content: center; background: var(--vsl-tone-soft); color: var(--vsl-tone-on-soft); font-size: .8rem; }}
.vsl-tl-title {{ font-size: .86rem; font-weight: 600; }}
.vsl-tl-time {{ font-size: .76rem; color: var(--vsl-text-muted); }}
.vsl-kv {{ display: grid; grid-template-columns: minmax(130px, max-content) 1fr; gap: .3rem .9rem; font-size: .86rem; }}
.vsl-kv dt {{ color: var(--vsl-text-muted); }}
.vsl-kv dd {{ margin: 0; font-family: var(--vsl-font-mono); font-size: .82rem; overflow-wrap: anywhere; }}

/* ---------- states ---------- */
.vsl-state {{ border-radius: var(--vsl-radius-md); padding: .85rem 1rem; margin: .5rem 0; border: 1px solid var(--vsl-border);
  background: var(--vsl-card); }}
.vsl-state strong {{ display: block; margin-bottom: .15rem; }}
.vsl-state p {{ margin: 0; color: var(--vsl-text-muted); font-size: .86rem; }}
.vsl-state-empty {{ border-style: dashed; text-align: center; }}
.vsl-state-unavailable {{ border-left: 4px solid var(--vsl-warning);
  background: repeating-linear-gradient(135deg, var(--vsl-card) 0 10px, var(--vsl-elevated) 10px 12px); }}
.vsl-state-error {{ border-left: 4px solid var(--vsl-danger); }}
.vsl-state-demo {{ border-left: 4px solid var(--vsl-violet); background: var(--vsl-violet-soft); }}
.vsl-state-demo p {{ color: var(--vsl-violet-on-soft); }}

/* ---------- responsive ---------- */
@media (max-width: 1100px) {{ .block-container {{ padding-left: 1rem; padding-right: 1rem; }}
  .vsl-hero {{ padding: 1.1rem; }} .vsl-title {{ font-size: 1.4rem; }} }}
@media (max-width: 760px) {{ .vsl-topbar {{ flex-direction: column; align-items: stretch; }}
  .vsl-kpi-value {{ font-size: 1.45rem; }} .vsl-hero h2 {{ font-size: 1.25rem; }}
  .vsl-stage {{ flex-basis: 45%; }} .vsl-flow-arrow {{ display: none; }}
  .vsl-kv {{ grid-template-columns: 1fr; }} .vsl-user-name, .vsl-user-role {{ display: none; }} }}
@media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; animation: none !important; }} }}
@media print {{ [data-testid="stSidebar"] {{ display: none; }} .vsl-card {{ box-shadow: none; }} }}
"""


def apply_theme(theme: str | None = None) -> str:
    """Inject the stylesheet for the active theme. Returns the theme that was applied."""
    active = theme or current_theme()
    st.markdown(f"<style>{stylesheet(active)}</style>", unsafe_allow_html=True)
    return active


# ---------------------------------------------------------------------------------------------- charts
def chart_colours(theme: str) -> list[str]:
    """The categorical sequence: cobalt, violet, cyan, then status hues. Order is stable, so a series keeps its colour."""
    p = palette(theme)
    return [p.primary, p.violet, p.cyan, p.success, p.warning, p.danger, p.info]


def plotly_layout(theme: str, *, height: int = 260, legend: bool = True, margin: tuple[int, int, int, int] = (8, 8, 28, 8)) -> dict[str, Any]:
    """Layout arguments shared by every chart, so charts match the theme without repeating colours."""
    p = palette(theme)
    left, right, top, bottom = margin
    return {
        "height": height,
        "margin": {"l": left, "r": right, "t": top, "b": bottom},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"family": "Inter, system-ui, sans-serif", "size": 12, "color": p.text_muted},
        "colorway": chart_colours(theme),
        "xaxis": {"gridcolor": p.grid, "linecolor": p.border, "zerolinecolor": p.grid, "tickfont": {"color": p.text_muted}},
        "yaxis": {"gridcolor": p.grid, "linecolor": p.border, "zerolinecolor": p.grid, "tickfont": {"color": p.text_muted}},
        "legend": {"orientation": "h", "y": 1.16, "x": 0, "font": {"color": p.text_muted},
                   "bgcolor": "rgba(0,0,0,0)"} if legend else {},
        "showlegend": legend,
        "hoverlabel": {"bgcolor": p.card, "bordercolor": p.border, "font": {"color": p.text}},
    }
