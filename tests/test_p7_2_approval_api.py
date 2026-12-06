"""Milestone 7.2: approval queue and detail, v2 decisions without execution, cancellation, operation routes,
permissions (OD6-03), masking (OD6-05), Idempotency-Key (migration 4) and the atomic v2 decision. Temporary stores only."""

import sqlite3
from datetime import timedelta

import pytest

from app.api.v1.permissions import API_PERMISSIONS
from app.governance.ledger import GovernanceLedgerError
from app.persistence import OperationsDatabase
from app.persistence.idempotency import IdempotencyStore
from app.persistence.operations import OperationRecordStore
from app.recovery import ApprovalDenied, validate_action
from tests.api_support import api  # noqa: F401  (fixture)
from tests.recovery_support import fresh_evidence, kinds
from tests.test_p7_digest_v2 import ACT, POLICY, binding_for, digest
from tests.test_p7_operation_record import new_op

KEY = "key-0123456789abcdef"


def stack(api):
    e = api()
    db = OperationsDatabase(e.ops_path)
    e.services.operations = OperationRecordStore(db)
    e.services.idempotency = IdempotencyStore(db, clock=e.env.clock)
    return e


def v2_operation(e, *, requester="agent:dataops", requester_kind="agent", on_behalf_of="operator.user"):
    ops = e.services.operations
    op, _ = ops.create(new_op(requested_by=requester, requester_kind=requester_kind, on_behalf_of=on_behalf_of),
                       actor="service:gateway")
    for state in ("VALIDATING", "PENDING_APPROVAL"):
        op = ops.transition(op["operation_id"], to_state=state, reason="test_step", actor="service:gateway",
                            expected_state=op["state"], expected_version=op["version"])
    meta = fresh_evidence(("E1",))
    binding = binding_for(e.env, meta, operation_id=op["operation_id"],
                          requester={"subject": requester, "kind": requester_kind, "on_behalf_of": on_behalf_of})
    rec = e.env.approvals.create_request_v2(binding=binding, incident_id="INV-1", action=ACT, reason="why",
                                            governance_state="active", evidence_meta=meta)
    ops.attach_approval(op["operation_id"], approval_request_id=rec.request_id, digest_version=2, expected_version=op["version"])
    return rec, binding, op["operation_id"]


def v1_request(e):
    return e.env.approvals.create_request(incident_id="INV-1", action=validate_action("rerun_pipeline", {"pipeline_id": "order_validation"}),
                                          evidence_refs=("E1",), reason="v1", governance_state="active", report_status="issue_identified")


def decide(e, rid, decision="approve", role="approver", key=KEY, reason="checked"):
    headers = {"Idempotency-Key": key} if key else {}
    return e.post(f"/approvals/{rid}/decision", role, json={"decision": decision, "reason": reason}, headers=headers)


# ------------------------------------------------------------------------------------------- permissions (OD6-03)
def test_new_permissions_are_assigned_exactly_as_approved():
    holders = lambda perm: {role for role, perms in API_PERMISSIONS.items() if perm in perms}
    assert holders("approval:list") == {"recovery_approver", "recovery_admin", "viewer", "api_reader"}
    assert holders("approval:cancel") == {"recovery_approver", "recovery_admin"}
    assert holders("operation:read") == {"api_reader", "viewer", "investigator", "operator", "recovery_approver", "recovery_admin"}
    assert holders("operation:propose") == set() and holders("recovery:reconcile") == set()
    assert API_PERMISSIONS["governance_authority"] == frozenset()


# ------------------------------------------------------------------------------------------- queue (E05)
def test_queue_shows_v1_and_v2_with_full_values_to_approvers(api):
    e = stack(api)
    v2, _, op_id = v2_operation(e)
    v1 = v1_request(e)
    r = e.get("/approvals", "admin")
    assert r.status_code == 200
    body = r.json()
    items = {i["request_id"]: i for i in body["items"]}
    assert body["total"] == 2 and set(items) == {v1.request_id, v2.request_id}
    assert items[v2.request_id]["digest_version"] == 2 and items[v2.request_id]["operation_id"] == op_id
    assert items[v2.request_id]["risk_class"] == "HIGH" and items[v2.request_id]["policy_set_version"] == POLICY[0]
    assert items[v2.request_id]["parameters"] == {"pipeline_id": "order_ingestion"} and not items[v2.request_id]["parameters_masked"]
    assert items[v1.request_id]["digest_version"] == 1 and items[v1.request_id]["risk_class"] is None


@pytest.mark.parametrize("role", ["viewer", "reader"])
def test_queue_masks_values_for_read_only_roles(api, role):
    e = stack(api)
    v2_operation(e)
    item = e.get("/approvals", role).json()["items"][0]
    assert item["parameters"] == {"pipeline_id": "***"} and item["parameters_masked"]
    assert item["action_type"] == "rerun_pipeline" and item["risk_class"] == "HIGH" and item["requested_by"] == "agent:dataops"


@pytest.mark.parametrize("role,status", [("investigator", 403), ("operator", 403), (None, 401)])
def test_queue_requires_the_list_permission(api, role, status):
    e = stack(api)
    assert e.get("/approvals", role).status_code == status


def test_queue_filters_paging_and_derived_expiry(api):
    e = stack(api)
    v2_operation(e)
    v2_operation(e)
    v1_request(e)
    assert e.get("/approvals?risk_class=HIGH", "admin").json()["total"] == 2
    assert e.get("/approvals?environment_id=sim-test", "admin").json()["total"] == 2
    assert e.get("/approvals?environment_id=other", "admin").json()["total"] == 0
    page = e.get("/approvals?limit=1&offset=1", "admin").json()
    assert page["total"] == 3 and len(page["items"]) == 1
    assert e.get("/approvals?risk_class=CRITICAL", "admin").status_code == 422
    e.env.clock.advance(minutes=31)
    assert {i["effective_status"] for i in e.get("/approvals", "admin").json()["items"]} == {"expired"}


# ------------------------------------------------------------------------------------------- detail (E04)
@pytest.mark.parametrize("role,masked", [("admin", False), ("viewer", True)])
def test_operation_approval_detail(api, role, masked):
    e = stack(api)
    rec, _, op_id = v2_operation(e)
    r = e.get(f"/operations/{op_id}/approval", role)
    assert r.status_code == 200 and r.json()["request_id"] == rec.request_id and r.json()["parameters_masked"] is masked


# ------------------------------------------------------------------------------------------- decision (E07, v2)
def test_v2_approval_records_the_decision_and_executes_nothing(api):
    e = stack(api)
    rec, _, op_id = v2_operation(e)
    r = decide(e, rec.request_id)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["executed"] is False and body["approval"]["status"] == "approved" and body["operation"]["state"] == "APPROVED"
    assert e.env.executor.count == 0 and e.env.store.get(rec.request_id).status == "approved"
    assert e.env.store.get_binding_v2(rec.request_id).seal_v2
    assert e.env.approvals.check(rec.request_id).state == "approved_valid"
    assert [ev["to_state"] for ev in e.services.operations.events(op_id)][-1] == "APPROVED"


def test_v2_rejection_moves_the_operation_to_rejected(api):
    e = stack(api)
    rec, _, op_id = v2_operation(e)
    r = decide(e, rec.request_id, "reject")
    assert r.status_code == 200 and r.json()["operation"]["state"] == "REJECTED" and r.json()["approval"]["status"] == "rejected"


@pytest.mark.parametrize("requester,kind,behalf,reason", [
    ("admin.user", "human", None, "requester_cannot_approve"),
    ("agent:dataops", "agent", "admin.user", "instructing_person_cannot_approve"),
])
def test_self_approval_is_refused_by_the_api(api, requester, kind, behalf, reason):
    e = stack(api)
    rec, _, op_id = v2_operation(e, requester=requester, requester_kind=kind, on_behalf_of=behalf)
    r = decide(e, rec.request_id, role="admin")
    assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == reason
    assert e.services.operations.get(op_id)["state"] == "PENDING_APPROVAL" and e.env.store.get(rec.request_id).status == "pending"


def test_a_role_without_the_decide_permission_cannot_reach_the_decision(api):
    e = stack(api)
    rec, _, _ = v2_operation(e)
    assert decide(e, rec.request_id, role="viewer").status_code == 403


def test_an_expired_v2_approval_cannot_be_decided(api):
    e = stack(api)
    rec, _, op_id = v2_operation(e)
    e.env.clock.advance(minutes=31)
    r = decide(e, rec.request_id)
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "expired"
    assert e.services.operations.get(op_id)["state"] == "PENDING_APPROVAL"


# ------------------------------------------------------------------------------------------- Idempotency-Key
def test_v2_decision_needs_a_valid_idempotency_key(api):
    e = stack(api)
    rec, _, _ = v2_operation(e)
    assert decide(e, rec.request_id, key=None).json()["error"]["code"] == "idempotency_key_required"
    assert decide(e, rec.request_id, key="short").json()["error"]["code"] == "invalid_idempotency_key"
    assert e.env.store.get(rec.request_id).status == "pending"


def test_replay_returns_the_stored_response_and_a_changed_body_conflicts(api):
    e = stack(api)
    rec, _, _ = v2_operation(e)
    first = decide(e, rec.request_id)
    again = decide(e, rec.request_id)
    assert again.status_code == 200 and again.json() == first.json() and again.headers.get("Idempotent-Replay") == "true"
    conflict = decide(e, rec.request_id, "reject")
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_conflict"
    other_key = decide(e, rec.request_id, key="another-key-0123456789")
    assert other_key.status_code == 409 and other_key.json()["error"]["details"]["reason"] == "not_pending"


def test_idempotency_store_keeps_a_live_key_and_replaces_only_an_expired_one(tmp_path):
    from tests.recovery_support import Clock
    clock = Clock()
    db = OperationsDatabase(tmp_path / "ops.sqlite3")
    db.migrate()
    store = IdempotencyStore(db, clock=clock)
    store.save("u", "r", KEY, "d1", 200, {"a": 1})
    store.save("u", "r", KEY, "d2", 200, {"a": 2})  # live: not overwritten
    assert store.lookup("u", "r", KEY).body == {"a": 1}
    clock.advance(hours=49)
    assert store.lookup("u", "r", KEY) is None
    store.save("u", "r", KEY, "d3", 200, {"a": 3})
    assert store.lookup("u", "r", KEY).body == {"a": 3}


# ------------------------------------------------------------------------------------------- v1 unchanged (D14)
def test_v1_decision_route_behaves_as_before_and_needs_no_key(api):
    e = stack(api)
    rec = v1_request(e)
    r = e.post(f"/approvals/{rec.request_id}/decision", "approver", json={"decision": "approve", "reason": "ok"})
    assert r.status_code == 200 and set(r.json()) == {"approval", "recovery"} and r.json()["approval"]["status"] == "approved"


# ------------------------------------------------------------------------------------------- cancel (E08, E09)
def test_cancel_a_pending_v2_approval_cancels_its_operation(api):
    e = stack(api)
    rec, _, op_id = v2_operation(e)
    r = e.post(f"/approvals/{rec.request_id}/cancel", "approver", json={"reason": "no longer needed"}, headers={"Idempotency-Key": KEY})
    assert r.status_code == 200, r.text
    assert r.json()["approval"]["status"] == "cancelled" and r.json()["operation"]["state"] == "CANCELLED"
    assert "approval_cancelled" in kinds(e.env)


def test_cancel_rules(api):
    e = stack(api)
    rec, binding, op_id = v2_operation(e)
    v1 = v1_request(e)
    h = {"Idempotency-Key": KEY}
    assert e.post(f"/approvals/{rec.request_id}/cancel", "viewer", json={}, headers=h).status_code == 403
    r = e.post(f"/approvals/{v1.request_id}/cancel", "admin", json={}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "not_available_for_v1"
    decide(e, rec.request_id)
    e.env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=digest(binding), operation_id=op_id, active_policy=POLICY)
    r = e.post(f"/approvals/{rec.request_id}/cancel", "admin", json={}, headers={"Idempotency-Key": "k-after-consume-0001"})
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "not_cancellable"


def test_cancel_an_operation_without_an_approval_is_recorded_first(api):
    e = stack(api)
    op, _ = e.services.operations.create(new_op(), actor="service:gateway")
    r = e.post(f"/operations/{op['operation_id']}/cancel", "admin", json={"reason": "x"}, headers={"Idempotency-Key": KEY})
    assert r.status_code == 200 and r.json()["operation"]["state"] == "CANCELLED" and r.json()["approval"] is None
    assert "operation_cancelled" in kinds(e.env)
    again = e.post(f"/operations/{op['operation_id']}/cancel", "admin", json={"reason": "x"}, headers={"Idempotency-Key": "k-second-time-0001"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "invalid_state"


def test_cancel_operation_is_refused_when_the_ledger_cannot_record_it(api, monkeypatch):
    e = stack(api)
    op, _ = e.services.operations.create(new_op(), actor="service:gateway")

    def failing(**payload):
        raise GovernanceLedgerError("down")
    monkeypatch.setattr(e.env.recorder, "monitor", failing)
    r = e.post(f"/operations/{op['operation_id']}/cancel", "admin", json={}, headers={"Idempotency-Key": KEY})
    assert r.status_code == 503 and r.json()["error"]["code"] == "ledger_unavailable"
    assert e.services.operations.get(op["operation_id"])["state"] == "PROPOSED"


# ------------------------------------------------------------------------------------------- operations (E02, E03)
def test_operation_routes(api):
    e = stack(api)
    _, _, op_id = v2_operation(e)
    one = e.get(f"/operations/{op_id}", "reader")
    assert one.status_code == 200 and one.json()["state"] == "PENDING_APPROVAL" and one.json()["parameters_masked"]
    assert one.json()["approval_status"] == "pending"
    assert e.get(f"/operations/{op_id}", "admin").json()["parameters"] == {"pipeline_id": "order_ingestion"}
    listed = e.get("/operations?state=PENDING_APPROVAL", "investigator").json()
    assert listed["total"] == 1 and listed["items"][0]["operation_id"] == op_id
    assert e.get("/operations/op-" + "0" * 32, "reader").status_code == 404
    assert e.get("/operations/not-an-id", "reader").status_code == 422
    assert e.get("/operations", "authority").status_code == 403


def test_operation_routes_report_unavailable_without_a_store(api):
    e = api()
    assert e.get("/operations", "reader").status_code == 503


# ------------------------------------------------------------------------------------------- atomic v2 decision
def test_the_v2_seal_and_status_are_written_together_or_not_at_all(api):
    e = stack(api)
    rec, _, _ = v2_operation(e)
    with sqlite3.connect(str(e.env.db_path)) as c:  # make the SECOND write of the decision fail
        c.execute("CREATE TRIGGER fail_seal BEFORE UPDATE OF seal_v2 ON approval_bindings_v2 BEGIN SELECT RAISE(ABORT, 'boom'); END")
    with pytest.raises(sqlite3.IntegrityError):
        e.env.approvals.approve(rec.request_id, "test-approver-token-0123456789ab", "x")
    after = e.env.store.get(rec.request_id)
    assert after.status == "pending" and after.seal is None and after.decided_by is None
    assert e.env.store.get_binding_v2(rec.request_id).seal_v2 is None


def test_a_failed_ledger_record_reverts_the_v2_decision_atomically(api, monkeypatch):
    e = stack(api)
    rec, _, op_id = v2_operation(e)
    real = e.env.recorder.monitor

    def monitor(**payload):
        if payload.get("outcome") == "approval_granted":
            raise GovernanceLedgerError("down")
        return real(**payload)
    monkeypatch.setattr(e.env.recorder, "monitor", monitor)
    r = decide(e, rec.request_id)
    assert r.status_code == 503 and r.json()["error"]["details"]["reason"] == "ledger_error"
    after = e.env.store.get(rec.request_id)
    assert after.status == "pending" and after.seal is None and e.env.store.get_binding_v2(rec.request_id).seal_v2 is None
    assert e.services.operations.get(op_id)["state"] == "PENDING_APPROVAL"
    monkeypatch.setattr(e.env.recorder, "monitor", real)
    assert decide(e, rec.request_id, key="retry-key-0123456789").status_code == 200  # a later attempt can succeed


def test_a_presealed_request_cannot_be_approved_and_stays_pending(api):
    e = stack(api)
    rec, _, _ = v2_operation(e)
    with sqlite3.connect(str(e.env.db_path)) as c:
        c.execute("UPDATE approval_bindings_v2 SET seal_v2 = 'x', seal_kid = 'k' WHERE request_id = ?", (rec.request_id,))
    with pytest.raises(ApprovalDenied) as err:
        e.env.approvals.approve(rec.request_id, "test-approver-token-0123456789ab", "x")
    assert err.value.code == "not_pending" and e.env.store.get(rec.request_id).status == "pending"


def test_migration_4_creates_the_idempotency_table(tmp_path):
    db = OperationsDatabase(tmp_path / "o.sqlite3")
    assert db.migrate() >= 4
    with sqlite3.connect(str(db.path)) as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(api_idempotency_keys)")]
    assert cols == ["caller", "route", "idempotency_key", "request_digest", "status_code", "response_json", "created_at"]
