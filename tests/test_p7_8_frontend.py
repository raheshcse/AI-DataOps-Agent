"""Phase 7.8: the VSL Governed DataOps Platform interface.

Four kinds of test, in this order:

1. **Design system** - the Electric Cobalt tokens, every text/background pair measured against WCAG 2.2 AA, and the rule
   that no other dashboard module contains a hard-coded colour.
2. **Pure units** - components and the data layer, with no Streamlit and no network.
3. **The real application**, driven with Streamlit's ``AppTest`` against the REAL FastAPI backend (real stores, the real
   Phase 7.1-7.7 workflow, test doubles only behind the write and verify interfaces): navigation, theme, every section,
   search, paging and the governed approval flow end to end.
4. **Security** - that the interface cannot bypass governance, start an execution, invent data or leak a secret.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from dashboard import components as comp
from dashboard import platform_data as pdata
from dashboard import runtime, theme, tokens
from dashboard.http_core import Problem, Result
from dashboard.platform_client import PlatformClient
from tests.api_support import API_TOKENS, api  # noqa: F401  (api is a fixture)
from tests.gateway_support import attach_gateway, params, proposal, report

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboard"
APP = str(DASHBOARD / "platform_app.py")
PLATFORM_MODULES = ("tokens.py", "theme.py", "components.py", "platform_app.py", "platform_charts.py",
                    "platform_client.py", "platform_data.py", "platform_governance.py", "platform_ledger.py",
                    "platform_sections.py", "platform_ui.py", "platform_workspaces.py", "chat_router.py",
                    "chat_engine.py", "chat_view.py")
# Phase 8 corrections: the assistant package is held to the same static policy as the platform modules (paths are resolved from this
# file, never from the working directory). Its names are relative to DASHBOARD, e.g. "assistant/provider.py".
ASSISTANT_MODULES = tuple(sorted(f"assistant/{p.name}" for p in (DASHBOARD / "assistant").glob("*.py")))
GUARDED_MODULES = PLATFORM_MODULES + ASSISTANT_MODULES
# Extra bans that only make sense for the assistant: it reaches the network through app.agent.llm alone, never directly.
ASSISTANT_EXTRA_FORBIDDEN_IMPORTS = ("openai", "httpx", "requests", "urllib", "socket", "subprocess", "aiohttp", "http.client",
                                     "os.system", "shutil", "pathlib", "tempfile", "pickle", "shelve", "ctypes")
BANNED_CALLS = {"write_text", "write_bytes", "unlink", "system", "Popen", "run", "check_output", "eval", "exec", "open"}
# The single, narrow exception: the provider boundary runs its coroutine in a worker thread with asyncio.run.
ALLOWED_CALLS = {("assistant/provider.py", "asyncio.run")}


def imported_names(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
    return found


def banned_imports(tree: ast.AST, forbidden: tuple[str, ...]) -> list[str]:
    return [i for i in imported_names(tree) if any(i == f or i.startswith(f + ".") for f in forbidden)]


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return f"{dotted(node.value)}.{node.attr}" if dotted(node.value) else node.attr
    return node.id if isinstance(node, ast.Name) else ""


def banned_calls(tree: ast.AST, name: str = "") -> list[str]:
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            full = dotted(node.func)
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if called in BANNED_CALLS and (name, full) not in ALLOWED_CALLS:
                bad.append(full or called)
    return bad


SECTION_KEYS = ("overview", "assistant", "operations", "approvals", "audit", "environments", "settings")
LEGACY_KEYS = ("dataops", "verba", "governance", "execution", "verification", "ledger")


# ============================================================================================== 1. design system
def luminance(colour: str) -> float:
    text = colour.lstrip("#")
    channels = [int(text[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(foreground: str, background: str) -> float:
    a, b = luminance(foreground), luminance(background)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


AA_PAIRS = (("text", "bg"), ("text", "card"), ("text", "sidebar"), ("text", "elevated"),
            ("text_muted", "bg"), ("text_muted", "card"), ("text_muted", "sidebar"), ("text_muted", "elevated"),
            ("link", "card"), ("link", "bg"), ("link", "sidebar"),
            ("primary_on_soft", "primary_soft"), ("cyan_on_soft", "cyan_soft"), ("violet_on_soft", "violet_soft"),
            ("success_on_soft", "success_soft"), ("warning_on_soft", "warning_soft"), ("danger_on_soft", "danger_soft"),
            ("info_on_soft", "info_soft"), ("neutral_on_soft", "neutral_soft"), ("text_inverse", "primary"),
            ("hero_text", "hero_from"), ("hero_text", "hero_via"), ("hero_text", "hero_to"))


@pytest.mark.parametrize("name", tokens.THEMES)
@pytest.mark.parametrize("foreground,background", AA_PAIRS)
def test_every_text_pair_meets_wcag_aa(name, foreground, background):
    palette = tokens.palette(name)
    ratio = contrast(getattr(palette, foreground), getattr(palette, background))
    assert ratio >= 4.5, f"{name}: {foreground} on {background} is {ratio:.2f}:1"


def test_the_approved_accents_are_exactly_what_was_specified():
    light, dark = tokens.palette(tokens.LIGHT), tokens.palette(tokens.DARK)
    assert (light.primary, light.cyan, light.violet, light.bg, light.sidebar, light.card) == \
        ("#315CFF", "#00C2FF", "#925CFF", "#F5F7FF", "#FFFFFF", "#FFFFFF")
    assert (light.text, light.border) == ("#172554", "#E2E8F0")
    assert (dark.primary, dark.cyan, dark.violet, dark.bg, dark.sidebar, dark.card, dark.elevated) == \
        ("#5278FF", "#24CFFF", "#A78BFA", "#090F20", "#101A32", "#151F38", "#1D2A49")
    assert (dark.text, dark.text_muted, dark.border) == ("#F8FAFC", "#A5B4CF", "#2B3B5C")
    assert "Inter" in tokens.FONT_SANS and "JetBrains Mono" in tokens.FONT_MONO


@pytest.mark.parametrize("name", PLATFORM_MODULES)
def test_only_the_token_module_contains_a_colour(name):
    """Every other module styles itself through CSS custom properties, so one palette change restyles the platform."""
    text = (DASHBOARD / name).read_text(encoding="utf-8")
    hexes = re.findall(r"#[0-9A-Fa-f]{6}\b", text)
    assert hexes == [] or name == "tokens.py", (name, hexes)


@pytest.mark.parametrize("name", tokens.THEMES)
def test_the_stylesheet_is_a_pure_function_of_the_tokens(name):
    css = theme.stylesheet(name)
    assert theme.stylesheet(name) == css                       # deterministic
    assert f"--vsl-primary:{tokens.palette(name).primary}" in css
    assert "prefers-reduced-motion" in css and "focus-visible" in css
    assert "@media (max-width: 760px)" in css and "@media (max-width: 1100px)" in css


def test_light_and_dark_differ_only_in_their_variables():
    light, dark = theme.stylesheet(tokens.LIGHT), theme.stylesheet(tokens.DARK)
    assert light != dark
    strip = lambda css: css[css.index("/* ---------- Streamlit chrome"):]  # noqa: E731
    assert strip(light) == strip(dark)


# ============================================================================================== 2. pure units
def test_status_is_never_colour_alone():
    for value in ("SUCCEEDED", "UNCERTAIN", "BLOCKED", "pending", "degraded"):
        html = comp.badge_html(value)
        assert tokens.glyph_for(value) in html and comp.human(value) in html


def test_an_unknown_backend_value_is_neutral_and_keeps_its_own_text():
    html = comp.badge_html("SOME_NEW_STATE")
    assert "neutral" in html and "Some new state" in html


def test_a_missing_number_is_an_em_dash_never_zero():
    assert comp.number(None) == comp.DASH and comp.number(0) == "0"
    assert comp.percent(1, 0) == comp.DASH and comp.percent(None, 10) == comp.DASH
    assert comp.DASH in comp.kpi_html("Pending", None)
    assert ">0<" not in comp.kpi_html("Pending", None)


def test_backend_text_cannot_inject_markup():
    rows = [{"a": "<script>alert(1)</script>", "b": "ok"}]
    html = comp.table_html((("a", "A"), ("b", "B")), rows)
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_timestamps_are_formatted_consistently_and_bad_input_is_not_invented():
    assert comp.when("2026-12-07T03:04:05Z") == "2026-12-07 03:04:05 UTC"
    assert comp.when("not a time") == "not a time"
    assert comp.when(None) == comp.DASH


def _ops(*states, **extra):
    items = [{"operation_id": f"op-{i:032x}", "state": s, "created_at": "2026-12-07T03:00:00Z",
              "requested_by": extra.get("who", "agent:dataops")} for i, s in enumerate(states)]
    return pdata.Operations(tuple(items), len(items), None, extra.get("truncated", False))


def test_counts_say_what_they_cover():
    exact = _ops("SUCCEEDED", "FAILED")
    assert exact.coverage == "all 2" and exact.count(("SUCCEEDED",)) == 1
    partial = pdata.Operations(tuple(exact.items), 500, None, True)
    assert "most recent 2 of 500" == partial.coverage


def test_a_failed_read_gives_none_not_zero():
    broken = pdata.Operations((), None, Problem("unreachable", "down"))
    assert broken.count(("SUCCEEDED",)) is None and broken.coverage == "not available"
    assert pdata.pending_approvals(Result(problem=Problem("forbidden", "no"))) is None
    assert pdata.run_quality(Result(problem=Problem("timeout", "slow")))[0] is None


def test_run_quality_reports_what_it_measured():
    runs = Result(data={"items": [{"status": "success"}, {"status": "success"}, {"status": "failed"}]})
    share, counted, explanation = pdata.run_quality(runs)
    assert round(share, 3) == 0.667 and counted == 3 and "succeeded" in explanation


def test_the_decision_trend_is_derived_from_states_the_backend_recorded():
    series = pdata.decision_trend(_ops("SUCCEEDED", "BLOCKED", "UNCERTAIN"), days=1,
                                  now=pdata.parse_time("2026-12-07T10:00:00Z"))
    assert series.values["Approved"] == (1,) and series.values["Denied"] == (1,) and series.values["Uncertain"] == (1,)


def test_agent_and_human_proposals_are_split_by_the_recorded_requester():
    agent = _ops("PROPOSED", who="agent:dataops")
    human = _ops("PROPOSED", who="ops.user")
    now = pdata.parse_time("2026-12-07T03:30:00Z")
    assert sum(pdata.agent_activity(agent, now=now).values["Agent proposals"]) == 1
    assert sum(pdata.agent_activity(human, now=now).values["Human proposals"]) == 1


def test_a_disabled_control_is_reported_as_blocked_by_design_not_as_a_fault():
    overview = pdata.Overview(
        health=Result(data={"version": "1"}), ready=Result(data={"checks": {"authentication": "dev_static"}}),
        governance=Result(data={"mode": "normal", "chain_verified": True, "writer_ready": False,
                                "writer_reasons": ["writer_identity_not_approved"], "verifier_ready": False,
                                "verifier_reasons": ["verifier_identity_not_approved"], "policy_set_version": "PSET-000001",
                                "outbox": {"pending": 0}}),
        operations=_ops(), approvals=Result(data={"total": 0}), ledger=Result(data={}), runs=Result(data={"items": []}),
        loaded_at="now")
    rows = dict((name, state) for name, state, _ in pdata.platform_health(overview))
    assert rows["Execution boundary"] == "blocked by design" and rows["Verification service"] == "blocked by design"
    assert rows["Governance Gateway"] == "healthy" and rows["VerbaLedger"] == "healthy"


def test_search_sort_and_paging_are_real():
    rows = [{"a": f"row{i}", "n": i} for i in range(25)]
    assert len(pdata.filter_rows(rows, "row1", ("a",))) == 11          # row1, row10..row19
    assert pdata.sort_rows(rows, "n", True)[0]["n"] == 9               # string ordering, stated and stable
    page, pages = pdata.paginate(rows, 3, 10)
    assert pages == 3 and len(page) == 5
    assert pdata.paginate(rows, 99, 10)[0] == page                     # clamped, never empty by accident


# ============================================================================================== 3. the application
@pytest.fixture
def ui(api, monkeypatch):
    """The real app over the real API. Returns a factory: ``ui(role=..., section=...)`` -> AppTest already run.

    Phase 8.6: assistant tool calls are governed. The backend governance service is wired onto the gateway's real ledger/outbox and
    the provisional EV-A codes are ratified FOR THESE TESTS ONLY (the product default is inactive and denies every tool call)."""
    made = []
    monkeypatch.setenv("ASSISTANT_EVENT_CODES_RATIFIED", "1")

    def make(role: str = "viewer", section: str = "overview", *, with_gateway: bool = True, client=None,
             prepare=None, real_adapters: bool = False, investigate_role: str | None = None, **kwargs):
        env = api(**kwargs)
        target = None
        if with_gateway:
            _, target = attach_gateway(env.services, env.ops_path, real_adapters=real_adapters)
            from app.assistant_gov.service import AssistantGovernance, StoreProbe
            env.services.assistant_governance = AssistantGovernance(env.services.gateway.ledger, StoreProbe(env.services.store),
                                                                    recorder=env.services.recorder)
        if prepare is not None:
            prepare(env)                      # create real backend state BEFORE the first render
        # ``role`` is the READ (viewer) token. The investigation-start token is separate and absent unless asked for.
        runtime.set_override("platform", client or PlatformClient(
            "http://testserver/api/v1", API_TOKENS[role], http=env.client,
            investigate_token=API_TOKENS[investigate_role] if investigate_role else None))
        at = AppTest.from_file(APP, default_timeout=60)
        at.query_params["section"] = section
        at.run()
        made.append(at)
        at.env = env           # type: ignore[attr-defined]
        at.target = target     # type: ignore[attr-defined]
        return at

    yield make
    runtime.set_override("platform", None)


ELEMENTS = ("markdown", "caption", "text", "title", "header", "subheader", "button", "selectbox", "multiselect",
            "radio", "text_input", "toggle", "warning", "error", "success", "info", "json", "table", "metric")


def text_of(at) -> str:
    """Everything the app rendered, flattened. Uses AppTest's element collections rather than walking the tree, so
    content inside containers and columns is included."""
    out = []
    for name in ELEMENTS:
        for element in getattr(at, name, []):
            for attribute in ("value", "label", "body", "help", "placeholder", "options", "caption"):
                value = getattr(element, attribute, None)
                if value is not None:
                    out.append(str(value))
    return "\n".join(out)


def refresh(at):
    """Re-run after the backend changed, dropping this interface's per-interaction read cache."""
    for key in [k for k in list(at.session_state) if str(k).startswith("vsl_cache_")] + ["vsl_alerts_value"]:
        if key in at.session_state:
            del at.session_state[key]
    return at.run()


def test_the_application_starts_and_shows_the_shell(ui):
    at = ui()
    assert not at.exception
    body = text_of(at)
    assert "VSL" in body and "Governed DataOps" in body
    assert "Platform health" in body and "Operation lifecycle" in body
    labels = [b.label for b in at.sidebar.button]
    seven = ("Overview", "DataOps Assistant", "Operations Monitor", "Approvals", "Governed Actions & Audit",
             "Environments", "Settings")
    for expected in seven:
        assert expected in labels
    assert [l for l in labels if l in seven] == list(seven)        # exactly the approved seven, in order


@pytest.mark.parametrize("section", SECTION_KEYS)
def test_every_section_renders_against_the_real_backend(ui, section):
    at = ui(section=section)
    assert not at.exception, f"{section}: {at.exception}"
    assert text_of(at).strip()


def test_navigation_moves_between_sections_and_marks_the_active_one(ui):
    at = ui()
    active = [b for b in at.sidebar.button if b.key == "nav_overview"]
    assert active and active[0].proto.type == "primary"
    at.sidebar.button(key="nav_approvals").click().run()
    assert not at.exception
    assert at.session_state["vsl_section"] == "approvals"
    assert at.sidebar.button(key="nav_approvals").proto.type == "primary"
    assert at.sidebar.button(key="nav_overview").proto.type == "secondary"
    assert "Approval" in text_of(at)


def test_the_alert_button_navigates_to_the_approval_queue(ui):
    at = ui()
    at.button(key="vsl_alerts").click().run()
    assert not at.exception and at.session_state["vsl_section"] == "approvals"


def test_the_theme_toggle_switches_and_persists(ui):
    at = ui()
    assert at.session_state[theme.THEME_KEY] == tokens.LIGHT
    at.button(key="vsl_theme_toggle").click().run()
    assert not at.exception
    assert at.session_state[theme.THEME_KEY] == tokens.DARK
    assert at.query_params["theme"] == tokens.DARK            # survives a reload
    at.button(key="vsl_theme_toggle").click().run()
    assert at.session_state[theme.THEME_KEY] == tokens.LIGHT


def test_the_settings_page_changes_the_theme_too(ui):
    at = ui(section="settings")
    at.radio(key="set_theme").set_value(tokens.DARK).run()
    assert not at.exception and at.session_state[theme.THEME_KEY] == tokens.DARK


def test_search_filters_the_section_it_is_shown_on(ui):
    at = ui(section="execution")
    at.text_input(key="vsl_search").set_value("no-such-operation-anywhere").run()
    assert not at.exception
    assert "Nothing matches" in text_of(at)


def test_the_capability_check_reports_what_the_api_really_answered(ui):
    at = ui(role="viewer", section="settings")
    body = text_of(at).lower()
    assert "what this token may do" in body
    assert "allowed" in body and "incident:read" in body


def test_a_role_without_a_permission_is_told_so_rather_than_shown_a_blank(ui):
    at = ui(role="investigator", section="settings")       # investigator has no ledger:read and no approval:list
    assert not at.exception
    body = text_of(at).lower()
    assert "not permitted" in body and "allowed" in body


# ---- the governed approval flow, end to end -----------------------------------------------------------------
def _propose(env):
    """Create a real MODERATE database update through the real Gateway, so the UI has a pending approval to decide.
    Used as the ``prepare`` callback so the backend state exists before the first render."""
    import asyncio

    from app.gateway.gateway import Requester
    incident, _ = env.store.create_incident(title="Customers stuck on hold", description="Several remain on hold.",
                                            incident_type="data_quality", severity="high", created_by="operator.user",
                                            external_ref=None, idempotency_key=None)
    inv = env.store.create_investigation(incident_id=incident["incident_id"], mode="offline", requested_by="operator.user")
    rep = report(env.env.clock, investigation=inv["investigation_id"])
    env.store.complete_investigation(inv["investigation_id"], report=rep.model_dump(), report_status=rep.status,
                                     summary="s", evidence_refs=["E1", "E2"])
    body = proposal(params(), incident_id=incident["incident_id"], investigation_id=inv["investigation_id"])
    decision = asyncio.run(env.services.gateway.gateway.propose(
        body, report=rep, requester=Requester.from_subject("agent:dataops"), link_records=True))
    assert decision.outcome == "REQUIRE_APPROVAL", decision
    env.proposed = decision          # type: ignore[attr-defined]
    return decision


def test_the_queue_shows_a_real_pending_request_and_its_binding(ui):
    at = ui(section="approvals", prepare=_propose)
    decision = at.env.proposed
    assert "Pending" in text_of(at)
    at.selectbox(key="apr_pick").set_value(decision.approval_request_id).run()
    assert not at.exception
    detail = text_of(at)
    assert "apply_database_update" in detail and "PSET-000001" in detail


def test_an_approver_can_approve_through_the_interface_and_the_backend_decides(ui):
    at = ui(role="admin", section="approvals", prepare=_propose)
    decision = at.env.proposed
    at.selectbox(key="apr_pick").set_value(decision.approval_request_id).run()
    at.button(key="apr_start_approve").click().run()
    at.text_input(key="apr_token_approve").set_value(API_TOKENS["admin"]).run()
    at.text_input(key="apr_reason_approve").set_value("checked the binding").run()
    at.button(key="apr_confirm_approve").click().run()
    assert not at.exception
    assert "recorded the request as approved" in text_of(at)
    record = at.env.services.approvals.store.get(decision.approval_request_id)
    assert record.status == "approved" and record.decided_by == "admin.user"
    operation = at.env.services.operations.get(decision.operation_id)
    assert operation["state"] == "APPROVED"                 # approved, and nothing executed
    assert at.target.commits == 0


def test_the_interface_cannot_approve_without_an_authorised_token(ui):
    at = ui(role="admin", section="approvals", prepare=_propose)
    decision = at.env.proposed
    at.selectbox(key="apr_pick").set_value(decision.approval_request_id).run()
    at.button(key="apr_start_approve").click().run()
    at.text_input(key="apr_token_approve").set_value(API_TOKENS["viewer"]).run()   # a viewer may not approve
    at.text_input(key="apr_reason_approve").set_value("trying it on").run()
    at.button(key="apr_confirm_approve").click().run()
    assert not at.exception
    assert "refused" in text_of(at)
    assert at.env.services.approvals.store.get(decision.approval_request_id).status == "pending"


def test_a_decision_needs_both_a_token_and_a_reason(ui):
    at = ui(role="admin", section="approvals", prepare=_propose)
    at.selectbox(key="apr_pick").set_value(at.env.proposed.approval_request_id).run()
    at.button(key="apr_start_approve").click().run()
    assert at.button(key="apr_confirm_approve").disabled
    assert "token and a reason are both required" in text_of(at)


def test_the_confirmation_can_be_abandoned_without_changing_anything(ui):
    at = ui(role="admin", section="approvals", prepare=_propose)
    decision = at.env.proposed
    at.selectbox(key="apr_pick").set_value(decision.approval_request_id).run()
    at.button(key="apr_start_approve").click().run()
    at.button(key="apr_abort_approve").click().run()
    assert not at.exception
    assert at.env.services.approvals.store.get(decision.approval_request_id).status == "pending"


# ---- honest failure handling ---------------------------------------------------------------------------------
class _Dead(httpx.BaseTransport):
    def handle_request(self, request):
        raise httpx.ConnectError("refused")


def test_an_unreachable_api_is_reported_not_drawn_as_zero(ui):
    client = PlatformClient("http://offline.invalid/api/v1", "token", http=httpx.Client(transport=_Dead()))
    at = ui(client=client)
    assert not at.exception
    body = text_of(at)
    assert "could not be reached" in body.lower()
    assert "Could not load" in body


def test_a_missing_token_is_stated_plainly(ui):
    at = ui(client=PlatformClient("http://testserver/api/v1", None, http=httpx.Client(transport=_Dead())))
    assert not at.exception
    assert "Access to the platform service is not set up" in text_of(at)
    assert "PLATFORM_API_TOKEN" not in text_of(at)             # closure: no setting name is shown to users


def test_a_capability_the_backend_turned_off_is_shown_as_unavailable_not_as_an_error(ui):
    at = ui(section="approvals", recovery=False)
    assert not at.exception
    body = text_of(at)
    assert "unavailable" in body.lower()


def test_a_forbidden_read_explains_the_token_rather_than_failing(ui):
    at = ui(role="reader", section="ledger")     # api_reader has ledger:read, investigator does not
    assert not at.exception
    at2 = ui(role="investigator", section="ledger")
    assert not at2.exception
    assert "token" in text_of(at2).lower()


# ============================================================================================== 4. security
def test_the_client_has_no_way_to_propose_or_execute():
    names = {n for n in dir(PlatformClient) if not n.startswith("_")}
    assert not (names & {"propose", "propose_operation", "execute", "execute_operation", "run", "run_operation",
                         "start_execution", "resume"})
    assert not {n for n in names if "propose" in n or "execute" in n}
    source = (DASHBOARD / "platform_client.py").read_text(encoding="utf-8")
    assert '"POST", PROPOSE_PATH' not in source and '"POST", "/operations"' not in source
    for path in ("/operations/run", "/operations/execute", "/recoveries/"):
        assert f'request("POST", f"{path}' not in source
    # Phase 7.8 deliberately adds ONE incident POST: starting the existing read-only investigation agent. Nothing else
    # under /incidents may be posted (no incident creation, no recovery start).
    import re
    assert re.findall(r'request\("POST", f"/incidents/[^"]*"', source) == [
        'request("POST", f"/incidents/{seg(incident_id)}/investigations"']


def test_the_only_state_changing_calls_are_the_four_governed_relays():
    tree = ast.parse((DASHBOARD / "platform_client.py").read_text(encoding="utf-8"))
    posts = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and getattr(node.func, "attr", "") == "request"
             and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "POST"]
    # Phase 8.6 adds exactly two POSTs: the governance admit/complete relays (they record a decision; they execute nothing).
    # Phase 10.1 adds exactly two more: create a conversation, send a message, and confirm/discard an incident draft (an explicit click) at the central assistant service.
    assert len(posts) == 9
    templates = {ast.unparse(node.args[1]) for node in posts}
    assert all("cancel" in t or "decision" in t or t.endswith("/investigations'") or t.endswith('/investigations"')
               or "/assistant/invocations/" in t or "/assistant/conversations" in t for t in templates), templates
    assert sum("investigations" in t for t in templates) == 1
    assert sum("/assistant/invocations/" in t for t in templates) == 2
    assert sum("/assistant/conversations" in t for t in templates) == 3


def test_no_platform_module_imports_the_backend_or_touches_a_store():
    forbidden = ("app.persistence", "app.governance", "app.recovery", "app.services", "app.gateway", "app.db",
                 "app.api", "sqlite3", "sqlalchemy", "pyodbc", "vsl_core")
    assert ASSISTANT_MODULES, "the assistant package was not found: the guard would silently check nothing"
    for name in GUARDED_MODULES:
        tree = ast.parse((DASHBOARD / name).read_text(encoding="utf-8"))
        bad = banned_imports(tree, forbidden)
        assert not bad, (name, bad)


def test_the_assistant_reaches_the_network_only_through_the_provider_boundary():
    for name in ASSISTANT_MODULES:
        tree = ast.parse((DASHBOARD / name).read_text(encoding="utf-8"))
        assert not banned_imports(tree, ASSISTANT_EXTRA_FORBIDDEN_IMPORTS), name


def test_the_interface_never_writes_a_file_or_runs_a_command():
    for name in GUARDED_MODULES:
        tree = ast.parse((DASHBOARD / name).read_text(encoding="utf-8"))
        assert not banned_calls(tree, name), (name, banned_calls(tree, name))


def test_a_token_is_never_rendered_or_logged():
    source = "\n".join((DASHBOARD / name).read_text(encoding="utf-8") for name in GUARDED_MODULES)
    assert "st.write(token" not in source and "print(token" not in source
    client = PlatformClient("http://x/api/v1", "SUPER-SECRET-TOKEN-VALUE")
    assert "SUPER-SECRET-TOKEN-VALUE" not in repr(client)
    assert "SUPER-SECRET-TOKEN-VALUE" not in str(vars(client))


def test_the_approver_token_field_is_a_password_field_and_is_not_kept(ui):
    at = ui(role="admin", section="approvals", prepare=_propose)
    at.selectbox(key="apr_pick").set_value(at.env.proposed.approval_request_id).run()
    at.button(key="apr_start_approve").click().run()
    field = at.text_input(key="apr_token_approve")
    assert field.proto.type == 1                              # TextInput.Type.PASSWORD
    source = (DASHBOARD / "platform_ui.py").read_text(encoding="utf-8")
    assert "session_state[f\"{name}_token" not in source      # the token is read from the widget, never copied into state


def test_uncertain_denied_and_degraded_states_are_never_hidden():
    for value in ("UNCERTAIN", "BLOCKED", "REJECTED", "degraded", "unverifiable", "incomplete_pending_outbox"):
        assert tokens.tone_for(value) in ("warning", "danger", "neutral"), value
    source = "\n".join((DASHBOARD / name).read_text(encoding="utf-8") for name in PLATFORM_MODULES)
    for phrase in ("UNCERTAIN", "uncertain", "degraded", "blocked by design"):
        assert phrase in source


def test_the_interface_states_that_real_writes_are_disabled(ui):
    """With the production adapters (the real deployment state today) the boundary is stated, not hidden."""
    at = ui(section="execution", real_adapters=True)
    body = text_of(at)
    assert "Real database writes are disabled" in body
    assert "writer_identity_not_approved" in body or "real_writer_not_implemented" in body
    verification = ui(section="verification", real_adapters=True)
    assert "Independent verification against a real database is disabled" in text_of(verification)


def test_the_phase_10_apps_are_untouched_by_this_milestone():
    """The Operations Dashboard and the Explorer keep their own client, token and look."""
    ops = (DASHBOARD / "ops_app.py").read_text(encoding="utf-8")
    assert "platform_client" not in ops and "platform_app" not in ops
    explorer = (DASHBOARD / "ledger_app.py").read_text(encoding="utf-8")
    assert "platform_client" not in explorer


def test_the_design_preview_is_generated_from_the_real_design_system(tmp_path):
    """The style guide cannot drift: it is built from the same tokens, stylesheet and components as the application."""
    from scripts.design_preview import build, main

    html = build()
    assert tokens.palette(tokens.LIGHT).primary in html and tokens.palette(tokens.DARK).primary in html
    assert comp.badge_html("UNCERTAIN") in html and "vsl-hero" in html and "vsl-kpi" in html
    assert comp.DASH in html                                   # a value with no source is an em dash in the guide too
    assert "illustrative" in html.lower()                      # it says plainly that its figures are not operational
    target = tmp_path / "preview.html"
    assert main([str(target)]) == 0 and target.read_text(encoding="utf-8") == html
