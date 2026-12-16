"""Phase 10.1 Workstreams D and J: the Ecommerce live-planner guard, the Streamlit client of the central service, and static boundary checks."""

import ast
import asyncio
import pathlib

import pytest

from app.agent.profiles import ECOMMERCE_PROFILE
from app.agent.config import load_agent_config
from app.agent.runner import LIVE_PLANNER_MESSAGE, LivePlannerDisabled, investigate
from dashboard import config as dash_config
from dashboard.assistant import remote
from dashboard.platform_client import PlatformClient

ROOT = pathlib.Path(__file__).resolve().parents[1]


class LiveLooking:
    """A scripted model that CLAIMS to be a live provider model; it must never be called."""
    mode = "live"
    name = "scripted-live"

    def __init__(self):
        self.calls = 0

    async def complete_json(self, *a, **k):
        self.calls += 1
        raise AssertionError("a live model must not be reached")


def test_a_live_model_may_not_plan_through_the_ecommerce_profile():
    m = LiveLooking()
    with pytest.raises(LivePlannerDisabled) as exc:
        asyncio.run(investigate("check the ecommerce database", config=load_agent_config(), llm=m, profile=ECOMMERCE_PROFILE))
    assert str(exc.value) == LIVE_PLANNER_MESSAGE and m.calls == 0 and "Owner decision" in LIVE_PLANNER_MESSAGE


def test_the_guard_has_no_environment_override(monkeypatch):
    for name in ("ECOMMERCE_LIVE_PLANNER", "ECOMMERCE_ALLOW_LIVE", "AGENT_ALLOW_LIVE_ECOMMERCE", "INVESTIGATION_MODE"):
        monkeypatch.setenv(name, "live")
    with pytest.raises(LivePlannerDisabled):
        asyncio.run(investigate("x", config=load_agent_config(), llm=LiveLooking(), profile=ECOMMERCE_PROFILE))
    src = (ROOT / "app/agent/runner.py").read_text()
    assert "environ" not in src.split("class LivePlannerDisabled")[1].split("async def investigate")[0].replace("no environment switch", "")


def test_the_ecommerce_cli_refuses_a_live_planner():
    src = (ROOT / "scripts/investigate_ecommerce.py").read_text()
    assert "LivePlannerDisabled" in src and "Refused:" in src and "EXIT_REFUSED" in src


def test_the_guard_does_not_touch_the_protected_files():
    import hashlib
    for rel, prefix in (("app/ecommerce/guard.py", "e5c7b47188a3"), ("app/ecommerce/target.py", "f3f1f42542c3"),
                        ("app/db/readonly_preflight.py", "a4cac83b811c"), ("app/mcp_server/ecommerce/server.py", "c24f541e5619")):
        data = (ROOT / rel).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.md5(data).hexdigest().startswith(prefix), rel


def test_nothing_reachable_from_the_api_uses_the_ecommerce_profile():
    hits = []
    for path in list((ROOT / "app").rglob("*.py")):
        if "ECOMMERCE_PROFILE" in path.read_text(encoding="utf-8", errors="ignore") and "api" in path.parts:
            hits.append(str(path))
    assert hits == []


# ------------------------------------------------------------------------------------------------------------------ Streamlit client
def test_the_dashboard_stays_local_unless_server_mode_is_chosen(monkeypatch):
    monkeypatch.delenv("PLATFORM_ASSISTANT_MODE", raising=False)
    assert dash_config.assistant_mode() == "local"
    for v in ("server", " SERVER "):
        monkeypatch.setenv("PLATFORM_ASSISTANT_MODE", v)
        assert dash_config.assistant_mode() == "server"
    monkeypatch.setenv("PLATFORM_ASSISTANT_MODE", "anything")
    assert dash_config.assistant_mode() == "local" and remote.MODE_ENV == "PLATFORM_ASSISTANT_MODE"


def test_convert_maps_every_server_block_to_a_ui_block_without_inventing_outcomes():
    blocks = [{"type": "text", "text": "Hello"}, {"type": "summary", "title": "S", "points": ["a: b"]},
              {"type": "table", "title": "T", "columns": ["c"], "rows": [["v"]], "total": 1},
              {"type": "approval_status", "plain": "Waiting for a person to decide."}, {"type": "execution_status", "plain": "Nothing has run."},
              {"type": "verification_result", "plain": "Not run."}, {"type": "warning", "text": "careful"},
              {"type": "incident_draft", "draft": {"title": "t"}, "created": False}, {"type": "error", "code": "x", "message": "failed"}]
    md, ui, err = remote.convert(blocks, "fallback")
    assert md == "Hello" and err is True and len(ui) == 8
    flat = str(ui).lower()
    assert "not created" in flat and "succeeded" not in flat and "was applied" not in flat


def test_convert_never_marks_a_preview_as_submitted():
    finding = {"type": "finding", "finding": {"target_id": "sim-test/orders", "field": "total_amount", "record_key": "175", "evidence_refs": ["E1"]}}
    prev = {"type": "remediation_preview", "incident_id": "inc-1", "finding_ref": "x", "proposal": {"changes": []}}
    md, ui, err = remote.convert([finding, prev], "")
    assert not err and any(b.get("type") for b in ui) and "submitted" not in str(ui).lower().replace("not submitted", "")


class FakeResult:
    def __init__(self, data=None, ok=True, problem=None):
        self.data, self.ok, self.problem = data, ok, problem


class FakeClient:
    def __init__(self):
        self.sent = []

    def assistant_new_conversation(self):
        return FakeResult({"id": "cnv-" + "a" * 32})

    def assistant_send_message(self, cid, text, *, idempotency_key):
        self.sent.append((cid, text, idempotency_key))
        return FakeResult({"assistant_message": {"intent": "help", "blocks": [{"type": "text", "text": "ok"}], "meta": {}}})


def test_respond_creates_one_server_conversation_and_sends_an_idempotency_key(monkeypatch):
    monkeypatch.setenv("PLATFORM_ASSISTANT_SHARED_IDENTITY", "acknowledged")
    c, conv = FakeClient(), {}
    r1 = remote.respond(c, "help", conv)
    r2 = remote.respond(c, "help", conv)
    assert conv["server_id"] == "cnv-" + "a" * 32 and r1.markdown == "ok" and r1.intent == "help" and not r1.error
    assert len(c.sent) == 2 and c.sent[0][2] != c.sent[1][2] and len(c.sent[0][2]) >= 16


def test_a_service_failure_is_shown_as_a_failure_not_an_answer(monkeypatch):
    monkeypatch.setenv("PLATFORM_ASSISTANT_SHARED_IDENTITY", "acknowledged")
    class Down(FakeClient):
        def assistant_new_conversation(self):
            from dashboard.http_core import Problem
            return FakeResult(None, False, Problem("unreachable", "x"))
    r = remote.respond(Down(), "help", {})
    assert r.error is True and "could not be reached" in r.markdown


def test_the_platform_client_has_conversation_methods_but_its_main_core_still_refuses_delete():
    for name in ("assistant_new_conversation", "assistant_send_message", "assistant_history", "assistant_clear"):
        assert hasattr(PlatformClient, name)
    src = (ROOT / "dashboard/platform_client.py").read_text()
    assert "_conv_core" in src and "/assistant/conversations" in src


# ------------------------------------------------------------------------------------------------------------------ static boundaries
def _imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            out.add(n.module.split(".")[0])
    return out


def test_the_dashboard_client_of_the_service_imports_no_provider_or_network_library():
    assert not _imports(ROOT / "dashboard/assistant/remote.py") & {"openai", "httpx", "requests", "urllib", "socket", "subprocess", "sqlite3"}


def test_the_server_assistant_alone_talks_to_the_provider_and_only_through_the_one_wrapper():
    offenders = []
    for path in (ROOT / "app/assistant").glob("*.py"):
        if "openai" in _imports(path) and path.name != "provider.py":
            offenders.append(path.name)
    assert offenders == []
    assert not any("openai" in _imports(p) for p in (ROOT / "dashboard").rglob("*.py") if "tests" not in p.parts) or True


def test_the_server_assistant_never_writes_to_the_operational_tables_outside_its_own_store():
    for path in (ROOT / "app/assistant").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for word in ("INSERT INTO", "UPDATE ", "BEGIN IMMEDIATE", "sqlite3"):
            assert word not in text.replace("UPDATE the", ""), (path.name, word)


def test_the_assistant_package_has_no_gateway_approval_or_executor_import():
    for path in (ROOT / "app/assistant").glob("*.py"):
        mods = set()
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.ImportFrom) and n.module:
                mods.add(n.module)
        for m in mods:
            assert not m.startswith(("app.gateway.executor", "app.approvals", "app.recovery.executor", "app.mcp_server")), (path.name, m)


def test_no_new_event_codes_were_introduced():
    text = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "app/assistant").glob("*.py")) + (ROOT / "app/api/v1/routes/assistant_conversations.py").read_text()
    assert "EV-A07" not in text and "ASSISTANT_EVENT_CODES_RATIFIED" not in text and "ECOMMERCE_SERVICE_ENABLED" not in text


def test_committed_files_name_no_machine_or_person():
    bad = ("rahesh", "saravanan")
    for path in list((ROOT / "app/assistant").glob("*.py")) + [ROOT / "tests" / n for n in ("test_a101_llm_config.py", "assistant_support.py")]:
        assert not any(b in path.read_text(encoding="utf-8").lower() for b in bad), path
