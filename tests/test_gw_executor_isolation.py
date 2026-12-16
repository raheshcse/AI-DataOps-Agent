"""Process isolation for the real writer, asymmetric grant signing, and the sim-test total_amount remediation (OFFLINE).

What is real: the Ed25519 signer/verifier, the separate-executor protocol (``app.writer.executor`` run through its real JSON
line protocol), the ExecutorProcessAdapter, the Gateway, VSL gates, approvals, worker, verifier and ledger.
What is a double: the OS process (a thread with pipes stands in for the child) and the database driver (an in-memory fake with
clearly synthetic rows). No SQL Server is contacted and nothing is written anywhere.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import threading
from decimal import Decimal

import pytest

from app.agent.models import EvidenceItem
from app.gateway.environments import EnvironmentRegistry
from app.gateway.execution import (Ed25519GrantSigner, ExecutionBudget, GatewayConfigError, GrantRejected, GrantSigner, GrantVerifier,
                                   GRANT_FIELDS, StatementPlan, WriterUnavailable, build_signer)
from app.gateway.gateway import Requester
from app.gateway.policy_set import BLOCK, REQUIRE_APPROVAL
from app.gateway.real import RealWritePrerequisites
from app.gateway.remediation import PlanRefused, findings_from_report, parse_finding, plan_remediation
from app.writer import executor
from app.writer.executor_client import ExecutorProcessAdapter
from app.writer.sqlserver import SqlServerVerifier
from app.services.approval_api import ApprovalApiService
from tests.executor_support import ThreadProc
from tests.gateway_support import make_gateway_env, report
from tests.recovery_support import TOKENS
from tests.sqlserver_fake import VERIFIER, WRITER, FakeSql

DB, SCHEMA, TABLE, KEY = "dataops_sim_test", "dbo", "orders", "order_id"
ALLOWLIST = f"sim-test:{DB}.{SCHEMA}.{TABLE}:{KEY}:total_amount"
# SYNTHETIC rows that mirror the shape of the verified scenario (SCN-02). They exist only in this in-memory fake.
ROWS = {str(i): {"order_id": i, "source_event_id": f"SCN2-000{n}", "total_amount": Decimal(t), "currency": "NZD", "scenario_id": "SCN-02-DATA-QUALITY"}
        for n, (i, t) in enumerate([(174, "650.92"), (175, "464.65"), (176, "1334.29")], 1)}
ITEMS = {"174": "640.92", "175": "454.65", "176": "1324.29"}


# the child process stand-in lives in tests/executor_support.py


class Stack:
    def __init__(self, tmp_path, *, name="i", die_after_redeem=False, bad_identity=False, parent_secrets=True):
        self.reg = EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": ALLOWLIST})
        assert self.reg.config_error is None and len(self.reg.write_targets) == 1
        self.server = FakeSql(DB, SCHEMA, TABLE, KEY, ROWS)
        self.signer = Ed25519GrantSigner.generate()
        self.spawned: list[ThreadProc] = []
        connect = self.server.connector(WRITER)
        flags = {"die_after_redeem": die_after_redeem,
                 "rewrite_identity": (WRITER.replace("\\", "\\\\"), "TESTHOST\\\\someone_else") if bad_identity else None}

        def spawn(cmd, **kw):
            p = ThreadProc(kw["env"], connect, **flags)
            self.spawned.append(p)
            return p

        parent_env = {"WRITER_IDENTITY": WRITER, "WRITER_SQL_GRANTS_APPROVAL": "grants-ref", "WRITE_INFRASTRUCTURE_APPROVAL": "infra-ref",
                      "WRITE_TARGET_ALLOWLIST": ALLOWLIST, "PATH": "/usr/bin"}
        if parent_secrets:
            parent_env.update({"APPROVAL_SIGNING_KEY": "A" * 40, "EXECUTION_GRANT_SIGNING_KEY_FILE": "/secret/key", "DATABASE_URL": "sqlite:///x",
                               "GOVERNANCE_LEDGER_PATH": "/ledger", "PLATFORM_REMEDIATION_TOKEN": "tok", "OPENAI_API_KEY": "sk-x"})
        prereq = RealWritePrerequisites(WRITER, "grants-ref", "infra-ref", 1)
        self.writer = ExecutorProcessAdapter(command=["python", "-m", "app.writer.executor"], prerequisites=prereq, targets=self.reg.write_targets,
                                             child_env=parent_env, activation="activation-ref",
                                             public_key=base64.b64encode(self.signer.public_key).decode(), spawn=spawn)
        self.verifier = SqlServerVerifier(connect=self.server.connector(VERIFIER), targets=self.reg.write_targets, identity=VERIFIER,
                                          writer_identity=WRITER, approval="f4-ref")
        self.env = make_gateway_env(tmp_path, registry=self.reg, writer=self.writer, verifier=self.verifier, name=name, signer=self.signer)
        self.api = ApprovalApiService(self.env.base.approvals, self.env.operations)

    def rep(self):
        ev = EvidenceItem(evidence_id="E1", call_id="c1", tool="diagnose_data_quality", status="issue_detected", severity="high",
                          summary="order totals differ from line items", affected_records=[f"order:{k}" for k in ROWS],
                          digest={"evidence": [quality_entry()]}, collected_at=self.env.clock.now.isoformat())
        return report(self.env.clock).model_copy(update={"evidence": [ev, report(self.env.clock).evidence[1]]})

    def finding(self, key="174", **over):
        body = {"finding_type": "field_value_mismatch", "target_id": f"sim-test/{TABLE}", "record_key": key, "field": "total_amount",
                "observed_value": f"{ROWS[key]['total_amount']}", "expected_value": ITEMS[key], "incident_id": "INC-GW-1",
                "investigation_id": "INV-GW-1", "evidence_refs": ["E1"]}
        body.update(over)
        return parse_finding(body)

    def plan(self, **kw):
        return plan_remediation(self.finding(**kw), registry=self.reg, report=self.rep())

    def propose(self, **kw):
        return asyncio.run(self.env.gateway.propose(self.plan(**kw), report=self.rep(), requester=Requester.from_subject("agent:dataops", "ops.user")))

    def approved(self, **kw):
        d = self.propose(**kw)
        assert d.outcome == REQUIRE_APPROVAL, d
        _, op = self.api.decide(d.approval_request_id, "approve", TOKENS["admin"], "checked the exact change")
        assert op["state"] == "APPROVED"
        return d

    def work(self):
        return asyncio.run(self.env.execution.run_approved())


def quality_entry(rows=None, **over):
    rows = rows if rows is not None else [{"order_id": int(k), "source_event_id": ROWS[k]["source_event_id"], "total_amount": str(ROWS[k]["total_amount"]),
                                           "items_total": ITEMS[k], "difference": "10.00"} for k in ROWS]
    entry = {"type": "rule_result", "rule_name": "order_total_matches_line_items", "outcome": "fail", "rows": rows,
             "rows_total": len(rows), "rows_truncated": False}
    entry.update(over)
    return entry


@pytest.fixture
def stack(tmp_path):
    return Stack(tmp_path)


def amounts(server):
    return {k: str(v["total_amount"]) for k, v in server.snapshot().items()}


# ============================================================================================ asymmetric signing
def _grant(signer, **over):
    g = {name: f"v-{name}" for name in GRANT_FIELDS}
    g["key_id"] = signer.key_id
    g.update(over)
    g["seal"] = signer.seal(g)
    return g


def test_an_ed25519_grant_verifies_with_the_public_key_alone():
    s = Ed25519GrantSigner.generate()
    g = _grant(s)
    assert GrantVerifier(s.public_key).verify(g) is True and s.verify(g) is True


def test_the_verify_only_object_cannot_mint_a_grant():
    v = GrantVerifier(Ed25519GrantSigner.generate().public_key)
    assert not hasattr(v, "seal") and not hasattr(v, "sign") and not any("private" in a for a in vars(v))


@pytest.mark.parametrize("field", [f for f in GRANT_FIELDS if f != "key_id"])
def test_changing_any_signed_grant_field_breaks_the_signature(field):
    s = Ed25519GrantSigner.generate()
    g = _grant(s)
    assert GrantVerifier(s.public_key).verify({**g, field: "tampered"}) is False


def test_a_grant_signed_by_another_key_or_with_a_wrong_key_id_is_refused():
    a, b = Ed25519GrantSigner.generate(), Ed25519GrantSigner.generate()
    assert GrantVerifier(a.public_key).verify(_grant(b)) is False
    assert GrantVerifier(a.public_key).verify(_grant(b, key_id=a.key_id)) is False
    assert GrantVerifier(a.public_key).verify({**_grant(a), "seal": "!!not-base64!!"}) is False
    assert GrantVerifier(a.public_key).verify({k: v for k, v in _grant(a).items() if k != "nonce"}) is False


def test_an_hmac_seal_is_never_accepted_by_the_public_key_verifier():
    legacy = GrantSigner(b"k" * 32)
    pub = Ed25519GrantSigner.generate()
    g = {name: "x" for name in GRANT_FIELDS}
    g["key_id"] = pub.key_id
    g["seal"] = legacy.seal(g)
    assert GrantVerifier(pub.public_key).verify(g) is False


def test_key_material_is_validated_and_never_printed():
    with pytest.raises(GatewayConfigError):
        Ed25519GrantSigner(b"short")
    with pytest.raises(GatewayConfigError):
        GrantVerifier(b"short")
    s = Ed25519GrantSigner.generate()
    assert "ed-" in repr(s) and base64.b64encode(s.public_key).decode() not in repr(s)


def test_the_signer_is_built_from_a_key_file_and_a_bad_file_fails_closed(tmp_path):
    seed = tmp_path / "seed.b64"
    seed.write_bytes(base64.b64encode(b"\x07" * 32))
    s = build_signer({"EXECUTION_GRANT_SIGNING_KEY_FILE": str(seed)}, approval_key=None)
    assert isinstance(s, Ed25519GrantSigner)
    with pytest.raises(GatewayConfigError):
        build_signer({"EXECUTION_GRANT_SIGNING_KEY_FILE": str(tmp_path / "missing")}, approval_key=None)


# ============================================================================================ the planner and the finding builder
def test_findings_are_built_deterministically_from_complete_evidence(stack):
    found = findings_from_report(stack.rep(), stack.reg, incident_id="INC-GW-1")
    assert [f["record_key"] for f in found] == ["174", "175", "176"]
    assert found[0]["observed_value"] == "650.92" and found[0]["expected_value"] == "640.92" and found[0]["target_id"] == "sim-test/orders"
    assert all(plan_remediation(parse_finding(f), registry=stack.reg, report=stack.rep()) for f in found)


@pytest.mark.parametrize("entry", [
    quality_entry(rows_truncated=True), quality_entry(rows_total=99), quality_entry(outcome="pass"),
    quality_entry(rows=[{"order_id": 1, "total_amount": "650.92", "items_total": "640.92", "difference": "9.00"}]),
    quality_entry(rows=[{"order_id": 1, "total_amount": "650.9", "items_total": "640.92", "difference": "10.00"}]),
    quality_entry(rows=["…3 more of 8"]),
])
def test_truncated_or_inconsistent_evidence_yields_no_finding(stack, entry):
    item = stack.rep().evidence[0].model_copy(update={"digest": {"evidence": [entry]}})
    rep = stack.rep().model_copy(update={"evidence": [item]})
    assert findings_from_report(rep, stack.reg, incident_id="INC-GW-1") == []


def test_a_truncated_evidence_item_yields_no_finding(stack):
    rep = stack.rep().model_copy(update={"evidence": [stack.rep().evidence[0].model_copy(update={"truncated": True})]})
    assert findings_from_report(rep, stack.reg, incident_id="INC-GW-1") == []


@pytest.mark.parametrize("over,code", [
    ({"expected_value": "100.00"}, "evidence_does_not_support_values"),     # a free numeric edit that the evidence does not contain
    ({"expected_value": "650.92", "observed_value": "640.92"}, "transition_not_permitted"),   # raising a total
    ({"expected_value": "640.9"}, "value_type_unsupported"),
    ({"observed_value": "650.92", "expected_value": "650.92"}, "nothing_to_correct"),
    ({"record_key": "175"}, "evidence_does_not_support_values"),            # the evidence row for 175 holds different values
    ({"evidence_refs": ["E2"]}, "evidence_does_not_support_values"),
])
def test_the_planner_refuses_a_total_the_evidence_does_not_prove(stack, over, code):
    with pytest.raises(PlanRefused) as exc:
        stack.plan(**over)
    assert exc.value.code == code


def test_the_proposal_holds_exact_decimal_text_for_the_sim_test_target(stack):
    p = stack.plan().parameters
    assert (p["database"], p["table"], p["key_column"], p["key_values"]) == (DB, "orders", "order_id", ["174"])
    assert p["new_values"] == {"total_amount": "640.92"} and p["expected_before"] == {"174": {"total_amount": "650.92"}}


def test_the_status_field_is_not_writable_on_the_sim_test_target(stack):
    with pytest.raises(PlanRefused) as exc:
        stack.plan(field="status", observed_value="paid", expected_value="shipped")
    assert exc.value.code == "field_not_permitted"


# ============================================================================================ the executor process (positive, SIMULATED)
def test_positive_end_to_end_through_the_separate_executor_is_simulated(stack):
    d = stack.approved()
    assert stack.server.writes() == [] and not stack.spawned            # approval alone never executes
    assert [r.state for r in stack.work()] == ["SUCCEEDED"]
    after = amounts(stack.server)
    assert after == {"174": "640.92", "175": "464.65", "176": "1334.29"}
    assert stack.server.commits == 1 and len(stack.spawned) == 1
    assert stack.env.op(d.operation_id)["state"] == "SUCCEEDED"


def test_the_executor_receives_only_the_allow_listed_environment(stack):
    stack.approved()
    stack.work()
    seen = set(stack.spawned[0].env_seen)
    assert seen <= set(executor.CHILD_ENV_NAMES)
    assert not seen & {"APPROVAL_SIGNING_KEY", "EXECUTION_GRANT_SIGNING_KEY_FILE", "DATABASE_URL", "GOVERNANCE_LEDGER_PATH",
                       "PLATFORM_REMEDIATION_TOKEN", "OPENAI_API_KEY"}
    assert stack.spawned[0].env_seen[executor.PUBLIC_KEY_ENV] == base64.b64encode(stack.signer.public_key).decode()


def test_the_executor_module_names_no_signing_key_ledger_or_approval_service():
    import ast
    import app.writer.executor as mod
    tree = ast.parse(open(mod.__file__).read())
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not names & {"Ed25519GrantSigner", "GrantSigner", "ApprovalService", "LedgerService", "seal"}
    assert not imported & {"Ed25519GrantSigner", "GrantSigner", "ApprovalService", "LedgerService", "build_signer"}
    assert "GrantVerifier" in imported
    assert not {n for n in executor.CHILD_ENV_NAMES if "KEY" in n and n != executor.PUBLIC_KEY_ENV}


def _run_executor(stack, grant, plan, *, redeem_answers=(True,)):
    """Drive the executor's real line protocol directly with a (possibly forged) grant."""
    body = {"template_id": plan.template_id, "environment_id": plan.environment_id, "database": plan.database, "schema": plan.schema,
            "table": plan.table, "key_column": plan.key_column, "key_values": list(plan.key_values), "new_values": dict(plan.new_values),
            "expected_before": {k: dict(v) for k, v in plan.expected_before.items()}}
    answers = "".join(json.dumps({"ok": a}) + "\n" for a in redeem_answers)
    stdin = io.StringIO(json.dumps({"grant": grant, "plan": body, "budget": {"total_seconds": 5, "lock_timeout_seconds": 1}}) + "\n" + answers)
    out = io.StringIO()
    env = {"WRITER_IDENTITY": WRITER, "WRITER_SQL_GRANTS_APPROVAL": "g", "WRITE_INFRASTRUCTURE_APPROVAL": "i", "WRITE_TARGET_ALLOWLIST": ALLOWLIST,
           executor.ACTIVATION_ENV: "act", executor.PUBLIC_KEY_ENV: base64.b64encode(stack.signer.public_key).decode()}
    rc = executor.run(stdin, out, env, stack.server.connector(WRITER))
    return rc, [json.loads(line) for line in out.getvalue().splitlines()]


def _signed_grant(stack, signer, plan, **over):
    g = {name: f"v-{name}" for name in GRANT_FIELDS}
    g.update(plan_digest=plan.digest, key_id=signer.key_id, grant_id="G-1", expires_at="2999-01-01T00:00:00.000000Z")
    g.update(over)
    g["seal"] = signer.seal(g)
    return g


def _plan(stack):
    return StatementPlan.from_parameters(stack.plan().parameters)


def test_the_executor_applies_a_validly_signed_grant_and_redeems_it_once(stack):
    plan = _plan(stack)
    rc, msgs = _run_executor(stack, _signed_grant(stack, stack.signer, plan), plan)
    assert rc == 0 and [m["type"] for m in msgs] == ["redeem", "result"] and msgs[-1]["status"] == "committed"
    assert amounts(stack.server)["174"] == "640.92"


def test_a_forged_grant_is_rejected_before_redemption_and_nothing_is_written(stack):
    plan = _plan(stack)
    forged = _signed_grant(stack, Ed25519GrantSigner.generate(), plan, key_id=stack.signer.key_id)
    rc, msgs = _run_executor(stack, forged, plan)
    assert [m["type"] for m in msgs] == ["rejected"] and msgs[0]["code"] == "grant_seal_invalid"
    assert stack.server.writes() == [] and amounts(stack.server)["174"] == "650.92"


def test_a_grant_for_a_different_plan_or_an_expired_grant_is_rejected(stack):
    plan = _plan(stack)
    other = stack.plan(key="175").parameters
    _, msgs = _run_executor(stack, _signed_grant(stack, stack.signer, StatementPlan.from_parameters(other)), plan)
    assert msgs[0]["code"] == "plan_digest_mismatch"
    _, msgs = _run_executor(stack, _signed_grant(stack, stack.signer, plan, expires_at="2000-01-01T00:00:00.000000Z"), plan)
    assert msgs[0]["code"] == "grant_expired" and stack.server.writes() == []


def test_a_replayed_grant_is_refused_when_the_worker_will_not_redeem_it_again(stack):
    plan = _plan(stack)
    _, msgs = _run_executor(stack, _signed_grant(stack, stack.signer, plan), plan, redeem_answers=(False,))
    assert [m["type"] for m in msgs] == ["redeem", "rejected"] and msgs[-1]["code"] == "grant_not_redeemable"
    assert stack.server.writes() == [] and amounts(stack.server)["174"] == "650.92"


def test_the_worker_redeems_a_grant_exactly_once_even_if_the_executor_asks_twice(stack):
    stack.approved()
    adapter = stack.writer
    plan = _plan(stack)
    calls = []
    grant = _signed_grant(stack, stack.signer, plan)
    first = adapter.apply(grant, plan, redeem=lambda gid: calls.append(gid) or len(calls) == 1, budget=ExecutionBudget(5, 1))
    assert first.status == "committed"
    with pytest.raises(GrantRejected) as exc:
        adapter.apply(grant, plan, redeem=lambda gid: calls.append(gid) or len(calls) == 1, budget=ExecutionBudget(5, 1))
    assert exc.value.code == "grant_not_redeemable" and stack.server.commits == 1


def test_the_executor_refuses_a_target_that_is_not_allow_listed_or_is_protected(stack):
    for db in ("dataops_ecommerce_demo", "dataops_sim"):
        bad = StatementPlan("update_keyed_rows_with_expected_before_v1", "sim-test", db, "dbo", "orders", "order_id", ("174",),
                            {"total_amount": "640.92"}, {"174": {"total_amount": "650.92"}})
        _, msgs = _run_executor(stack, _signed_grant(stack, stack.signer, bad), bad)
        assert msgs[0]["type"] == "rejected" and msgs[0]["code"] == "target_not_allowlisted"
    assert stack.server.writes() == []


def test_a_request_the_executor_cannot_parse_is_answered_not_run(stack):
    out = io.StringIO()
    assert executor.run(io.StringIO("not json\n"), out, {}, None) == 2 and json.loads(out.getvalue())["type"] == "unavailable"


def test_without_a_public_key_the_executor_is_unavailable_and_never_connects(stack):
    plan = _plan(stack)
    stdin = io.StringIO(json.dumps({"grant": {}, "plan": {"template_id": plan.template_id, "environment_id": "e", "database": "d", "schema": "s",
                                                           "table": "t", "key_column": "k", "key_values": ["1"], "new_values": {"a": "b"},
                                                           "expected_before": {"1": {"a": "c"}}},
                                    "budget": {"total_seconds": 1, "lock_timeout_seconds": 1}}) + "\n")
    out = io.StringIO()
    executor.run(stdin, out, {}, stack.server.connector(WRITER))
    assert json.loads(out.getvalue())["code"] == "grant_public_key_not_configured" and stack.server.writes() == []


# ============================================================================================ uncertain outcomes
def test_an_executor_that_dies_after_redemption_leaves_the_operation_uncertain(tmp_path):
    s = Stack(tmp_path, name="u", die_after_redeem=True)
    d = s.approved()
    assert [r.state for r in s.work()] == ["UNCERTAIN"]
    assert s.server.writes() == [] and s.env.op(d.operation_id)["state"] == "UNCERTAIN"
    assert s.work() == []                                                      # never retried automatically


def test_a_result_that_claims_a_different_identity_is_not_trusted(tmp_path):
    s = Stack(tmp_path, name="b", bad_identity=True)
    s.approved()
    assert [r.state for r in s.work()] == ["UNCERTAIN"]


def test_an_executor_that_cannot_start_never_redeems_and_the_operation_fails_closed(tmp_path):
    s = Stack(tmp_path, name="n")

    def refuse(*a, **k):
        raise OSError("no such launcher")

    s.writer._spawn = refuse
    d = s.approved()
    states = [r.state for r in s.work()]
    assert states and states[0] != "SUCCEEDED" and s.server.writes() == []
    assert s.env.op(d.operation_id)["state"] != "SUCCEEDED"


def test_the_adapter_reports_what_is_missing_and_never_runs_unready(tmp_path):
    prereq = RealWritePrerequisites("", "", "", 0)
    a = ExecutorProcessAdapter(command=[], prerequisites=prereq, targets=(), child_env={})
    assert {"writer_identity_not_approved", "writer_executor_not_configured", "grant_public_key_not_configured", "real_writer_not_activated"} <= set(a.readiness())
    with pytest.raises(WriterUnavailable):
        a.apply({}, StatementPlan("t", "e", "d", "s", "t", "k", ("1",), {"a": "b"}, {"1": {"a": "c"}}), redeem=lambda g: True, budget=ExecutionBudget(1, 1))


# ============================================================================================ denial scenario (NEGATIVE)
def test_negative_a_protected_database_target_is_blocked_and_the_executor_never_starts(tmp_path):
    s = Stack(tmp_path, name="p")
    action = s.plan()
    params = dict(action.parameters, database="dataops_ecommerce_demo")
    bad = action.model_copy(update={"parameters": params})
    d = asyncio.run(s.env.gateway.propose(bad, report=s.rep(), requester=Requester.from_subject("agent:dataops", "ops.user")))
    assert d.outcome == BLOCK
    assert s.work() == [] and not s.spawned and s.server.writes() == []


def test_the_registry_refuses_an_allow_list_entry_for_a_protected_database():
    for db in ("dataops_sim", "dataops_ecommerce_demo"):
        r = EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": f"sim-test:{db}.dbo.orders:order_id:total_amount"})
        assert r.config_error is not None and not r.write_targets


# ============================================================================================ production wiring
def test_the_production_writer_is_the_executor_adapter_and_holds_no_signing_key(tmp_path):
    from app.recovery.auth import token_digest
    from app.services.container import build_services
    from tests.api_support import API_TOKENS
    seed = tmp_path / "seed.b64"
    seed.write_bytes(base64.b64encode(b"\x09" * 32))
    creds = json.dumps([{"subject": "admin.user", "token_sha256": token_digest(API_TOKENS["admin"]), "roles": ["recovery_admin"]}])
    base = {"DATABASE_URL": f"sqlite:///{(tmp_path / 'o.sqlite3').as_posix()}", "APP_ENV": "development", "APPROVAL_AUTH_MODE": "dev_static",
            "APPROVAL_DEV_CREDENTIALS": creds, "APPROVAL_SIGNING_KEY": "s" * 40, "GOVERNANCE_LEDGER_PATH": str(tmp_path / "l.jsonl"),
            "APPROVAL_STORE_PATH": str(tmp_path / "a.sqlite3"), "GATEWAY_SQL_SERVER": "localhost\\SQLEXPRESS", "WRITE_TARGET_ALLOWLIST": ALLOWLIST,
            "EXECUTION_GRANT_SIGNING_KEY_FILE": str(seed)}
    gw = build_services(base).gateway
    writer = gw.execution.writer
    assert type(writer).__name__ == "ExecutorProcessAdapter" and isinstance(gw.execution.signer, Ed25519GrantSigner)
    assert "grant_public_key_not_configured" not in gw.writer_readiness
    assert {"writer_identity_not_approved", "real_writer_not_activated", "writer_executor_not_configured"} <= set(gw.writer_readiness)
    assert not hasattr(writer, "signer") and "seal" not in dir(writer)
    assert asyncio.run(gw.execution.run_approved()) == []
