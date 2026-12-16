"""Phase 8.5: static proof that the dispatcher is the only path to execution and that the assistant stays inside its boundary."""

from __future__ import annotations

import ast
import pathlib
import re

from dashboard.assistant.egress import egress_failures

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSISTANT = sorted((ROOT / "dashboard" / "assistant").glob("*.py"))
BANNED_IN_REGISTRY = ("vsl_core", "vsl_langgraph", "sqlite3", "app.persistence", "app.services", "app.api", "app.db", "app.gateway", "app.governance",
                      "app.recovery", "httpx", "requests", "subprocess", "socket", "os")


def imports(path: pathlib.Path) -> set[str]:
    out: set[str] = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            out.add(n.module)
    return out


def test_the_registry_is_importable_by_the_dashboard_and_imports_nothing_dangerous():
    mods = imports(ROOT / "app" / "assistant_gov" / "registry.py")
    assert not [m for m in mods if m.split(".")[0] in BANNED_IN_REGISTRY or any(m.startswith(b + ".") for b in BANNED_IN_REGISTRY)]


def test_the_dashboard_imports_only_the_registry_from_the_governance_package():
    for p in (ROOT / "dashboard").rglob("*.py"):
        for m in imports(p):
            assert not (m.startswith("app.assistant_gov") and m != "app.assistant_gov.registry" and m != "app.assistant_gov"), (p.name, m)
            assert not m.startswith(("vsl_core", "vsl_langgraph", "langgraph")), (p.name, m)


def test_only_the_dispatcher_module_touches_the_platform_client():
    for p in ASSISTANT:
        text = p.read_text(encoding="utf-8")
        if p.name in ("dispatcher.py",):
            continue
        assert "PlatformClient" not in text and "from_environment" not in text and "governance_admit" not in text, p.name


def test_dispatch_goes_through_one_method_and_the_registry_object():
    src = (ROOT / "dashboard" / "platform_client.py").read_text(encoding="utf-8")
    assert src.count("def invoke(") == 1
    body = src[src.index("def invoke("):]
    assert "_registry.get(capability.id) is capability" in body and "CLASS_B_ENABLED" in body or "enabled" in body
    # no capability-specific request is built from model-controlled text: request construction goes through the registry only
    assert "build_request" in body


def test_the_engine_and_service_never_call_the_raw_client():
    for name in ("chat_engine.py",):
        text = (ROOT / "dashboard" / name).read_text(encoding="utf-8")
        assert "PlatformClient(" not in text
    svc = (ROOT / "dashboard" / "assistant" / "service.py").read_text(encoding="utf-8")
    assert "IS_PLATFORM_CLIENT" in svc and "governed dispatcher" in svc


def test_the_governed_facade_covers_the_methods_the_engine_calls():
    from dashboard.assistant import dispatcher
    facade = {n for n in dir(dispatcher.GovernedClient) if not n.startswith("_")}
    used = set()
    for n in ast.walk(ast.parse((ROOT / "dashboard" / "chat_engine.py").read_text(encoding="utf-8"))):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "client":
            used.add(n.attr)
    assert used <= facade, used - facade


def test_no_assistant_module_has_dynamic_execution_or_unrestricted_io():
    for p in ASSISTANT:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                assert n.func.id not in {"eval", "exec", "compile", "__import__", "open"}, (p.name, n.func.id)
        banned = {"subprocess", "socket", "sqlite3", "pickle", "importlib", "httpx", "requests", "os"}
        if p.name == "config.py":                      # reads its own (non-secret) settings from the environment, as before Phase 8.5
            banned -= {"os"}
        assert not (imports(p) & banned), p.name


def test_no_registered_capability_mentions_a_write_or_decision_route():
    from app.assistant_gov import registry
    for c in registry.CAPABILITIES:
        if c.cls is registry.AutonomyClass.A and c.id != "investigation.start":
            assert c.method == "GET", c.id
    posts = [c.id for c in registry.CAPABILITIES if c.cls is registry.AutonomyClass.A and c.method == "POST"]
    assert posts == ["investigation.start"]


def test_the_backend_admit_routes_are_the_only_assistant_surface():
    text = (ROOT / "app" / "api" / "v1" / "routes" / "assistant.py").read_text(encoding="utf-8")
    assert len(re.findall(r"@router\.(get|post|put|patch|delete)", text)) == 2 and "approval" not in text.lower().replace("approvals", "")


def test_the_phase_7_protected_vocabulary_file_still_lists_only_protected_codes():
    from app.governance.ledger_port import EVENT_CODES
    assert not [c for c in EVENT_CODES if c.startswith("EV-A")]


# ------------------------------------------------------------------------------------------------ AGT-PN-07 egress
def test_egress_accepts_normal_bounded_payloads():
    assert not egress_failures({"items": [{"incident_id": "INC-1", "status": "open"}]})


def test_egress_blocks_secrets_oversize_and_secret_keys():
    assert egress_failures({"x": "y" * 30_000})
    assert egress_failures({"api_key": "abc"})
    assert egress_failures({"text": "Authorization: Bearer sk-" + "a" * 40})
    deep: dict = {}
    cur = deep
    for _ in range(40):
        cur["a"] = {}
        cur = cur["a"]
    assert egress_failures(deep)
