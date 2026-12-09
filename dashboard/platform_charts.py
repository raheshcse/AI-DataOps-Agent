"""Charts for the platform UI (Phase 7.8). Three shapes only, all driven by the design tokens through
:func:`dashboard.theme.plotly_layout`, so a theme change restyles every chart without touching a call site.

Each function returns ``None`` when there is nothing real to draw; the caller then shows an empty or unavailable panel
instead of an axis with no data, which would read as "zero" rather than "not known".
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import plotly.graph_objects as go

from dashboard.platform_data import Series
from dashboard.theme import chart_colours, plotly_layout
from dashboard.tokens import palette


def _figure(theme: str, **layout: Any) -> go.Figure:
    figure = go.Figure()
    figure.update_layout(**{**plotly_layout(theme), **layout})
    return figure


def trend_chart(series: Series, theme: str, *, height: int = 240) -> go.Figure | None:
    """A line per series over shared labels (the governance decision trend)."""
    if series.empty:
        return None
    colours = {"Approved": palette(theme).primary, "Denied": palette(theme).danger,
               "Uncertain": palette(theme).violet}
    figure = _figure(theme, height=height)
    for index, (name, values) in enumerate(series.values.items()):
        colour = colours.get(name, chart_colours(theme)[index % 7])
        figure.add_trace(go.Scatter(
            x=list(series.labels), y=list(values), name=name, mode="lines+markers",
            line={"color": colour, "width": 2.5, "shape": "spline", "smoothing": 0.6},
            marker={"size": 6, "color": colour},
            fill="tozeroy" if name == "Approved" else None,
            fillcolor=_fade(colour) if name == "Approved" else None,
            hovertemplate="%{x}<br>" + name + ": %{y}<extra></extra>"))
    figure.update_layout(yaxis={**plotly_layout(theme)["yaxis"], "rangemode": "tozero"})
    return figure


def donut_chart(slices: Sequence[tuple[str, int, str]], theme: str, *, centre_label: str = "", height: int = 240) -> go.Figure | None:
    """A ring with the total in the middle (execution outcomes). ``slices`` is (label, value, token name)."""
    usable = [(label, value, tone) for label, value, tone in slices if value]
    if not usable:
        return None
    p = palette(theme)
    figure = _figure(theme, height=height, legend=False, margin=(0, 0, 6, 0))
    total = sum(value for _, value, _ in usable)
    figure.add_trace(go.Pie(
        labels=[label for label, _, _ in usable], values=[value for _, value, _ in usable], hole=0.68, sort=False,
        marker={"colors": [getattr(p, tone, p.primary) for _, _, tone in usable],
                "line": {"color": p.card, "width": 2}},
        textinfo="none", hovertemplate="%{label}: %{value} (%{percent})<extra></extra>"))
    figure.update_layout(annotations=[
        {"text": f"<b>{total:,}</b><br><span style='font-size:11px'>{centre_label}</span>", "showarrow": False,
         "font": {"size": 20, "color": p.text}, "x": 0.5, "y": 0.5}])
    return figure


def bars_chart(series: Series, theme: str, *, height: int = 240, stacked: bool = False) -> go.Figure | None:
    """Grouped (or stacked) bars over shared labels (agent activity per hour)."""
    if series.empty:
        return None
    figure = _figure(theme, height=height)
    colours = chart_colours(theme)
    for index, (name, values) in enumerate(series.values.items()):
        figure.add_trace(go.Bar(x=list(series.labels), y=list(values), name=name,
                                marker={"color": colours[index % len(colours)], "line": {"width": 0}},
                                hovertemplate="%{x}<br>" + name + ": %{y}<extra></extra>"))
    figure.update_layout(barmode="stack" if stacked else "group", bargap=0.35, bargroupgap=0.08)
    return figure


def states_bar(counts: Mapping[str, int], theme: str, *, height: int = 240) -> go.Figure | None:
    """A horizontal bar per operation state, for the Execution Monitor."""
    usable = [(state, value) for state, value in counts.items() if value]
    if not usable:
        return None
    usable.sort(key=lambda pair: pair[1])
    p = palette(theme)
    figure = _figure(theme, height=height, legend=False, margin=(8, 8, 8, 8))
    figure.add_trace(go.Bar(y=[s for s, _ in usable], x=[v for _, v in usable], orientation="h",
                            marker={"color": p.primary, "line": {"width": 0}}, text=[v for _, v in usable],
                            textposition="outside", cliponaxis=False,
                            hovertemplate="%{y}: %{x}<extra></extra>"))
    figure.update_layout(xaxis={**plotly_layout(theme)["xaxis"], "visible": False})
    return figure


def _fade(colour: str, alpha: float = 0.14) -> str:
    """A translucent version of a hex colour for an area fill."""
    text = colour.lstrip("#")
    if len(text) != 6:
        return colour
    r, g, b = (int(text[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"
