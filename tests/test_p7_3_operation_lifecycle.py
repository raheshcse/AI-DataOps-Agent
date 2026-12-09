"""Milestone 7.3: two-store reconciliation and sweeping, safe re-runs and concurrency, ledger-first fail-closed changes,
the hands-off rule for UNCERTAIN, the closed transition details, and the read-only recovery view (OD6-12)."""

import sqlite3
import threading
from types import SimpleNamespace

import pytest

from app.governance.ledger import GovernanceLedgerError
from app.operations.model import InvalidOperation
from app.operations.recovery_mapping import operation_state_for_recovery
from app.persistence import OperationsDatabase
from app.persistence.operations import OperationRecordStore
from app.services.container import _reconcile_operations
from app.services.operation_reconciler import OperationReconciler
from tests.api_support import api  # noqa: F401  (fixture)
from tests.recovery_support import TOKENS, fresh_evidence, kinds, make_env, sqlite_update
from tests.test_p7_digest_v2 import ACT, POLICY, binding_for, digest
from tests.test_p7_operation_record import new_op


@pytest.fixture
def world(tmp_path):
    env = make_env(tmp_path)
    db = OperationsDatabase(tmp_path / "ops.sqlite3")
    db.migrate()
    ops = OperationRecordStore(db, clock=env.clock)
    return SimpleNamespace(env=env, ops=ops, rec=OperationReconciler(env.approvals, ops), db=db)


def drive(w, op, *states):
    for s in states:
        op = w.ops.transition(op["operation_id"], to_state=s, reason="test_step", actor="service:gateway",
                              expected_state=op["state"], expected_version=op["version"])
    return op


def with_approval(w, *, requester="agent:dataops", kind="agent", behalf="operator.user"):
    op, _ = w.ops.create(new_op(requested_by=requester, requester_kind=kind, on_behalf_of=behalf), actor="service:gateway")
    op = drive(w, op, "VALIDATING", "PENDING_APPROVAL")
    meta = fresh_evidence(("E1",))
    binding = binding_for(w.env, meta, operation_id=op["operation_id"],
                          requester={"subject": requester, "kind": kind, "on_behalf_of": behalf})
    rec = w.env.approvals.create_request_v2(binding=binding, incident_id="INV-1", action=ACT, reason="why",
                                            governance_state="active", evidence_meta=meta)
    op = w.ops.attach_approval(op["operation_id"], approval_request_id=rec.request_id, digest_version=2, expected_version=op["version"])
    return op, rec, binding


def state(w, op):
    return w.ops.get(op["operation_id"])["state"]


# ------------------------------------------------------------------------------------- approval-store driven
def test_an_approval_recorded_before_a_crash_is_carried_to_the_operation_once(world):
    op, rec, _ = with_approval(world)
    world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")  # the operation transition never happened
    first = world.rec.run_once()
    assert state(world, op) == "APPROVED" and first.changed == [(op["operation_id"], "PENDING_APPROVAL", "APPROVED", "reconciled_approval_granted")]
    assert "operation_reconciliation" in kinds(world.env)
    events_before = len(world.ops.events(op["operation_id"]))
    assert world.rec.run_once().changed == [] and len(world.ops.events(op["operation_id"])) == events_before


def test_rejection_and_cancellation_are_carried_over(world):
    a, ra, _ = with_approval(world)
    b, rb, _ = with_approval(world)
    world.env.approvals.reject(ra.request_id, TOKENS["admin"], "no")
    world.env.approvals.cancel_v2(rb.request_id, TOKENS["admin"], "withdrawn")
    world.rec.run_once()
    assert state(world, a) == "REJECTED" and state(world, b) == "CANCELLED"


@pytest.mark.parametrize("approve_first", [False, True])
def test_expiry_is_made_visible_and_final(world, approve_first):
    op, rec, _ = with_approval(world)
    if approve_first:
        world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")
        drive(world, world.ops.get(op["operation_id"]), "APPROVED")
    world.env.clock.advance(minutes=31)
    world.rec.run_once()
    assert world.env.store.get(rec.request_id).status == "expired" and state(world, op) == "EXPIRED"
    assert "approval_expired" in kinds(world.env)


def test_an_approval_that_no_longer_checks_out_blocks_the_operation(world):
    op, rec, _ = with_approval(world, behalf="viewer.user")
    world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")
    sqlite_update(world.env.db_path, "UPDATE approval_requests SET requested_by = 'admin.user' WHERE request_id = ?", (rec.request_id,))
    world.rec.run_once()
    got = world.ops.get(op["operation_id"])
    assert got["state"] == "BLOCKED" and got["state_reason"] == "approval_binding_mismatch"


def test_a_missing_approval_record_blocks_the_operation(world):
    op, _ = world.ops.create(new_op(), actor="service:gateway")
    op = drive(world, op, "VALIDATING", "PENDING_APPROVAL")
    world.ops.attach_approval(op["operation_id"], approval_request_id="apr-" + "f" * 32, digest_version=2, expected_version=op["version"])
    world.rec.run_once()
    assert world.ops.get(op["operation_id"])["state_reason"] == "approval_record_missing"


def test_v1_recovery_approvals_are_never_expired_by_the_sweeper(world):
    v1 = world.env.approvals.create_request(incident_id="INV-1", action=ACT, evidence_refs=("E1",), reason="v1",
                                            governance_state="active", report_status="issue_identified")
    world.env.clock.advance(minutes=31)
    assert world.env.approvals.expire_if_due(v1.request_id) is False and world.env.store.get(v1.request_id).status == "pending"


# ------------------------------------------------------------------------------------- interrupted processes
def test_consumed_but_never_granted_is_blocked_only_when_stale(world):
    op, rec, binding = with_approval(world)
    world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")
    op = drive(world, world.ops.get(op["operation_id"]), "APPROVED")
    world.env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=digest(binding), operation_id=op["operation_id"], active_policy=POLICY)
    world.rec.run_once()
    assert state(world, op) == "APPROVED"  # not stale yet: the Gateway may still be working
    world.env.clock.advance(minutes=6)
    world.rec.run_once()
    assert world.ops.get(op["operation_id"])["state_reason"] == "interrupted_before_grant"


def test_claimed_but_never_spent_is_blocked_and_the_claim_released(world):
    op, rec, binding = with_approval(world)
    world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")
    op = drive(world, world.ops.get(op["operation_id"]), "APPROVED")
    assert world.env.store.claim_execution(binding["idempotency_key"], rec.request_id, "dec-1", "2026-01-01T00:00:00Z")
    world.env.clock.advance(minutes=6)
    world.rec.run_once()
    assert world.ops.get(op["operation_id"])["state_reason"] == "interrupted_before_consume"
    assert world.env.store.claim_state(rec.request_id) == "released"


def test_a_stale_executing_operation_becomes_uncertain_and_its_claim_too(world):
    op, rec, binding = with_approval(world)
    world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")
    op = drive(world, world.ops.get(op["operation_id"]), "APPROVED")
    world.env.store.claim_execution(binding["idempotency_key"], rec.request_id, "dec-1", "2026-01-01T00:00:00Z")
    world.env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=digest(binding), operation_id=op["operation_id"], active_policy=POLICY)
    drive(world, op, "EXECUTING")
    world.rec.run_once()
    assert state(world, op) == "EXECUTING"
    world.env.clock.advance(minutes=6)
    world.rec.run_once()
    got = world.ops.get(op["operation_id"])
    assert got["state"] == "UNCERTAIN" and got["uncertain_kind"] == "interrupted"
    assert world.env.store.claim_state(rec.request_id) == "uncertain"


@pytest.mark.parametrize("path,expected", [
    (("VALIDATING",), "BLOCKED"),
    (("VALIDATING", "AUTHORISED", "EXECUTING", "VERIFYING"), "UNCERTAIN"),
])
def test_other_stale_in_flight_states(world, path, expected):
    op, _ = world.ops.create(new_op(), actor="service:gateway")
    op = drive(world, op, *path)
    world.env.clock.advance(minutes=6)
    world.rec.run_once()
    assert state(world, op) == expected


def test_uncertain_is_never_resolved_and_terminal_states_are_never_touched(world):
    u, _ = world.ops.create(new_op(), actor="service:gateway")
    u = drive(world, u, "VALIDATING", "AUTHORISED", "EXECUTING", "UNCERTAIN")
    t, _ = world.ops.create(new_op(), actor="service:gateway")
    t = drive(world, t, "CANCELLED")
    world.env.clock.advance(days=3)
    assert world.rec.run_once().changed == []
    assert state(world, u) == "UNCERTAIN" and state(world, t) == "CANCELLED"


def test_an_authorisation_without_approval_expires(world):
    op, _ = world.ops.create(new_op(expires_at="2000-01-01T00:00:00.000000Z"), actor="service:gateway")
    drive(world, op, "VALIDATING", "AUTHORISED")
    world.rec.run_once()
    assert world.ops.get(op["operation_id"])["state_reason"] == "authorisation_past_expiry"


# ------------------------------------------------------------------------------------- fail closed and concurrency
def test_ledger_unavailable_stops_the_run_and_changes_nothing(world, monkeypatch):
    op, rec, _ = with_approval(world)
    world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")

    def down(**payload):
        raise GovernanceLedgerError("down")
    monkeypatch.setattr(world.env.recorder, "monitor", down)
    report = world.rec.run_once()
    assert report.stopped == "ledger_unavailable" and report.changed == [] and state(world, op) == "PENDING_APPROVAL"


def test_two_reconcilers_change_each_operation_exactly_once(world):
    ops = []
    for _ in range(4):
        op, rec, _ = with_approval(world)
        world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")
        ops.append(op)
    barrier, reports = threading.Barrier(2), []

    def go():
        barrier.wait()
        reports.append(OperationReconciler(world.env.approvals, world.ops).run_once())
    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    changed = [c[0] for r in reports for c in r.changed]
    assert sorted(changed) == sorted(o["operation_id"] for o in ops)
    for o in ops:
        assert [e["to_state"] for e in world.ops.events(o["operation_id"])].count("APPROVED") == 1


def test_startup_pass_notes_a_ledger_failure_without_raising(world, monkeypatch):
    op, rec, _ = with_approval(world)
    world.env.approvals.approve(rec.request_id, TOKENS["admin"], "ok")
    monkeypatch.setattr(world.env.recorder, "monitor", lambda **p: (_ for _ in ()).throw(GovernanceLedgerError("down")))
    services = SimpleNamespace(approvals=world.env.approvals, operations=world.ops, notes={})
    _reconcile_operations(services)
    assert services.notes["operation_reconciler"] == "ledger_unavailable" and state(world, op) == "PENDING_APPROVAL"


# ------------------------------------------------------------------------------------- transition details
@pytest.mark.parametrize("details", [{"state_reason": "x"}, {"requested_by": "x"}, {"uncertain_kind": "made_up"},
                                     {"failure_code": "has spaces"}])
def test_transition_details_are_a_closed_set(world, details):
    op, _ = world.ops.create(new_op(), actor="service:gateway")
    with pytest.raises(InvalidOperation):
        world.ops.transition(op["operation_id"], to_state="VALIDATING", reason="r", actor="a", expected_state="PROPOSED",
                             expected_version=1, details=details)
    assert state(world, op) == "PROPOSED"


# ------------------------------------------------------------------------------------- recovery view (OD6-12)
@pytest.mark.parametrize("row,approval,expected", [
    ({"status": "awaiting_approval"}, {"status": "pending"}, "PENDING_APPROVAL"),
    ({"status": "awaiting_approval"}, {"status": "approved"}, "APPROVED"),
    ({"status": "resuming"}, None, "EXECUTING"),
    ({"status": "executed"}, None, "SUCCEEDED"),
    ({"status": "recovery_uncertain"}, None, "UNCERTAIN"),
    ({"status": "recovery_failed"}, None, "FAILED"),
    ({"status": "recovery_verification_failed"}, None, "FAILED"),
    ({"status": "governance_error", "execution_status": "succeeded_unrecorded", "verified_outcome": "verified"}, None, "UNCERTAIN"),
    ({"status": "governance_error", "execution_status": "executed", "verified_outcome": "verified"}, None, "UNCERTAIN"),
    ({"status": "governance_error", "execution_status": "not_run", "verified_outcome": "not_applicable"}, None, "FAILED"),
    ({"status": "rejected"}, None, "REJECTED"),
    ({"status": "recovery_blocked"}, None, "BLOCKED"),
    ({"status": "cancelled"}, None, "CANCELLED"),
    ({"status": "expired"}, None, "EXPIRED"),
    ({"status": "something_new"}, None, "UNCERTAIN"),
])
def test_recovery_view_never_shows_better_than_stored(row, approval, expected):
    assert operation_state_for_recovery(row, approval)["state"] == expected


def test_recovery_view_route(api):
    e = api()
    incident = e.new_incident()
    rec = e.store.create_recovery(incident_id=incident["incident_id"], investigation_id=None, action_type="rerun_pipeline",
                                  parameters={}, requested_by="operator.user")
    e.store.record_recovery_outcome(rec["recovery_id"], status="recovery_uncertain", execution_status="uncertain", verified_outcome="unknown")
    r = e.get(f"/operations/recoveries/{rec['recovery_id']}", "reader")
    assert r.status_code == 200 and r.json()["state"] == "UNCERTAIN" and r.json()["stored_status"] == "recovery_uncertain"
    assert e.get("/operations/recoveries/rec-missing", "reader").status_code == 404
    assert e.get(f"/operations/recoveries/{rec['recovery_id']}", "authority").status_code == 403
    with sqlite3.connect(str(e.ops_path)) as c:  # nothing was written for the view
        assert c.execute("SELECT count(*) FROM operations").fetchone()[0] == 0
