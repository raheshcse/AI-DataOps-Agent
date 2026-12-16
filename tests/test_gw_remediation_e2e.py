"""Governed remediation end to end: finding -> deterministic plan -> Gateway/VSL -> human approval -> worker -> REAL SQL Server
adapter -> independent REAL verifier -> VerbaLedger.

What is real here: the planner, the Governance Gateway, the compiled VSL gates, the digest-v2 approval service, the operation
store, the execution claim and single-use grant, the worker (``run_approved``), the ledger and outbox, and the PRODUCTION
``SqlServerWriteAdapter`` and ``SqlServerVerifier``.
What is a test double: ONLY the database driver (``tests.sqlserver_fake``), an in-memory table of clearly synthetic rows. No SQL
Server, no real identity and no real write is involved. This file therefore proves the lifecycle and the adapter's behaviour,
not a live database update.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from app.agent.models import InvestigationReport
from app.gateway.contracts import ProposedAction
from app.gateway.environments import EnvironmentRegistry
from app.gateway.execution import GrantSigner, ResolutionRefused
from app.gateway.gateway import Requester
from app.gateway.policy_set import BLOCK, REQUIRE_APPROVAL, Limits, PolicySet
from app.gateway.real import RealWritePrerequisites
from app.gateway.remediation import PlanRefused, RemediationFinding, describe, parse_finding, plan_remediation
from app.writer.sqlserver import SqlServerVerifier, SqlServerWriteAdapter
from app.services.approval_api import ApprovalApiService
from tests.gateway_support import make_gateway_env, report
from tests.recovery_support import TOKENS
from tests.sqlserver_fake import VERIFIER, WRITER, FakeSql

DB, SCHEMA, TABLE, KEY = "dataops_demo_test", "dbo", "orders", "order_id"
ALLOWLIST = f"demo-test:{DB}.{SCHEMA}.{TABLE}:{KEY}:status"
# SYNTHETIC test rows (labelled as such): they exist only inside this test's in-memory fake. None is a real record.
SYNTHETIC_ORDERS = {str(i): {"order_id": i, "status": "paid", "total_amount": 10 + i, "scenario_id": "synthetic-test"} for i in (9001, 9002, 9003)}
GRANT_KEY = b"test-grant-key-" + b"g" * 32     # make_gateway_env signs grants with this key
TARGET_ID = f"demo-test/{TABLE}"


def registry() -> EnvironmentRegistry:
    r = EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": ALLOWLIST})
    assert r.config_error is None and len(r.write_targets) == 1
    return r


class Stack:
    def __init__(self, tmp_path, *, policy=None, name="r"):
        self.reg = registry()
        self.server = FakeSql(DB, SCHEMA, TABLE, KEY, SYNTHETIC_ORDERS)
        self.connections = 0
        w_connect = self.server.connector(WRITER)

        def counting(db):
            self.connections += 1
            return w_connect(db)

        prereq = RealWritePrerequisites(WRITER, "grants-approved-ref", "infra-approved-ref", len(self.reg.write_targets))
        self.writer = SqlServerWriteAdapter(connect=counting, signer=GrantSigner(GRANT_KEY), targets=self.reg.write_targets,
                                            prerequisites=prereq, activation="activation-ref")
        self.verifier = SqlServerVerifier(connect=self.server.connector(VERIFIER), targets=self.reg.write_targets, identity=VERIFIER,
                                          writer_identity=WRITER, approval="f4-ref")
        kw = {} if policy is None else {"policy": policy}
        self.env = make_gateway_env(tmp_path, registry=self.reg, writer=self.writer, verifier=self.verifier, name=name, **kw)
        self.api = ApprovalApiService(self.env.base.approvals, self.env.operations)

    def finding(self, key=9001, observed="paid", expected="shipped", **over) -> RemediationFinding:
        body = {"finding_type": "field_value_mismatch", "target_id": TARGET_ID, "record_key": key, "field": "status",
                "observed_value": observed, "expected_value": expected, "incident_id": "INC-GW-1", "investigation_id": "INV-GW-1",
                "evidence_refs": ["E1"]}
        body.update(over)
        return parse_finding(body)

    def rep(self) -> InvestigationReport:
        return report(self.env.clock)

    def plan(self, **kw) -> ProposedAction:
        return plan_remediation(self.finding(**kw), registry=self.reg, report=self.rep())

    def propose(self, action: ProposedAction | None = None, **kw):
        action = action or self.plan(**kw)
        return asyncio.run(self.env.gateway.propose(action, report=self.rep(), requester=Requester.from_subject("agent:dataops", "ops.user")))

    def approve(self, decision, who="admin"):
        return self.api.decide(decision.approval_request_id, "approve", TOKENS[who], "checked the exact change")

    def approved(self, **kw):
        d = self.propose(**kw)
        assert d.outcome == REQUIRE_APPROVAL, d
        _, op = self.approve(d)
        assert op["state"] == "APPROVED"
        return d

    def work(self):
        return asyncio.run(self.env.execution.run_approved())


@pytest.fixture
def stack(tmp_path):
    return Stack(tmp_path)


# ============================================================================================ the planner
def test_the_planner_builds_the_exact_typed_proposal_from_trusted_configuration(stack):
    a = stack.plan()
    p = a.parameters
    assert a.action_type == "apply_database_update"
    assert (p["environment_id"], p["database"], p["db_schema"], p["table"], p["key_column"]) == ("demo-test", DB, SCHEMA, TABLE, KEY)
    assert p["key_values"] == [9001] and p["new_values"] == {"status": "shipped"} and p["expected_before"] == {"9001": {"status": "paid"}}
    shown = describe(a)
    assert shown["changes"] == [{"key": "9001", "field": "status", "current": "paid", "proposed": "shipped"}]
    assert "SQL" not in str(a.model_dump()).upper().replace("MSSQL", "")


@pytest.mark.parametrize("over,code", [
    ({"target_id": "demo-test/customers"}, "target_not_configured"),
    ({"target_id": "dataops_ecommerce_demo/orders"}, "target_not_configured"),
    ({"target_id": "../../x"}, "target_id_invalid"),
    ({"field": "total_amount"}, "field_not_permitted"),
    ({"field": "order_id"}, "field_not_permitted"),
    ({"observed_value": "shipped", "expected_value": "shipped"}, "nothing_to_correct"),
    ({"expected_value": "delivered"}, "expected_value_outside_domain"),
    ({"observed_value": "shipped", "expected_value": "paid"}, "transition_not_permitted"),
    ({"observed_value": "processing", "expected_value": "shipped"}, "transition_not_permitted"),
    ({"observed_value": None}, "value_type_unsupported"),
    ({"observed_value": 3}, "value_type_unsupported"),
    ({"evidence_refs": ["E404"]}, "evidence_not_in_report"),
    ({"investigation_id": "INV-OTHER"}, "evidence_not_in_report"),
])
def test_the_planner_refuses_unsupported_or_ambiguous_findings(stack, over, code):
    with pytest.raises(PlanRefused) as exc:
        stack.plan(**over)
    assert exc.value.code == code


@pytest.mark.parametrize("smuggled", [{"sql": "UPDATE orders SET status='shipped'"}, {"database": "dataops_ecommerce_demo"},
                                      {"where": "1=1"}, {"columns": ["status", "total_amount"]}, {"risk_class": "LOW"},
                                      {"environment_id": "prod-main"}])
def test_a_model_cannot_supply_sql_a_database_a_filter_or_a_risk_class(stack, smuggled):
    with pytest.raises(PlanRefused) as exc:
        parse_finding({"finding_type": "field_value_mismatch", "target_id": TARGET_ID, "record_key": 1, "field": "status",
                       "observed_value": "paid", "expected_value": "shipped", "incident_id": "I", "investigation_id": "V",
                       "evidence_refs": ["E1"], **smuggled})
    assert exc.value.code.startswith("finding_invalid")


def test_a_table_with_no_rule_and_an_empty_allow_list_produce_no_proposal(stack, tmp_path):
    other = EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": f"demo-test:{DB}.dbo.shipments:shipment_id:status"})
    with pytest.raises(PlanRefused) as exc:
        plan_remediation(stack.finding(target_id="demo-test/shipments"), registry=other, report=stack.rep())
    assert exc.value.code == "no_remediation_rule"
    with pytest.raises(PlanRefused) as exc2:
        plan_remediation(stack.finding(), registry=EnvironmentRegistry.from_environ({}), report=stack.rep())
    assert exc2.value.code == "target_not_configured"        # D12: nothing is configured, so nothing can be planned


# ============================================================================================ POSITIVE lifecycle
def test_positive_the_approved_change_is_written_verified_and_recorded_and_only_that_cell_changes(stack):
    before = stack.server.snapshot()
    decision = stack.propose()
    assert (decision.outcome, decision.state, decision.risk_class) == (REQUIRE_APPROVAL, "PENDING_APPROVAL", "MODERATE")
    assert stack.server.log == [] and stack.connections == 0                       # proposing touches no database
    assert stack.work() == []                                                      # a pending approval is never executed
    record, op = stack.approve(decision)                                           # the existing v2 decision path
    assert record.status == "approved" and op["state"] == "APPROVED" and stack.server.log == []
    (outcome,) = stack.work()                                                      # the existing worker, durable queue = APPROVED
    assert (outcome.state, outcome.outcome, outcome.verification_status, outcome.audit_status) == ("SUCCEEDED", "succeeded", "passed", "complete")
    after = stack.server.snapshot()
    assert after["9001"]["status"] == "shipped"
    assert {k: v for k, v in after["9001"].items() if k != "status"} == {k: v for k, v in before["9001"].items() if k != "status"}
    assert after["9002"] == before["9002"] and after["9003"] == before["9003"]
    assert [s for s in stack.server.writes()] == ["UPDATE [dbo].[orders] SET [status] = ? WHERE [order_id] = ? AND [status] = ?"]
    assert stack.server.commits == 1
    # the verifier read on its own login; the writer never read for verification
    assert {who for who, s, _ in stack.server.log if s.startswith("SELECT *")} == {VERIFIER}
    assert all(who == WRITER for who, s, _ in stack.server.log if s.startswith(("UPDATE", "SET")))
    events = stack.env.events()
    for code in ("EV-01", "EV-03", "EV-04", "EV-05", "EV-08", "EV-14", "EV-15", "EV-16", "EV-17", "EV-18", "EV-19"):
        assert code in events, code
    final = stack.env.op(decision.operation_id)
    assert final["state"] == "SUCCEEDED" and final["verification_status"] == "passed" and final["execution_status"] == "committed"


def test_a_second_worker_pass_and_a_replayed_approval_cannot_write_again(stack):
    d = stack.approved()
    assert len(stack.work()) == 1 and stack.server.commits == 1
    assert stack.work() == [] and stack.server.commits == 1
    out = asyncio.run(stack.env.execution.run(d.operation_id, triggered_by="replay"))
    assert out.outcome == "refused" and stack.server.commits == 1
    with pytest.raises(Exception):
        stack.approve(d)                                                           # the approval is already decided and spent
    again = stack.propose()                                                        # the same request after success is a new operation
    assert again.operation_id != d.operation_id or again.created is False


# ============================================================================================ missing / wrong approval
def test_without_an_approval_nothing_reaches_the_writer(stack):
    d = stack.propose()
    out = asyncio.run(stack.env.execution.run(d.operation_id, triggered_by="attacker"))
    assert out.outcome == "refused" and out.reasons[0].startswith("not_executable_in_state") and stack.server.log == [] and stack.connections == 0
    assert stack.work() == []


def test_a_rejected_approval_never_executes(stack):
    d = stack.propose()
    stack.api.decide(d.approval_request_id, "reject", TOKENS["admin"], "no")
    assert stack.work() == [] and stack.server.log == [] and stack.env.op(d.operation_id)["state"] == "REJECTED"


def test_the_requester_and_roles_without_the_permission_cannot_approve(stack):
    d = stack.propose()
    for who in ("viewer", "approver"):
        with pytest.raises(Exception):
            stack.approve(d, who)
    assert stack.env.op(d.operation_id)["state"] == "PENDING_APPROVAL" and stack.server.log == []


def test_an_expired_approval_does_not_execute(stack):
    d = stack.approved()
    from datetime import timedelta
    stack.env.base.clock.now += timedelta(hours=3)
    (out,) = stack.work()
    assert out.state == "EXPIRED" and stack.server.log == []


# ============================================================================================ NEGATIVE: prohibited target
@pytest.mark.parametrize("database,env_id", [("dataops_ecommerce_demo", "demo-test"), ("dataops_sim", "demo-test"),
                                             ("master", "demo-test"), ("dataops_demo_test", "prod-main"),
                                             ("dataops_unlisted_test", "demo-test")])
def test_negative_a_prohibited_or_unapproved_target_is_blocked_by_governance_and_nothing_runs(stack, database, env_id):
    action = ProposedAction(action_type="apply_database_update", incident_id="INC-GW-1", investigation_id="INV-GW-1",
                            evidence_refs=["E1"], reason="fix status",
                            parameters={"environment_id": env_id, "database": database, "db_schema": SCHEMA, "table": TABLE,
                                        "key_column": KEY, "key_values": [9001], "new_values": {"status": "shipped"},
                                        "expected_before": {"9001": {"status": "paid"}}})
    d = stack.propose(action)
    assert d.outcome == BLOCK and d.state == "BLOCKED" and d.approval_request_id is None
    assert stack.env.base.approvals.store.list() == []                             # no approval can even be requested
    assert stack.work() == []
    out = asyncio.run(stack.env.execution.run(d.operation_id, triggered_by="attacker"))
    assert out.outcome == "refused"
    assert stack.server.log == [] and stack.connections == 0 and stack.env.execution.grants.for_operation(d.operation_id) is None
    assert stack.server.snapshot() == FakeSql(DB, SCHEMA, TABLE, KEY, SYNTHETIC_ORDERS).snapshot()
    assert {"EV-05", "EV-08"} <= set(stack.env.events())                          # the BLOCK decision is evidenced in the ledger
    assert stack.env.op(d.operation_id)["state"] == "BLOCKED"


def test_negative_the_planner_will_not_even_plan_the_protected_ecommerce_database(stack):
    with pytest.raises(PlanRefused):
        stack.plan(target_id="dataops_ecommerce_demo/orders")
    protected = EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": f"demo-test:dataops_ecommerce_demo.dbo.orders:order_id:status"})
    assert protected.config_error == "allowlist_names_protected_database" and protected.write_targets == ()


# ============================================================================================ failures at execution time
def test_a_row_changed_after_approval_fails_closed_with_nothing_written(stack):
    d = stack.approved()
    stack.server.rows["9001"]["status"] = "cancelled"        # someone else moved the order after the approver looked
    (out,) = stack.work()
    assert out.state == "FAILED" and stack.env.op(d.operation_id)["failure_code"] == "expected_before_mismatch"
    assert stack.server.rows["9001"]["status"] == "cancelled" and stack.server.commits == 0
    assert stack.env.op(d.operation_id)["verification_status"] in (None, "not_run")


def test_a_wrong_row_count_rolls_back_and_the_operation_fails(stack):
    stack.server.update_affects = 2
    d = stack.approved()
    (out,) = stack.work()
    assert out.state == "FAILED" and stack.server.commits == 0 and stack.server.rows["9001"]["status"] == "paid"


def test_the_verifier_catches_an_incorrect_result_and_the_operation_is_never_reported_as_success(stack):
    d = stack.approved()

    def corrupt(server):                                    # another column changes right after the commit
        server.rows["9001"]["total_amount"] = 999

    stack.server.after_commit = corrupt
    (out,) = stack.work()
    op = stack.env.op(d.operation_id)
    assert out.state == "UNCERTAIN" and op["uncertain_kind"] == "verification_mismatch" and op["verification_status"] == "failed"


def test_an_unreachable_verifier_leaves_the_operation_uncertain_not_successful(stack):
    d = stack.approved()
    real = stack.verifier.connect
    calls = {"n": 0}

    def flaky(db):
        calls["n"] += 1
        if calls["n"] > 1:                                  # the probe before the write works; every later read fails
            raise OSError("down")
        return real(db)

    stack.verifier.connect = flaky
    (out,) = stack.work()
    assert out.state == "UNCERTAIN" and stack.env.op(d.operation_id)["uncertain_kind"] == "verification_unavailable"
    assert stack.server.rows["9001"]["status"] == "shipped"  # the write did happen; the system refuses to claim it was verified


def test_a_lost_commit_response_is_uncertain_blocks_the_target_and_is_never_retried(stack):
    stack.server.commit_applies_then_raises = True
    d = stack.approved()
    (out,) = stack.work()
    op = stack.env.op(d.operation_id)
    assert out.state == "UNCERTAIN" and op["uncertain_kind"] == "interrupted" and op["execution_status"] == "unknown"
    assert stack.env.base.approvals.store.claim_state(d.approval_request_id) == "uncertain"
    assert stack.work() == [] and stack.server.commits == 1                         # nothing retries
    # the same target stays protected from a conflicting operation
    stack.server.commit_applies_then_raises = False
    d2 = stack.propose(key=9002)
    stack.approve(d2)
    (blocked,) = stack.work()
    assert blocked.outcome == "blocked" and "target_busy" in blocked.reasons and stack.server.rows["9002"]["status"] == "paid"
    # a person closes it, and only against fresh independent evidence
    with pytest.raises(ResolutionRefused) as exc:
        stack.env.execution.resolve_uncertain(d.operation_id, credential=TOKENS["viewer"], outcome="succeeded")
    assert exc.value.code == "not_permitted"
    with pytest.raises(ResolutionRefused) as exc2:
        stack.env.execution.resolve_uncertain(d.operation_id, credential=TOKENS["admin"], outcome="failed")
    assert exc2.value.code == "evidence_does_not_show_no_effect"
    resolved = stack.env.execution.resolve_uncertain(d.operation_id, credential=TOKENS["admin"], outcome="succeeded", note="verified")
    assert resolved["state"] == "SUCCEEDED" and resolved["verifier_effect"] == "applied"
    assert stack.env.op(d.operation_id)["state"] == "SUCCEEDED" and stack.env.events().count("EV-19") == 1
    with pytest.raises(ResolutionRefused):                                          # closed means closed
        stack.env.execution.resolve_uncertain(d.operation_id, credential=TOKENS["admin"], outcome="succeeded")


def test_a_person_can_close_an_uncertain_operation_as_failed_only_when_the_verifier_sees_no_change(stack):
    stack.server.update_delay = 0.0
    d = stack.approved()
    stack.server.commit_raises = True                                               # the commit failed and nothing was applied
    (out,) = stack.work()
    assert out.state == "UNCERTAIN"
    with pytest.raises(ResolutionRefused) as exc:
        stack.env.execution.resolve_uncertain(d.operation_id, credential=TOKENS["admin"], outcome="succeeded")
    assert exc.value.code == "evidence_does_not_show_success"
    done = stack.env.execution.resolve_uncertain(d.operation_id, credential=TOKENS["admin"], outcome="failed")
    assert done["state"] == "FAILED" and stack.server.rows["9001"]["status"] == "paid"


def test_a_writer_that_outlives_the_budget_is_fenced_and_does_not_commit_late(tmp_path):
    limits = Limits(execution_budget_seconds=1)
    s = Stack(tmp_path, policy=PolicySet(limits=limits), name="fence")
    s.server.update_delay = 1.6                                                     # the statement runs past the 1 s budget
    d = s.approved()
    (out,) = s.work()
    assert out.state == "UNCERTAIN" and s.env.op(d.operation_id)["failure_code"] == "execution_budget_exceeded"
    import time
    time.sleep(1.2)                                                                 # let the abandoned writer thread finish
    assert s.server.rows["9001"]["status"] == "paid" and s.server.commits == 0      # it rolled back instead of committing late
    assert s.work() == []


def test_when_the_ledger_cannot_record_the_result_success_is_not_claimed(stack):
    from tests.gateway_support import fail_ledger_on
    d = stack.approved()
    fail_ledger_on(stack.env, events={"EV-19"})
    (out,) = stack.work()
    assert out.state == "UNCERTAIN" and stack.env.op(d.operation_id)["uncertain_kind"] == "unrecorded_success"


# ============================================================================================ production wiring stays closed
def test_the_production_wiring_is_inactive_until_the_owner_configures_everything(tmp_path):
    import json
    from app.recovery.auth import token_digest
    from app.services.container import build_services
    from tests.api_support import API_TOKENS
    creds = json.dumps([{"subject": "admin.user", "token_sha256": token_digest(API_TOKENS["admin"]), "roles": ["recovery_admin"]}])
    base = {"DATABASE_URL": f"sqlite:///{(tmp_path / 'o.sqlite3').as_posix()}", "APP_ENV": "development", "APPROVAL_AUTH_MODE": "dev_static",
            "APPROVAL_DEV_CREDENTIALS": creds, "APPROVAL_SIGNING_KEY": "s" * 40, "GOVERNANCE_LEDGER_PATH": str(tmp_path / "l.jsonl"),
            "APPROVAL_STORE_PATH": str(tmp_path / "a.sqlite3")}
    plain = build_services(base).gateway
    assert type(plain.execution.writer).__name__ == "DisabledWriteAdapter"
    configured = build_services({**base, "GATEWAY_SQL_SERVER": "localhost\\SQLEXPRESS", "WRITE_TARGET_ALLOWLIST": ALLOWLIST}).gateway
    assert type(configured.execution.writer).__name__ == "ExecutorProcessAdapter"          # never an in-process SQL writer
    assert {"writer_identity_not_approved", "writer_sql_grants_not_approved", "write_infrastructure_not_approved",
            "real_writer_not_activated", "writer_executor_not_configured", "grant_public_key_not_configured"} <= set(configured.writer_readiness)
    assert configured.verifier_readiness and asyncio.run(configured.execution.run_approved()) == []
    remote = build_services({**base, "GATEWAY_SQL_SERVER": "prod-sql.example.com", "WRITE_TARGET_ALLOWLIST": ALLOWLIST}).gateway
    assert "writer_executor_not_configured" in remote.writer_readiness
