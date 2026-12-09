"""Design tokens for the VSL Governed DataOps Platform (Phase 7.8). The single source of colour, type and spacing.

The visual identity is **Electric Cobalt, bold, light and dark**, exactly as approved:

* primary ``#315CFF`` · secondary/cyan ``#00C2FF`` · AI/VSL accent violet ``#925CFF``
* light background ``#F5F7FF`` · dark background ``#090F20``
* Inter for text, JetBrains Mono for code, SQL and identifiers

Nothing else in the UI may hard-code a colour: components read these tokens, and ``dashboard.theme`` turns them into CSS
custom properties and a Plotly template. A test asserts that no other dashboard module contains a hex colour.

Status colours (success, warning, danger, info) are **not** part of the approved list; they are chosen here to sit with
the palette and to meet WCAG 2.2 AA contrast on their own surfaces, which ``tests/test_p7_8_frontend.py`` measures.

Two deliberate deviations from the approved list, both to reach AA, both measured by that test:

* light secondary text is ``#5F6E85`` rather than ``#64748B``; the approved value measures 4.45:1 on the ``#F5F7FF``
  page background, just under the 4.5:1 AA threshold for body text, and ``#5F6E85`` measures 4.84:1;
* the hero gradient is a slightly deeper cobalt-to-violet sweep than ``#315CFF -> #925CFF`` so that white hero text
  stays above 4.5:1 across the whole sweep (the approved violet end gives 4.04:1).

The approved accents themselves (``#315CFF``, ``#00C2FF``, ``#925CFF`` and the dark variants) are unchanged, and are what
the interface actually shows for fills, borders, icon tiles and charts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Mapping

LIGHT, DARK = "light", "dark"
THEMES = (LIGHT, DARK)

# Type and metrics are shared by both themes.
FONT_SANS = ('Inter, "Segoe UI Variable Text", "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif')
FONT_MONO = ('"JetBrains Mono", "Cascadia Mono", Consolas, "SF Mono", "Liberation Mono", monospace')
FONT_URL = ("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&"
            "family=JetBrains+Mono:wght@400;500;600&display=swap")

SPACE = {"xs": "0.25rem", "sm": "0.5rem", "md": "0.85rem", "lg": "1.25rem", "xl": "1.9rem"}
RADIUS = {"sm": "8px", "md": "12px", "lg": "16px", "pill": "999px"}
# Restrained motion only; every transition is disabled under prefers-reduced-motion (see dashboard.theme).
MOTION = {"fast": "120ms cubic-bezier(.4,0,.2,1)", "base": "200ms cubic-bezier(.4,0,.2,1)"}


@dataclass(frozen=True)
class Palette:
    """One theme's colours. Every field is a CSS colour; names become ``--vsl-<name>`` custom properties."""

    # surfaces
    bg: str
    sidebar: str
    card: str
    elevated: str
    # text
    text: str
    text_muted: str
    text_inverse: str
    # lines and accents
    border: str
    border_strong: str
    link: str                  # text links: a tint that meets AA as TEXT on card and page backgrounds
    primary: str
    primary_hover: str
    primary_soft: str          # tinted background for icon tiles and the active navigation item
    primary_on_soft: str       # text/icon colour that meets AA on primary_soft
    cyan: str
    cyan_soft: str
    cyan_on_soft: str
    violet: str
    violet_soft: str
    violet_on_soft: str
    # status
    success: str
    success_soft: str
    success_on_soft: str
    warning: str
    warning_soft: str
    warning_on_soft: str
    danger: str
    danger_soft: str
    danger_on_soft: str
    info: str
    info_soft: str
    info_on_soft: str
    neutral_soft: str
    neutral_on_soft: str
    # effects
    shadow: str
    shadow_lg: str
    hero_from: str
    hero_via: str
    hero_to: str
    hero_text: str             # always white: the hero is a saturated gradient in both themes
    focus: str
    grid: str                  # chart grid lines

    def css_vars(self) -> str:
        return "".join(f"--vsl-{name.replace('_', '-')}:{value};" for name, value in asdict(self).items())


LIGHT_PALETTE = Palette(
    bg="#F5F7FF", sidebar="#FFFFFF", card="#FFFFFF", elevated="#EEF2FF",
    text="#172554", text_muted="#5F6E85", text_inverse="#FFFFFF",
    border="#E2E8F0", border_strong="#CBD5E1", link="#315CFF",
    primary="#315CFF", primary_hover="#2347D6", primary_soft="#E7EDFF", primary_on_soft="#1E3FBF",
    cyan="#00C2FF", cyan_soft="#DFF6FF", cyan_on_soft="#0A6A8A",
    violet="#925CFF", violet_soft="#F0E9FF", violet_on_soft="#5B21B6",
    success="#0E9F6E", success_soft="#DEF7EC", success_on_soft="#03543F",
    warning="#D97706", warning_soft="#FEF3C7", warning_on_soft="#92400E",
    danger="#DC2626", danger_soft="#FEE2E2", danger_on_soft="#991B1B",
    info="#0284C7", info_soft="#E0F2FE", info_on_soft="#075985",
    neutral_soft="#EEF2F7", neutral_on_soft="#475569",
    shadow="0 1px 2px rgba(23,37,84,.06), 0 1px 3px rgba(23,37,84,.05)",
    shadow_lg="0 8px 24px rgba(23,37,84,.10)",
    hero_from="#2A4FE0", hero_via="#4553E8", hero_to="#7B3FE4", hero_text="#FFFFFF",
    focus="#00C2FF", grid="#E8EDF8",
)

DARK_PALETTE = Palette(
    bg="#090F20", sidebar="#101A32", card="#151F38", elevated="#1D2A49",
    text="#F8FAFC", text_muted="#A5B4CF", text_inverse="#0B1222",
    border="#2B3B5C", border_strong="#3A4D73", link="#93B0FF",
    primary="#5278FF", primary_hover="#7190FF", primary_soft="#1B2B55", primary_on_soft="#A9BEFF",
    cyan="#24CFFF", cyan_soft="#0E3245", cyan_on_soft="#7FE2FF",
    violet="#A78BFA", violet_soft="#2A2350", violet_on_soft="#CDB8FF",
    success="#34D399", success_soft="#0D3B2E", success_on_soft="#6EE7B7",
    warning="#FBBF24", warning_soft="#3F2D0B", warning_on_soft="#FCD34D",
    danger="#F87171", danger_soft="#45191C", danger_on_soft="#FCA5A5",
    info="#38BDF8", info_soft="#0C3148", info_on_soft="#7DD3FC",
    neutral_soft="#1E2A45", neutral_on_soft="#C3CFE3",
    shadow="0 1px 2px rgba(0,0,0,.4)",
    shadow_lg="0 10px 30px rgba(0,0,0,.45)",
    hero_from="#2447D6", hero_via="#3E4FE0", hero_to="#6D3FD6", hero_text="#FFFFFF",
    focus="#24CFFF", grid="#24324F",
)

PALETTES: Mapping[str, Palette] = {LIGHT: LIGHT_PALETTE, DARK: DARK_PALETTE}


def palette(theme: str) -> Palette:
    """The palette for ``theme``; anything unrecognised falls back to light rather than failing."""
    return PALETTES.get(theme, LIGHT_PALETTE)


# ---------------------------------------------------------------------------------------------- semantic mapping
# Backend vocabulary -> (token name, glyph). Colour is never the only signal: every badge carries its glyph and text.
# Unknown values fall back to a neutral badge, so a new backend state is shown plainly rather than mislabelled.
TONE_BY_VALUE: Mapping[str, str] = {
    # operation states (app/operations/states.py)
    "PROPOSED": "info", "VALIDATING": "info", "AUTHORISED": "primary", "PENDING_APPROVAL": "warning",
    "APPROVED": "primary", "REJECTED": "neutral", "BLOCKED": "danger", "EXECUTING": "cyan", "VERIFYING": "violet",
    "SUCCEEDED": "success", "FAILED": "danger", "UNCERTAIN": "warning", "EXPIRED": "neutral", "CANCELLED": "neutral",
    # gateway outcomes
    "ALLOW_AUTONOMOUS": "success", "REQUIRE_APPROVAL": "warning", "BLOCK": "danger",
    # risk classes
    "LOW": "success", "MODERATE": "warning", "HIGH": "danger", "CRITICAL": "danger", "UNKNOWN": "neutral",
    # execution / verification status
    "not_run": "neutral", "granted": "info", "started": "cyan", "committed": "success", "rolled_back": "danger",
    "passed": "success", "failed": "danger", "inconclusive": "warning", "unavailable": "warning",
    # approvals
    "pending": "warning", "approved": "success", "rejected": "neutral", "cancelled": "neutral",
    "consumed": "primary", "expired": "neutral",
    # ledger / audit
    "complete": "success", "incomplete_pending_outbox": "warning", "unverifiable": "danger", "no_evidence": "neutral",
    "normal": "success", "degraded": "danger", "healthy": "success",
    # environment classes
    "non_production_approved": "success", "non_production_unapproved": "warning", "production": "danger",
    # capability probe and read-only registry answers (dashboard/platform_ledger.py)
    "allowed": "success", "not permitted": "danger", "token rejected": "danger", "not configured": "warning",
    "blocked by design": "info", "yes": "success", "no": "neutral",
    # generic
    "true": "success", "false": "danger", "ok": "success", "warning": "warning", "error": "danger",
}

GLYPH_BY_TONE: Mapping[str, str] = {
    "success": "✓", "warning": "▲", "danger": "✕", "info": "◌", "primary": "●", "cyan": "▶", "violet": "◆",
    "neutral": "·",
}


def tone_for(value: object) -> str:
    """The token name for a backend value. Unrecognised values are ``neutral`` and are never guessed into a status."""
    if value is None or value == "":
        return "neutral"
    text = str(value)
    return TONE_BY_VALUE.get(text) or TONE_BY_VALUE.get(text.lower()) or TONE_BY_VALUE.get(text.upper()) or "neutral"


def glyph_for(value: object) -> str:
    return GLYPH_BY_TONE.get(tone_for(value), "·")


# Lifecycle stages shown on the Overview, in the order of the real state model.
LIFECYCLE_STAGES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("Proposed", "description", ("PROPOSED",), "info"),
    ("Evaluating", "settings", ("VALIDATING",), "violet"),
    ("Approval", "person", ("PENDING_APPROVAL",), "warning"),
    ("Executing", "play_arrow", ("APPROVED", "AUTHORISED", "EXECUTING"), "cyan"),
    ("Verifying", "search", ("VERIFYING",), "violet"),
    ("Verified", "check_circle", ("SUCCEEDED",), "success"),
)


@dataclass(frozen=True)
class Brand:
    name: str = "VSL Governed DataOps"
    short: str = "VSL"
    tagline: str = "Enterprise DataOps · AI Agent Governance · Verifiable Execution"
    footer_title: str = "AI-Governed Data Operations"
    footer_words: tuple[str, ...] = field(default_factory=lambda: ("Trusted", "Compliant", "Verifiable"))


BRAND = Brand()
