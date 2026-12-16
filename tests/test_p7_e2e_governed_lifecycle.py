"""Milestones 7.4 to 7.7 end to end, and the security boundaries that hold them together.

Part A: the PRODUCTION wiring (real container) fails closed: no approved write target, writer and verifier not ready, the
propose permission held by no role, no HTTP route that starts execution, no test double reachable.
Part B: the complete governed lifecycle through the API with TEST DOUBLES (simulated target, writer and verifier):
proposal -> classification -> environment -> policy -> compiled VSL gates -> REQUIRE_APPROVAL -> human approval (existing
v2 decision route) -> Gateway worker -> revalidation -> claim -> intent -> consume -> grant -> write -> independent
verification -> VerbaLedger evidence, with every identifier carried from stage to stage.
Part C: bypass attempts and static guarantees.
"""

import ast
import asyncio
import json
from pathlib import Path

import pytest

from app.api.v1 import permissions as perm_module
from app.gateway.execution import GovernedExecutionRunner, GovernedExecutionService, GrantSigner
from app.gateway.gateway import Requester
from app.gateway.policy_set import BLOCK
from app.recovery.auth import token_digest
from tests.api_support import API_TOKENS, api, auth  # noqa: F401 - the api fixture
from tests.gateway_support import attach_gateway, make_gateway_env, params, proposal, report

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
KEY_A, KEY_B = "propose-0123456789abcdef", "decide-0123456789abcdef"


# ============================================================================================ A: production wiring
def _production_services(tmp_path, **extra):
    from app.services.container import build_services
    creds = json.dumps([{"subject": "admin.user", "token_sha256": token_digest(API_TOKENS["admin"]), "roles": ["recovery_admin"]},
                        {"subject": "viewer.user", "token_sha256": token_digest(API_TOKENS["viewer"]), "roles": ["viewer"]},
                        {"subject": "operator.user", "token_sha256": token_digest(API_TOKENS["operator"]), "roles": ["operator"]}])
    env = {"DATABASE_URL": f"sqlite:///{(tmp_path / 'o.sqlite3').as_posix()}", "APP_ENV": "development",
           "APPROVAL_AUTH_MODE": "dev_static", "APPROVAL_DEV_CREDENTIALS": creds, "APPROVAL_SIGNING_KEY": "s" * 40,
           "GOVERNANCE_LEDGER_PATH": str(tmp_path / "ledger.jsonl"), "APPROVAL_STORE_PATH": str(tmp_path / "approvals.sqlite3"),
           **extra}
    return build_services(env)


def test_the_production_gateway_is_wired_with_fail_closed_adapters(tmp_path):
    s = _production_services(tmp_path)
    gw = s.gateway
    assert gw is not None and gw.registry.write_targets == ()
    assert {"writer_identity_not_approved", "writer_sql_grants_not_approved", "write_target_not_approved",
            "real_writer_not_implemented"} <= set(gw.writer_readiness)
    assert "verifier_identity_not_approved" in gw.verifier_readiness
    assert type(gw.execution.writer).__name__ == "DisabledWriteAdapter"
    assert type(gw.execution.verification.verifier).__name__ == "UnavailableVerifier"


def test_in_production_every_database_update_is_blocked_and_nothing_is_approvable(tmp_path):
    s = _production_services(tmp_path, WRITER_IDENTITY="dq_reader")
    decision = asyncio.run(s.gateway.gateway.propose(
        proposal(params(environment_id="demo-test", database="dataops_demo_test")), report=report(_Clock()),
        requester=Requester.from_subject("agent:dataops")))
    assert decision.outcome == BLOCK and "target_not_approved" in decision.reasons
    assert s.approvals.store.list() == []
    assert "writer_identity_forbidden" in s.gateway.writer_readiness
    assert asyncio.run(s.gateway.execution.run_approved()) == []


class _Clock:
    def __init__(self):
        from datetime import datetime, timezone
        self.now = datetime.now(timezone.utc)


def test_no_role_holds_the_propose_permission_and_no_http_route_starts_execution(tmp_path):
    from fastapi.testclient import TestClient
    from app.api.v1 import create_api_app
    s = _production_services(tmp_path)
    assert {r for r, p in perm_module.API_PERMISSIONS.items() if "operation:propose" in p} == set()
    with TestClient(create_api_app(lambda: s)) as client:
        body = proposal().model_dump()
        for role in ("admin", "viewer", "operator"):
            r = client.post("/operations", json=body, headers={**auth(role), "Idempotency-Key": KEY_A})
            assert r.status_code == 403, role
        status = client.get("/ledger/governance-status", headers=auth("viewer"))
        assert status.status_code == 200
        body = status.json()
        assert body["mode"] == "normal" and not body["writer_ready"] and body["write_targets_approved"] == 0
        assert not body["verifier_ready"] and body["policy_set_version"] == "PSET-000001"
    paths = {(m, r.path) for r in create_api_app(lambda: s).routes if hasattr(r, "methods") and r.methods for m in r.methods}
    assert not any(p.endswith(("/run", "/execute")) for _, p in paths)


# ============================================================================================ B: lifecycle through the API
@pytest.fixture
def lifecycle(api, monkeypatch):
    # TEST-ONLY: simulate the owner granting operation:propose to the operator role (OD6-03/OD6-04 not yet decided).
    monkeypatch.setitem(perm_module.API_PERMISSIONS, "operator", perm_module.API_PERMISSIONS["operator"] | {"operation:propose"})
    e = api(scenario=None)
    _, target = attach_gateway(e.services, e.ops_path)   # operations, idempotency and the Gateway, with test doubles
    incident, _ = e.store.create_incident(title="Customers stuck on hold", description="Several customers remain on hold.",
                                       incident_type="data_quality", severity="high", created_by="operator.user",
                                       external_ref=None, idempotency_key=None)
    inv = e.store.create_investigation(incident_id=incident["incident_id"], mode="offline", requested_by="operator.user")
    rep = report(e.env.clock, investigation=inv["investigation_id"])
    e.store.complete_investigation(inv["investigation_id"], report=rep.model_dump(), report_status=rep.status, summary="s",
                                   evidence_refs=["E1", "E2"])
    return e, incident, inv, target


def _body(incident, inv, **over):
    return {**proposal(incident_id=incident["incident_id"], investigation_id=inv["investigation_id"]).model_dump(), **over}


def test_the_complete_governed_lifecycle_through_the_api(lifecycle):
    e, incident, inv, target = lifecycle
    c = e.client
    # proposal -> Gateway decision
    r = c.post("/api/v1/operations", json=_body(incident, inv), headers={**auth("operator"), "Idempotency-Key": KEY_A})
    assert r.status_code == 201, r.text
    d = r.json()
    assert (d["outcome"], d["state"], d["risk_class"], d["environment_class"]) == \
        ("REQUIRE_APPROVAL", "PENDING_APPROVAL", "MODERATE", "non_production_approved")
    op_id, rid = d["operation_id"], d["approval_request_id"]
    replay = c.post("/api/v1/operations", json=_body(incident, inv), headers={**auth("operator"), "Idempotency-Key": KEY_A})
    assert replay.headers.get("Idempotent-Replay") == "true" and replay.json() == d
    # the operator cannot approve; recovery_admin approves through the existing v2 decision route, which never executes
    assert c.post(f"/api/v1/approvals/{rid}/decision", json={"decision": "approve", "reason": "ok"},
                  headers={**auth("operator"), "Idempotency-Key": KEY_B}).status_code == 403
    decided = c.post(f"/api/v1/approvals/{rid}/decision", json={"decision": "approve", "reason": "checked"},
                     headers={**auth("admin"), "Idempotency-Key": KEY_B})
    assert decided.status_code == 200 and decided.json()["executed"] is False
    assert decided.json()["operation"]["state"] == "APPROVED" and target.commits == 0
    # the Gateway worker runs it: revalidation, gates, claim, intent, consume, grant, write, verification, evidence
    outcomes = asyncio.run(e.services.gateway.execution.run_approved())
    assert [(o.operation_id, o.state, o.audit_status) for o in outcomes] == [(op_id, "SUCCEEDED", "complete")]
    assert target.snapshot()["1"][0]["status"] == "active"
    # retrieval: the stored state and the correlated evidence
    assert c.get(f"/api/v1/operations/{op_id}", headers=auth("viewer")).json()["state"] == "SUCCEEDED"
    ev = c.get(f"/api/v1/operations/{op_id}/evidence", headers=auth("viewer")).json()
    assert ev["audit_status"] == "complete" and ev["chain_verified"] and ev["grant"]["state"] == "redeemed"
    assert [x["event"] for x in ev["ledger_entries"] if x["event"]] == \
        ["EV-01", "EV-03", "EV-04", "EV-05", "EV-08", "EV-14", "EV-15", "EV-16", "EV-17", "EV-18", "EV-19"]
    assert [t["to"] for t in ev["transitions"]] == ["PROPOSED", "VALIDATING", "PENDING_APPROVAL", "APPROVED", "EXECUTING",
                                                    "VERIFYING", "SUCCEEDED"]
    # identifiers carried from stage to stage
    assert ev["authorisation_decision_id"] == d["decision_id"] and ev["approval_request_id"] == rid
    assert d["decision_id"] in ev["decision_ids"] and len(ev["decision_ids"]) == 2
    bound = e.services.approvals.store.get_binding_v2(rid)
    assert bound.operation_id == op_id and e.services.gateway.execution.grants.for_operation(op_id)["approval_request_id"] == rid
    assert e.services.recorder.enforcement(outcomes[0].decision_id) == "BEFORE_ACTION"
    # the operation links to the incident and investigation it came from
    op = e.services.operations.get(op_id)
    assert op["incident_id"] == incident["incident_id"] and op["investigation_id"] == inv["investigation_id"]


def test_a_rejected_operation_never_runs(lifecycle):
    e, incident, inv, target = lifecycle
    d = e.client.post("/api/v1/operations", json=_body(incident, inv), headers={**auth("operator"), "Idempotency-Key": KEY_A}).json()
    r = e.client.post(f"/api/v1/approvals/{d['approval_request_id']}/decision", json={"decision": "reject", "reason": "no"},
                      headers={**auth("admin"), "Idempotency-Key": KEY_B})
    assert r.json()["operation"]["state"] == "REJECTED"
    assert asyncio.run(e.services.gateway.execution.run_approved()) == [] and target.commits == 0


@pytest.mark.parametrize("extra", [{"risk_class": "LOW"}, {"approval_request_id": "apr-x"}, {"environment_class": "x"},
                                   {"sql": "UPDATE x"}, {"requested_by": "admin.user"}])
def test_trusted_fields_in_an_api_proposal_are_refused(lifecycle, extra):
    e, incident, inv, _ = lifecycle
    r = e.client.post("/api/v1/operations", json=_body(incident, inv, **extra), headers={**auth("operator"), "Idempotency-Key": KEY_A})
    assert r.status_code == 422 and e.services.operations.count() == 0


def test_an_api_proposal_must_cite_an_investigation_of_its_incident(lifecycle):
    e, incident, inv, _ = lifecycle
    other, _ = e.store.create_incident(title="Other", description="Another incident entirely.", incident_type="data_quality",
                                    severity="low", created_by="operator.user", external_ref=None,
                                    idempotency_key=None)
    r = e.client.post("/api/v1/operations", json=_body(other, inv), headers={**auth("operator"), "Idempotency-Key": KEY_A})
    assert r.status_code == 404 and r.json()["error"]["code"] == "investigation_not_found"


def test_an_unknown_action_through_the_api_is_422_invalid_proposal(lifecycle):
    e, incident, inv, _ = lifecycle
    r = e.client.post("/api/v1/operations", json=_body(incident, inv, action_type="drop_table"),
                      headers={**auth("operator"), "Idempotency-Key": KEY_A})
    assert r.status_code == 422 and r.json()["error"]["details"]["reason"] == "unknown_action"


# ============================================================================================ C: bypass attempts and statics
@pytest.mark.parametrize("stage", ["resolve", "classify", "decide", "commit", "create_request_v2"])
def test_an_error_at_any_gateway_stage_is_a_block_never_an_approval(tmp_path, monkeypatch, stage):
    env = make_gateway_env(tmp_path)
    target = {"resolve": env.gateway.registry, "classify": None, "decide": None, "commit": env.ledger.port,
              "create_request_v2": env.base.approvals}[stage]

    def boom(*a, **k):
        raise RuntimeError("injected")

    if stage == "classify":
        monkeypatch.setattr("app.gateway.gateway.classify_database_update", boom)
    elif stage == "decide":
        monkeypatch.setattr(type(env.policy), "decide", boom)
    elif stage == "resolve":
        monkeypatch.setattr(type(target), "resolve", boom)
    else:
        monkeypatch.setattr(target, stage, boom)
    try:
        d = env.propose()
        assert d.outcome == BLOCK and d.approval_request_id is None
    except RuntimeError:
        pass  # an error before any operation exists is a refusal too: nothing was created
    assert env.base.approvals.store.list() == []
    assert all(op["state"] in ("BLOCKED",) for op in env.operations.list(limit=10))


def test_an_error_during_execution_checks_is_a_refusal_and_spends_nothing(tmp_path, monkeypatch):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    monkeypatch.setattr(env.base.approvals, "check", lambda rid: (_ for _ in ()).throw(RuntimeError("store down")))
    out = env.run(d.operation_id)
    assert out.outcome == "refused" and out.reasons[0].startswith("governance_error")
    assert env.op(d.operation_id)["state"] == "APPROVED" and env.target.commits == 0


def test_the_runner_cannot_be_driven_without_the_gate_authorisation():
    from app.governance.actions import UnauthorisedExecution
    runner = GovernedExecutionRunner()
    with pytest.raises(UnauthorisedExecution):
        runner.execute("apply_database_update", "", context=None)
    with pytest.raises(UnauthorisedExecution):
        runner.execute("apply_database_update", "entry-1", context=None)


def test_the_execution_service_refuses_a_governed_service_with_another_runner(tmp_path):
    from app.gateway.execution import GatewayConfigError
    env = make_gateway_env(tmp_path)
    with pytest.raises(GatewayConfigError):
        GovernedExecutionService(gateway=env.gateway, governed=env.governed, runner=GovernedExecutionRunner(),
                                 approvals=env.base.approvals, operations=env.operations, grants=env.grants,
                                 ledger=env.ledger, signer=GrantSigner(b"k" * 32), writer=env.writer,
                                 verification=env.execution.verification)


def _parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


def _imports(tree: ast.AST) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
    return out


def test_the_test_doubles_are_never_imported_by_application_code():
    offenders = [p.relative_to(ROOT).as_posix() for p in APP.rglob("*.py")
                 if "app.gateway.doubles" in _imports(_parse(p)) and p.name != "doubles.py"]
    assert offenders == []


def test_only_the_wiring_module_chooses_the_production_adapters():
    importers = sorted(p.relative_to(APP).as_posix() for p in APP.rglob("*.py") if "app.gateway.real" in _imports(_parse(p)))
    # wiring.py selects the adapters; writer/sqlserver.py, writer/executor.py and writer/executor_client.py are the real adapter modules and reuse real.py's prerequisite gate and forbidden-identity list.
    assert importers == ["gateway/wiring.py", "writer/executor.py", "writer/executor_client.py", "writer/sqlserver.py"]


def test_only_the_governed_path_calls_a_write_adapter():
    calls = []
    for path in APP.rglob("*.py"):
        for node in ast.walk(_parse(path)):
            if isinstance(node, ast.Attribute) and node.attr == "apply" and "writer" in ast.unparse(node.value):
                calls.append((path.relative_to(APP).as_posix(), ast.unparse(node)))
    assert calls == [("gateway/execution.py", "self.writer.apply")]
    src = (APP / "gateway" / "execution.py").read_text(encoding="utf-8")
    deliver = src[src.index("def _deliver"):src.index("# ------", src.index("def _deliver"))]
    assert "self.writer.apply" in deliver  # submitted only inside delivery, after claim, intent, consumption and grant


def test_no_gateway_handler_can_swallow_a_vsl_denial():
    offenders = []
    for path in (APP / "gateway").glob("*.py"):
        for node in ast.walk(_parse(path)):
            if not isinstance(node, ast.Try):
                continue
            seen = False
            for h in node.handlers:
                names = set() if h.type is None else {e.id if isinstance(e, ast.Name) else getattr(e, "attr", "?")
                                                      for e in (h.type.elts if isinstance(h.type, ast.Tuple) else [h.type])}
                if h.type is None:
                    names = {"<bare>"}
                if names & {"AutomationDeniedException", "InvariantViolation"}:
                    seen = True
                if names & {"<bare>", "Exception", "BaseException"} and not seen:
                    offenders.append(f"{path.name}:{h.lineno}")
    assert offenders == []


def test_the_gateway_has_no_dynamic_execution_shell_or_sql_text():
    banned_builtins, banned_methods = {"eval", "exec", "compile", "__import__"}, {"system", "popen"}
    for path in (APP / "gateway").glob("*.py"):
        tree = _parse(path)
        assert not ({"subprocess", "os", "pyodbc", "sqlalchemy"} & {m.split(".")[0] for m in _imports(tree)}), path.name
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    assert node.func.id not in banned_builtins, (path.name, node.func.id)
                else:
                    assert getattr(node.func, "attr", "") not in banned_methods, (path.name, ast.unparse(node.func))
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not node.value.lstrip().upper().startswith(("UPDATE ", "DELETE ", "INSERT ", "SELECT ", "DROP ")), path.name


def test_agent_mcp_and_diagnostics_code_cannot_reach_the_gateway():
    for pkg in ("agent", "mcp_server", "diagnostics"):
        for path in (APP / pkg).rglob("*.py"):
            assert not any(m.startswith("app.gateway") for m in _imports(_parse(path))), path


def test_the_gateway_reuses_the_existing_vsl_service_and_never_imports_gate_internals():
    for path in (APP / "gateway").glob("*.py"):
        assert "app.governance.gates" not in _imports(_parse(path)), path.name
    assert "GovernedActionService" in (APP / "gateway" / "execution.py").read_text(encoding="utf-8")
