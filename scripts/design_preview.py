r"""Write a standalone preview of the platform's design system (Phase 7.8).

    python -m scripts.design_preview [output.html]      (default: docs/implementation/phase-7/design-system-preview.html)

The page is generated from the real :mod:`dashboard.tokens`, :mod:`dashboard.theme` and :mod:`dashboard.components`, so
it cannot drift from what the application renders: the same stylesheet and the same component HTML. It needs no server,
no backend and no token, and every figure in it is obviously illustrative - it is a style guide, not an operational view.

Open it in a browser to check the Electric Cobalt identity in both themes, the component set, and the measured contrast
ratios. A toggle switches light and dark exactly as the application does, by swapping the ``:root`` variable block.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard import components as c  # noqa: E402
from dashboard import theme, tokens  # noqa: E402

DEFAULT_OUTPUT = ROOT / "docs" / "implementation" / "phase-7" / "design-system-preview.html"


def _contrast(foreground: str, background: str) -> float:
    def luminance(colour: str) -> float:
        text = colour.lstrip("#")
        channels = [int(text[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    a, b = luminance(foreground), luminance(background)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _swatches(name: str) -> str:
    palette = tokens.palette(name)
    cells = []
    for field in ("primary", "cyan", "violet", "success", "warning", "danger", "info", "bg", "sidebar", "card",
                  "elevated", "border", "text", "text_muted"):
        value = getattr(palette, field)
        cells.append(f'<figure class="sw"><span style="background:{value}"></span>'
                     f'<figcaption>{field}<br><code>{value}</code></figcaption></figure>')
    return f'<div class="sw-grid">{"".join(cells)}</div>'


def _contrast_table() -> str:
    pairs = (("text", "bg"), ("text", "card"), ("text_muted", "bg"), ("text_muted", "card"), ("link", "card"),
             ("primary_on_soft", "primary_soft"), ("success_on_soft", "success_soft"),
             ("warning_on_soft", "warning_soft"), ("danger_on_soft", "danger_soft"), ("hero_text", "hero_to"))
    rows = []
    for foreground, background in pairs:
        light = _contrast(getattr(tokens.palette(tokens.LIGHT), foreground), getattr(tokens.palette(tokens.LIGHT), background))
        dark = _contrast(getattr(tokens.palette(tokens.DARK), foreground), getattr(tokens.palette(tokens.DARK), background))
        rows.append({"pair": f"{foreground} on {background}", "light": f"{light:.2f}:1", "dark": f"{dark:.2f}:1",
                     "aa": "pass" if min(light, dark) >= 4.5 else "FAIL"})
    return c.table_html((("pair", "Text on background"), ("light", "Light"), ("dark", "Dark"), ("aa", "WCAG AA")), rows,
                        renderers={"aa": c.badge_cell})


def build() -> str:
    stages = [("Proposed", "▤", 12, "info"), ("Evaluating", "⚙", 3, "violet"),
              ("Approval", "◔", 2, "warning"), ("Executing", "▶", 1, "cyan"),
              ("Verifying", "◎", 1, "violet"), ("Verified", "✓", 9, "success")]
    operations = [{"operation_id": "op-" + "a" * 32, "state": "SUCCEEDED", "risk_class": "MODERATE",
                   "execution_status": "committed", "verification_status": "passed", "created_at": "2026-12-07T03:00:00Z"},
                  {"operation_id": "op-" + "b" * 32, "state": "UNCERTAIN", "risk_class": "HIGH",
                   "execution_status": "unknown", "verification_status": "unavailable", "created_at": "2026-12-07T02:00:00Z"},
                  {"operation_id": "op-" + "c" * 32, "state": "BLOCKED", "risk_class": "CRITICAL",
                   "execution_status": "not_run", "verification_status": "not_run", "created_at": "2026-12-07T01:00:00Z"}]
    columns = (("operation_id", "Operation"), ("risk_class", "Risk"), ("state", "State"),
               ("execution_status", "Execution"), ("verification_status", "Verification"), ("created_at", "Created"))
    renderers = {"operation_id": c.id_cell, "state": c.badge_cell, "risk_class": c.badge_cell,
                 "execution_status": c.badge_cell, "verification_status": c.badge_cell, "created_at": c.time_cell}
    badges = " ".join(c.badge_html(v) for v in ("SUCCEEDED", "PENDING_APPROVAL", "UNCERTAIN", "BLOCKED", "CRITICAL",
                                                "degraded", "blocked by design", "SOME_NEW_STATE"))
    kpis = "".join(c.kpi_html(label, value, icon=icon, tone=tone, foot=foot) for label, value, icon, tone, foot in (
        ("Data quality", "98.7%", "▣", "cyan", "Illustrative only - the app reads this from the API."),
        ("Governance decisions", 4392, "◆", "violet", "Illustrative only."),
        ("Executions", 4337, "▶", "primary", "Illustrative only."),
        ("Verified operations", 4321, "✓", "success", "Illustrative only."),
        ("Pending approvals", None, "◔", "warning", "A value with no source renders as an em dash.")))
    timeline = c.timeline_html([("operation_final · gwd-7f2a", "SUCCEEDED", "2026-12-07T02:58:00Z"),
                                ("verification_result · gwd-7f2a", "passed", "2026-12-07T02:57:00Z"),
                                ("execution_intent · gwd-7f2a", "EXECUTING", "2026-12-07T02:56:00Z")])

    head = c.topbar_html("Design system preview",
                         "Electric Cobalt - the tokens, components and contrast of the Phase 7.8 interface",
                         crumbs=("VSL Governed DataOps", "Design", "Preview"),
                         user={"initials": "VSL", "name": "Style guide", "role": "No backend"})
    banner = c.hero_html("VSL Governed DataOps", tokens.BRAND.tagline,
                         [("VSL governance active \u00b7 PSET-000001", True),
                          ("Execution boundary enforced \u00b7 real writes disabled", True),
                          ("Independent verification blocked pending an approved verifier identity", False)])
    body = f"""
<header class="vsl-card" style="margin-bottom:1rem">
  {head}
  <p class="vsl-card-note">Generated from <code>dashboard/tokens.py</code>, <code>dashboard/theme.py</code> and
  <code>dashboard/components.py</code> by <code>python -m scripts.design_preview</code>. Every number on this page is
  illustrative; the application itself never shows a figure it did not read from the API.</p>
  <button id="toggle" class="pv-btn">Switch to dark</button>
</header>

{banner}

<section><h2>KPI tiles</h2><div class="pv-row">{kpis}</div></section>
<section><h2>Operation lifecycle</h2><div class="vsl-card">{c.lifecycle_html(stages)}</div></section>
<section><h2>Status badges</h2><div class="vsl-card"><p class="vsl-card-note">Glyph plus text, never colour alone. An
unknown value stays neutral and keeps its own words.</p>{badges}</div></section>
<section><h2>Table</h2><div class="vsl-card">{c.table_html(columns, operations, renderers=renderers)}</div></section>
<section><h2>Activity timeline</h2><div class="vsl-card">{timeline}</div></section>
<section><h2>States</h2>
  <div class="vsl-state vsl-state-empty"><strong>Nothing to show yet.</strong></div>
  <div class="vsl-state vsl-state-unavailable"><strong>Real database writes are disabled</strong>
    <p>The backend reports the execution boundary as closed: writer_identity_not_approved.</p></div>
  <div class="vsl-state vsl-state-error"><strong>Could not load the operation list</strong>
    <p>The API could not be reached. HTTP 0</p></div>
</section>
<section><h2>Palette - light</h2>{_swatches(tokens.LIGHT)}</section>
<section><h2>Palette - dark</h2>{_swatches(tokens.DARK)}</section>
<section><h2>Measured contrast</h2><div class="vsl-card">{_contrast_table()}</div></section>
"""
    extra = """
body {margin:0; padding:1.5rem clamp(1rem,4vw,3rem); background:var(--vsl-bg); color:var(--vsl-text);
  font-family:var(--vsl-font-sans);}
section {margin:1.6rem 0;}
h2 {font-size:1.05rem; text-transform:uppercase; letter-spacing:.08em; color:var(--vsl-text-muted); margin:0 0 .6rem;}
.pv-row {display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:.7rem;}
.pv-btn {margin-top:.6rem; background:var(--vsl-primary); color:var(--vsl-text-inverse); border:0;
  border-radius:var(--vsl-radius-sm); padding:.5rem .9rem; font-weight:600; cursor:pointer; font-family:inherit;}
.pv-btn:focus-visible {outline:3px solid var(--vsl-focus); outline-offset:2px;}
.sw-grid {display:grid; grid-template-columns:repeat(auto-fit,minmax(120px,1fr)); gap:.6rem;}
.sw {margin:0; background:var(--vsl-card); border:1px solid var(--vsl-border); border-radius:var(--vsl-radius-md);
  overflow:hidden;}
.sw span {display:block; height:48px;}
.sw figcaption {padding:.4rem .5rem; font-size:.74rem; color:var(--vsl-text-muted);}
.vsl-card + .vsl-card {margin-top:.6rem;}
"""
    return f"""<!DOCTYPE html>
<html lang="en" data-theme="light"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VSL Governed DataOps - design system preview</title>
<style id="vsl-light">{theme.stylesheet(tokens.LIGHT)}{extra}</style>
<style id="vsl-dark" media="not all">{theme.stylesheet(tokens.DARK)}{extra}</style>
</head><body>{body}
<script>
const light = document.getElementById('vsl-light'), dark = document.getElementById('vsl-dark');
const button = document.getElementById('toggle');
button.addEventListener('click', () => {{
  const toDark = light.media !== 'not all';
  light.media = toDark ? 'not all' : 'all';
  dark.media = toDark ? 'all' : 'not all';
  document.documentElement.dataset.theme = toDark ? 'dark' : 'light';
  button.textContent = toDark ? 'Switch to light' : 'Switch to dark';
}});
</script></body></html>
"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    target = Path(args[0]) if args else DEFAULT_OUTPUT
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(build(), encoding="utf-8")
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
