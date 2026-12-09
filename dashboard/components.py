"""Reusable presentation components for the VSL Governed DataOps Platform (Phase 7.8).

Presentation only: no HTTP, no data access, no session state. Every function either returns an HTML string (so it can be
unit-tested without Streamlit) or renders one through ``st.markdown``. Colour comes from the tokens through CSS custom
properties; nothing here contains a hex value.

Two rules this module exists to enforce:

* **Status is never colour alone.** Every badge carries a glyph and its text, so it survives greyscale and colour blindness.
* **Missing data is never drawn as zero.** ``unavailable`` and ``error_state`` are hatched or ruled panels that say what
  is missing and why; a metric with no value shows an em dash, never ``0``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from typing import Any, Callable, Iterable, Mapping, Sequence

import streamlit as st

from dashboard.http_core import Problem
from dashboard.tokens import BRAND, GLYPH_BY_TONE, glyph_for, tone_for
from dashboard.ui_common import HINTS

DASH = "—"  # em dash: shown wherever a value is genuinely unknown


# ---------------------------------------------------------------------------------------------- helpers
def tone_vars(tone: str) -> str:
    """Bind ``--vsl-tone*`` for one subtree, so a component styles itself from a token name alone."""
    return (f"--vsl-tone:var(--vsl-{tone});--vsl-tone-soft:var(--vsl-{tone}-soft);"
            f"--vsl-tone-on-soft:var(--vsl-{tone}-on-soft);")


def human(value: object) -> str:
    """Backend vocabulary made readable without changing its meaning (``PENDING_APPROVAL`` -> ``Pending approval``)."""
    if value is None or value == "":
        return DASH
    raw = str(value)
    text = raw.replace("_", " ").strip()
    plain = raw.replace("_", "").replace("-", "").replace(".", "")
    if "_" in raw or (raw.isupper() and plain.isalpha()):   # SUCCEEDED / PENDING_APPROVAL -> sentence case
        text = text.lower()
    return text[:1].upper() + text[1:]                      # identifiers such as PSET-000001 and EV-01 keep their shape


def number(value: object) -> str:
    """Thousands-separated integer, or an em dash when the value is genuinely unknown (never ``0``)."""
    if isinstance(value, bool) or value is None:
        return DASH if value is None else ("Yes" if value else "No")
    if isinstance(value, (int, float)):
        return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"
    return DASH


def percent(part: object, whole: object, *, digits: int = 1) -> str:
    if not isinstance(part, (int, float)) or not isinstance(whole, (int, float)) or not whole:
        return DASH
    return f"{(part / whole) * 100:.{digits}f}%"


def when(value: object, *, relative: bool = False, now: datetime | None = None) -> str:
    """An ISO-8601 timestamp rendered consistently. Unparseable input is returned trimmed, never invented."""
    if not value:
        return DASH
    text = str(value)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text[:32]
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    if not relative:
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    delta = (now or datetime.now(timezone.utc)) - moment
    seconds = int(delta.total_seconds())
    if seconds < 0:
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    for limit, divisor, unit in ((60, 1, "second"), (3600, 60, "minute"), (86400, 3600, "hour")):
        if seconds < limit:
            count = max(seconds // divisor, 0)
            return "just now" if unit == "second" and count < 5 else f"{count} {unit}{'s' if count != 1 else ''} ago"
    days = seconds // 86400
    return f"{days} day{'s' if days != 1 else ''} ago"


def short(value: object, length: int = 14) -> str:
    text = str(value or "")
    return text if len(text) <= length else text[: length - 1] + "…"


# ---------------------------------------------------------------------------------------------- atoms
def badge_html(value: object, *, label: str | None = None, tone: str | None = None) -> str:
    """A status pill: glyph + text, coloured by token. Unknown values render neutral with their own text."""
    chosen = tone or tone_for(value)
    text = label if label is not None else human(value)
    mark = GLYPH_BY_TONE.get(chosen, "\u00b7")
    return (f'<span class="vsl-badge" style="{tone_vars(chosen)}">'
            f'<span aria-hidden="true">{escape(mark)}</span>{escape(text)}</span>')


def badge(value: object, **kw: Any) -> None:
    st.markdown(badge_html(value, **kw), unsafe_allow_html=True)


def kv_html(pairs: Sequence[tuple[str, object]]) -> str:
    """A definition list for identifiers and digests. Values use the mono face and wrap rather than overflow."""
    body = "".join(f"<dt>{escape(str(k))}</dt><dd>{escape(str(v) if v not in (None, '') else DASH)}</dd>" for k, v in pairs)
    return f'<dl class="vsl-kv">{body}</dl>'


def kv(pairs: Sequence[tuple[str, object]]) -> None:
    st.markdown(kv_html(pairs), unsafe_allow_html=True)


# ---------------------------------------------------------------------------------------------- states
def empty_state(message: str, next_step: str = "") -> None:
    extra = f"<p>{escape(next_step)}</p>" if next_step else ""
    st.markdown(f'<div class="vsl-state vsl-state-empty"><strong>{escape(message)}</strong>{extra}</div>',
                unsafe_allow_html=True)


def unavailable(title: str, reason: str, *, how_to_fix: str = "") -> None:
    """A capability the backend cannot provide. States why and never shows a number in its place."""
    fix = f"<p>{escape(how_to_fix)}</p>" if how_to_fix else ""
    st.markdown(f'<div class="vsl-state vsl-state-unavailable" role="note"><strong>{escape(title)}</strong>'
                f"<p>{escape(reason)}</p>{fix}</div>", unsafe_allow_html=True)


def error_state(title: str, detail: str, *, hint: str = "") -> None:
    extra = f"<p>{escape(hint)}</p>" if hint else ""
    st.markdown(f'<div class="vsl-state vsl-state-error" role="alert"><strong>{escape(title)}</strong>'
                f"<p>{escape(detail)}</p>{extra}</div>", unsafe_allow_html=True)


def show_problem(problem: Problem, what: str) -> None:
    """One honest rendering of an API failure: what failed, the server's own message, and what to do about it."""
    hint = HINTS.get(problem.kind, "")
    bits = [problem.message]
    if problem.status:
        bits.append(f"HTTP {problem.status}")
    if problem.code:
        bits.append(f"code {problem.code}")
    if problem.request_id:
        bits.append(f"request {problem.request_id}")
    error_state(f"Could not load {what}", " · ".join(str(b) for b in bits if b), hint=hint)


def outcome_unknown(problem: Problem, what: str) -> None:
    """A state-changing request whose outcome cannot be known. It is never reported as success or as failure."""
    error_state(f"The outcome of {what} is unknown",
                f"{problem.message} The request was sent once and is never retried automatically.",
                hint="Reload this page and check the current state before trying again.")


def demo_notice(message: str) -> None:
    st.markdown(f'<div class="vsl-state vsl-state-demo"><strong>Illustrative data</strong><p>{escape(message)}</p></div>',
                unsafe_allow_html=True)


# ---------------------------------------------------------------------------------------------- layout
def topbar_html(title: str, subtitle: str = "", *, crumbs: Sequence[str] = (), user: Mapping[str, str] | None = None) -> str:
    trail = ""
    if crumbs:
        parts = [escape(str(c)) for c in crumbs]
        trail = f'<div class="vsl-crumbs">{" / ".join(parts[:-1] + ["<b>" + parts[-1] + "</b>"])}</div>'
    chip = ""
    if user:
        initials = escape(str(user.get("initials", "?")))
        chip = (f'<div class="vsl-user"><span class="vsl-avatar" aria-hidden="true">{initials}</span>'
                f'<span><span class="vsl-user-name">{escape(str(user.get("name", "")))}</span><br>'
                f'<span class="vsl-user-role">{escape(str(user.get("role", "")))}</span></span></div>')
    sub = f'<p class="vsl-subtitle">{escape(subtitle)}</p>' if subtitle else ""
    return f'<div class="vsl-topbar"><div>{trail}<h1 class="vsl-title">{escape(title)}</h1>{sub}</div>{chip}</div>'


def topbar(*args: Any, **kw: Any) -> None:
    st.markdown(topbar_html(*args, **kw), unsafe_allow_html=True)


def hero_html(title: str, subtitle: str, facts: Sequence[tuple[str, bool]]) -> str:
    """The gradient banner. Each fact is (text, true) and is shown with a tick, or (text, false) with a cross: the panel
    reports what governance actually reports, so it can never claim a control is active when it is not."""
    tick, cross = "✓", "✕"
    rows = "".join(
        f'<div class="vsl-hero-fact"><span class="vsl-hero-tick" aria-hidden="true">{tick if ok else cross}</span>'
        f"{escape(text)}</div>" for text, ok in facts)
    return (f'<section class="vsl-hero"><div><h2>{escape(title)}</h2><p>{escape(subtitle)}</p></div>'
            f'<div class="vsl-hero-facts">{rows}</div></section>')


def hero(*args: Any, **kw: Any) -> None:
    st.markdown(hero_html(*args, **kw), unsafe_allow_html=True)


def card_open(title: str = "", note: str = "", *, extra_class: str = "") -> None:
    head = f"<h3>{escape(title)}</h3>" if title else ""
    sub = f'<p class="vsl-card-note">{escape(note)}</p>' if note else ""
    st.markdown(f'<div class="vsl-card {extra_class}">{head}{sub}', unsafe_allow_html=True)


def card_close() -> None:
    st.markdown("</div>", unsafe_allow_html=True)


def kpi_html(label: str, value: object, *, icon: str = "▣", tone: str = "primary", foot: str = "",
             delta: str | None = None) -> str:
    """One KPI tile. ``value`` of ``None`` renders an em dash, so an unknown metric never reads as zero."""
    shown = number(value) if not isinstance(value, str) else value
    tail = f'<div class="vsl-kpi-foot">{escape(foot)}</div>' if foot else ""
    change = f'<div class="vsl-kpi-foot">{escape(delta)}</div>' if delta else ""
    return (f'<div class="vsl-card vsl-kpi" style="{tone_vars(tone)}">'
            f'<div class="vsl-kpi-icon" aria-hidden="true">{escape(icon)}</div>'
            f'<div><div class="vsl-kpi-label">{escape(label)}</div>'
            f'<div class="vsl-kpi-value">{escape(shown)}</div>{tail}{change}</div></div>')


def kpi(label: str, value: object, **kw: Any) -> None:
    st.markdown(kpi_html(label, value, **kw), unsafe_allow_html=True)


def lifecycle_html(stages: Sequence[tuple[str, str, object, str]]) -> str:
    """The operation lifecycle strip: (name, glyph, count, tone) in state order, with arrows between the stages."""
    cells = []
    for index, (name, glyph, count, tone) in enumerate(stages):
        if index:
            cells.append('<div class="vsl-flow-arrow" aria-hidden="true">→</div>')
        cells.append(f'<div class="vsl-stage" style="{tone_vars(tone)}">'
                     f'<div class="vsl-stage-icon" aria-hidden="true">{escape(glyph)}</div>'
                     f'<div class="vsl-stage-value">{escape(number(count))}</div>'
                     f'<div class="vsl-stage-name">{escape(name)}</div></div>')
    return f'<div class="vsl-flow">{"".join(cells)}</div>'


def lifecycle(stages: Sequence[tuple[str, str, object, str]]) -> None:
    st.markdown(lifecycle_html(stages), unsafe_allow_html=True)


# ---------------------------------------------------------------------------------------------- table
Renderer = Callable[[Any, Mapping[str, Any]], str]


def table_html(columns: Sequence[tuple[str, str]], rows: Iterable[Mapping[str, Any]], *,
               renderers: Mapping[str, Renderer] | None = None, caption: str = "") -> str:
    """A semantic table. ``columns`` is (key, heading); ``renderers`` may return HTML for one column.

    Everything not produced by a renderer is escaped, so backend text can never inject markup.
    """
    renderers = dict(renderers or {})
    head = "".join(f"<th scope=\"col\">{escape(title)}</th>" for _, title in columns)
    body = []
    for row in rows:
        cells = []
        for key, _ in columns:
            value = row.get(key)
            if key in renderers:
                cells.append(f"<td>{renderers[key](value, row)}</td>")
            else:
                css = " class=\"vsl-num\"" if isinstance(value, (int, float)) and not isinstance(value, bool) else ""
                text = number(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else (
                    escape(str(value)) if value not in (None, "") else DASH)
                cells.append(f"<td{css}>{text}</td>")
        body.append(f"<tr>{''.join(cells)}</tr>")
    cap = f"<caption class=\"vsl-card-note\">{escape(caption)}</caption>" if caption else ""
    return (f'<div class="vsl-table-wrap"><table class="vsl-table">{cap}<thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body) or "<tr><td>" + DASH + "</td></tr>"}</tbody></table></div>')


def table(columns: Sequence[tuple[str, str]], rows: Sequence[Mapping[str, Any]], *, empty: str = "Nothing to show yet.",
          **kw: Any) -> None:
    if not rows:
        empty_state(empty)
        return
    st.markdown(table_html(columns, rows, **kw), unsafe_allow_html=True)


def mono_cell(value: Any, _row: Mapping[str, Any]) -> str:
    return f'<span class="vsl-mono">{escape(str(value)) if value not in (None, "") else DASH}</span>'


def badge_cell(value: Any, _row: Mapping[str, Any]) -> str:
    return badge_html(value) if value not in (None, "") else DASH


def time_cell(value: Any, _row: Mapping[str, Any]) -> str:
    return escape(when(value))


def id_cell(value: Any, _row: Mapping[str, Any]) -> str:
    return f'<span class="vsl-mono" title="{escape(str(value or ""))}">{escape(short(value, 18))}</span>'


# ---------------------------------------------------------------------------------------------- timeline
def timeline_html(items: Sequence[tuple[str, str, object]], *, now: datetime | None = None) -> str:
    """(title, tone_value, timestamp) newest first. Times are relative, with the absolute time in the tooltip."""
    rows = []
    for title, tone_value, stamp in items:
        tone = tone_for(tone_value)
        rows.append(f'<li><span class="vsl-dot" style="{tone_vars(tone)}" aria-hidden="true">{escape(glyph_for(tone_value))}</span>'
                    f'<span><span class="vsl-tl-title">{escape(title)}</span><br>'
                    f'<span class="vsl-tl-time" title="{escape(when(stamp))}">{escape(when(stamp, relative=True, now=now))}</span>'
                    f"</span></li>")
    return f'<ul class="vsl-timeline">{"".join(rows)}</ul>'


def timeline(items: Sequence[tuple[str, str, object]], *, empty: str = "No recorded activity yet.", **kw: Any) -> None:
    if not items:
        empty_state(empty)
        return
    st.markdown(timeline_html(items, **kw), unsafe_allow_html=True)


def health_rows(items: Sequence[tuple[str, object, str]]) -> None:
    """(component, state value, detail). The state drives both the glyph and the colour."""
    rows = [{"component": name, "state": state, "detail": detail} for name, state, detail in items]
    table([("component", "Component"), ("state", "State"), ("detail", "Detail")], rows,
          renderers={"state": badge_cell}, empty="No health information was returned.")


def sidebar_footer() -> None:
    words = " · ".join(BRAND.footer_words)
    st.sidebar.markdown(f'<div class="vsl-sidebar-foot"><strong>{escape(BRAND.footer_title)}</strong>'
                        f"<span>{escape(words)}</span></div>", unsafe_allow_html=True)
