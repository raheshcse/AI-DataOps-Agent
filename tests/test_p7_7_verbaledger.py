"""Milestone 7.7: the VerbaLedger port, the transactional outbox, duplicate-safe delivery, ledger-degraded mode, integrity
and evidence correlation. The JSONL hash-chained ledger is real (a temporary file); immudb is not used (not authorised)."""

import json
import sqlite3

import pytest

from app.gateway.ledger_service import RecoveryRefused, outbox_event
from app.governance.ledger_port import LedgerEvent, LedgerEventInvalid
from app.persistence.database import StoreError
from app.persistence.governance_store import OutboxEvent
from tests.gateway_support import fail_ledger_on, make_gateway_env, params
from tests.recovery_support import TOKENS


# ------------------------------------------------------------------------------------------ the port
@pytest.mark.parametrize("event,code", [
    (LedgerEvent("EV-99", "d1", "op-1"), "unknown_event_code"),
    (LedgerEvent("EV-01", "", "op-1"), "missing_decision_id"),
    (LedgerEvent("EV-01", "d1", None), "missing_operation_id"),
    (LedgerEvent("EV-01", "d1", "op-1", {"note": "free text with spaces"}), "field_value_not_a_code"),
    (LedgerEvent("EV-01", "d1", "op-1", {"outcome": "approved"}), "invalid_field_name"),
    (LedgerEvent("EV-01", "d1", "op-1", {"Bad-Key": "x"}), "invalid_field_name"),
    (LedgerEvent("EV-01", "d1", "op-1", {"row": {"email": "a@b"}}), "field_value_not_a_code"),
])
def test_an_event_without_required_ids_or_with_free_text_is_refused_before_writing(tmp_path, event, code):
    env = make_gateway_env(tmp_path)
    before = len(env.base.recorder._entries())
    with pytest.raises(LedgerEventInvalid) as err:
        env.port.commit(event)
    assert str(err.value) == code and len(env.base.recorder._entries()) == before


def test_commit_is_a_verified_write(tmp_path):
    env = make_gateway_env(tmp_path)
    receipt = env.port.commit(LedgerEvent("EV-01", "d1", "op-1", {"action_type": "apply_database_update"}))
    back = env.port.read_back(receipt)
    assert back["payload"]["event_id"] == receipt.event_id and env.port.find_event(receipt.event_id) == receipt


def test_a_silently_dropped_write_is_detected_by_read_back(tmp_path):
    from tests.recovery_support import DroppingStore
    env = make_gateway_env(tmp_path)
    env.base.recorder.ledger.store = DroppingStore(env.base.recorder.ledger.store)
    from app.governance.ledger import GovernanceLedgerError
    with pytest.raises(GovernanceLedgerError):
        env.port.commit(LedgerEvent("EV-01", "d1", "op-1"))


def test_a_tampered_chain_makes_evidence_unverifiable_and_blocks_authorisation(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.run(d.operation_id)
    path = env.base.ledger_path
    lines = path.read_text().splitlines()
    entry = json.loads(lines[3])
    entry["payload"]["drift_detected"] = True
    lines[3] = json.dumps(entry)
    path.write_text("\n".join(lines) + "\n")
    assert env.ledger.evidence_for(d.operation_id)["audit_status"] == "unverifiable"
    assert not env.ledger.healthy()
    decision = env.propose(params(keys=(3,), new={"status": "closed"}, before={"3": {"status": "active"}}))
    assert decision.outcome == "BLOCK"


# ------------------------------------------------------------------------------------------ the transactional outbox
def test_a_state_change_and_its_evidence_are_written_together_or_not_at_all(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.propose()
    op = env.op(d.operation_id)
    ev = outbox_event(LedgerEvent("EV-20", "d1", d.operation_id, {"reason": "x"}))
    env.outbox.add([ev])
    with pytest.raises(StoreError):  # the same event id again: the whole transaction is refused
        env.operations.transition(d.operation_id, to_state="CANCELLED", reason="test", actor="test",
                                  expected_state=op["state"], expected_version=op["version"], outbox=[ev])
    assert env.op(d.operation_id)["state"] == "PENDING_APPROVAL"


def test_the_outbox_drains_in_order_and_never_delivers_twice(tmp_path):
    env = make_gateway_env(tmp_path)
    events = [LedgerEvent("EV-20", "d1", "op-1", {"n": i}) for i in range(3)]
    env.outbox.add([outbox_event(e) for e in events])
    env.port.commit(events[1])  # an earlier attempt reached the ledger, but marking it delivered failed
    report = env.ledger.drain()
    assert (report.delivered, report.already_present, report.remaining) == (2, 1, 0)
    seen = [e.payload.get("event_id") for e in env.base.recorder._entries() if e.payload.get("event") == "EV-20"]
    assert sorted(seen) == sorted(e.event_id for e in events) and len(seen) == 3  # no duplicate record
    assert env.ledger.drain().delivered == 0


def test_delivery_stops_at_the_first_failure_and_counts_attempts(tmp_path):
    env = make_gateway_env(tmp_path)
    events = [LedgerEvent("EV-20", "d1", "op-1", {"n": i}) for i in range(3)]
    env.outbox.add([outbox_event(e) for e in events])
    store = fail_ledger_on(env, events={"EV-20"}, times=2)
    first = env.ledger.drain()
    assert first.failed == 1 and first.remaining == 3 and env.mode.is_degraded()
    second = env.ledger.drain()
    assert second.failed == 1 and second.remaining == 3
    row = env.outbox.pending()[0]
    assert row["attempts"] == 2 and row["last_error"] == "ledger_commit_failed"
    store.heal()
    assert env.ledger.drain().remaining == 0


def test_outbox_events_are_immutable_and_never_deleted(tmp_path):
    env = make_gateway_env(tmp_path)
    ev = outbox_event(LedgerEvent("EV-20", "d1", "op-1"))
    env.outbox.add([ev])
    with sqlite3.connect(str(env.database.path)) as c:
        for sql in ("UPDATE ledger_outbox SET payload_json = '{}'", "UPDATE ledger_outbox SET event_code = 'EV-19'"):
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(sql)
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("DELETE FROM ledger_outbox")
    env.ledger.drain()
    with sqlite3.connect(str(env.database.path)) as c, pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE ledger_outbox SET state = 'pending'")


def test_migration_5_defines_its_protective_triggers(tmp_path):
    env = make_gateway_env(tmp_path)
    with sqlite3.connect(str(env.database.path)) as c:
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"trg_grants_single_use", "trg_grants_fields_fixed", "trg_outbox_event_fixed", "trg_outbox_delivered_final",
            "trg_grants_no_delete", "trg_outbox_no_delete", "trg_ledger_mode_no_delete"} <= names
    assert env.database.schema_version() == 8      # Phase 9.3: migration 7 (cancel_requested_at) is the latest; migration 6 (diagnostic_runs) is unchanged


def test_an_outbox_event_holds_codes_only():
    with pytest.raises(StoreError):
        OutboxEvent("evt-" + "a" * 32, "free text decision", "EV-20", "x", {}).validate()


# ------------------------------------------------------------------------------------------ after an effect (CP-4)
def test_if_the_result_cannot_be_recorded_the_success_is_never_claimed(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    store = fail_ledger_on(env, events={"EV-18", "EV-19"})
    out = env.run(d.operation_id)
    op = env.op(d.operation_id)
    assert out.state == "UNCERTAIN" and op["uncertain_kind"] == "unrecorded_success"
    assert env.target.snapshot()["1"][0]["status"] == "active"  # the effect happened...
    assert out.audit_status == "incomplete_pending_outbox" and env.mode.is_degraded()  # ...and is not called audited
    # the ledger comes back: the evidence is delivered in order, but the operation still needs a person
    store.heal()
    report = env.ledger.drain()
    assert report.remaining == 0 and env.ledger.evidence_for(d.operation_id)["audit_status"] == "complete"
    assert env.op(d.operation_id)["state"] == "UNCERTAIN"


def test_an_execution_result_that_cannot_be_published_leaves_evidence_pending_not_lost(tmp_path):
    env = make_gateway_env(tmp_path, writer_mode="error_before_commit")
    d = env.approved_operation()
    fail_ledger_on(env, events={"EV-17", "EV-19"})
    out = env.run(d.operation_id)
    assert out.state == "FAILED" and out.audit_status == "incomplete_pending_outbox"
    codes = [r["event_code"] for r in env.outbox.for_operation(d.operation_id) if r["state"] == "pending"]
    assert codes == ["EV-17", "EV-19"]


# ------------------------------------------------------------------------------------------ degraded mode and recovery (EV-33)
def test_only_a_governance_authority_can_end_degraded_mode_and_only_when_clean(tmp_path):
    env = make_gateway_env(tmp_path)
    store = fail_ledger_on(env, events={"EV-04"})
    env.propose()
    assert env.mode.is_degraded()
    with pytest.raises(RecoveryRefused) as err:
        env.ledger.recover(TOKENS["admin"])
    assert err.value.code == "not_permitted"
    with pytest.raises(RecoveryRefused) as err:
        env.ledger.recover("not-a-token")
    assert err.value.code == "unauthenticated"
    store.events = {"EV-32"}                    # the ledger still cannot take the queued event
    with pytest.raises(RecoveryRefused) as err:
        env.ledger.recover(TOKENS["authority"])
    assert err.value.code == "outbox_not_drained" and env.mode.is_degraded()
    store.heal()
    result = env.ledger.recover(TOKENS["authority"])
    assert result["mode"] == "normal" and not env.mode.is_degraded() and env.outbox.counts()["pending"] == 0
    assert env.events()[-2:] == ["EV-32", "EV-33"]
    assert env.propose(params(keys=(2,))).outcome == "REQUIRE_APPROVAL"


def test_degraded_mode_survives_a_restart(tmp_path):
    env = make_gateway_env(tmp_path)
    env.ledger.enter_degraded("test")
    again = make_gateway_env(tmp_path, name="g")  # same files, new objects
    assert again.mode.is_degraded() and again.ledger.status()["mode"] == "degraded"


def test_recovery_is_refused_when_not_degraded(tmp_path):
    env = make_gateway_env(tmp_path)
    with pytest.raises(RecoveryRefused) as err:
        env.ledger.recover(TOKENS["authority"])
    assert err.value.code == "not_degraded"


# ------------------------------------------------------------------------------------------ correlation and retrieval
def test_every_stage_of_one_operation_is_correlated_and_retrievable(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    out = env.run(d.operation_id)
    evidence = env.ledger.evidence_for(d.operation_id)
    codes = [e["event"] for e in evidence["ledger_entries"] if e["event"]]
    assert codes == ["EV-01", "EV-03", "EV-04", "EV-05", "EV-08", "EV-14", "EV-15", "EV-16", "EV-17", "EV-18", "EV-19"]
    assert set(evidence["decision_ids"]) == {d.decision_id, out.decision_id}
    assert evidence["audit_status"] == "complete" and evidence["chain_verified"]
    # the approval service's own records carry the same operation and the proposal's decision id
    approval_entries = [e for e in env.base.recorder._entries() if e.payload.get("request_id") == d.approval_request_id]
    assert {e.payload.get("outcome") for e in approval_entries} >= {"approval_requested", "approval_granted"}
    assert any(e.decision_id == d.decision_id for e in approval_entries)
    sequence = [e["sequence"] for e in evidence["ledger_entries"]]
    assert sequence == sorted(sequence)


def test_status_reports_mode_chain_and_outbox(tmp_path):
    env = make_gateway_env(tmp_path)
    status = env.ledger.status()
    assert status["mode"] == "normal" and status["chain_verified"] and status["outbox"] == {"pending": 0, "delivered": 0}
    assert status["backend"] == "jsonl"
