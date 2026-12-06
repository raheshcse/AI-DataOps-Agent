"""Milestone 7.1 C: the operation record (Phase 6 document 4) in the OperationsStore database (decision OD6-01: approvals
stay in their own store). Migration 2, the trigger-safe migration splitter, creation, retrieval, idempotency, and the
three layers that keep every state change inside the 27 permitted transitions."""

import sqlite3
from collections import deque
from itertools import count

import pytest

import app.persistence.database as dbmod
from app.operations.model import InvalidOperation, NewOperation
from app.operations.states import STATES, TERMINAL_STATES, TRANSITIONS, InvalidTransition, transition_allowed
from app.persistence import OperationsDatabase, OperationsStore, StoreError
from app.persistence.operations import OperationRecordStore, StaleOperation, TargetBusy

_n = count(1)


def new_op(**over):
    i = next(_n)
    fields = dict(kind="recovery_action", action_type="rerun_pipeline", proposal_digest="a" * 64, evidence_refs=("E2", "E1"),
                  evidence_set_digest="evd-" + "b" * 40, report_status="issue_identified", requested_by="agent:dataops",
                  requester_kind="agent", on_behalf_of="operator.user", environment_id="sim-test",
                  environment_class="non_production_approved", target={"database": f"db{i}_test"}, risk_class="HIGH",
                  risk_rule="R2", risk_policy_version="risk-policy-v1", policy_set_version="PSET-000001",
                  policy_set_digest="c" * 64, idempotency_key="idem-" + f"{i:040x}", parameters={"pipeline_id": "order_ingestion"})
    fields.update(over)
    return NewOperation(**fields)


@pytest.fixture
def db(tmp_path):
    database = OperationsDatabase(tmp_path / "ops.sqlite3")
    database.migrate()
    return database


@pytest.fixture
def store(db):
    return OperationRecordStore(db)


def raw(db):
    conn = sqlite3.connect(str(db.path))
    conn.row_factory = sqlite3.Row
    return conn


# ----------------------------------------------------------------------------------------------- migration
def test_migration_2_creates_the_tables_and_seeds_exactly_the_permitted_transitions(db):
    assert db.schema_version() == dbmod.LATEST_VERSION >= 3  # migration 3 (CF7-04) adds the protective triggers
    with raw(db) as c:
        rows = {(r["from_state"], r["to_state"], r["rule_id"]) for r in c.execute("SELECT * FROM operation_allowed_transitions")}
    assert rows == set(TRANSITIONS) and len(rows) == 27
    assert db.migrate() == dbmod.LATEST_VERSION  # idempotent


def test_upgrade_from_version_1_keeps_existing_records(tmp_path, monkeypatch):
    path = tmp_path / "ops.sqlite3"
    monkeypatch.setattr(dbmod, "MIGRATIONS", [(1, dbmod._MIGRATION_1)])
    monkeypatch.setattr(dbmod, "LATEST_VERSION", 1)
    old = OperationsDatabase(path)
    assert old.migrate() == 1
    incident, _ = OperationsStore(old).create_incident(title="t", description="d", incident_type="pipeline_failure",
                                                       severity="high", external_ref=None, idempotency_key=None, created_by="x")
    monkeypatch.undo()
    upgraded = OperationsDatabase(path)
    assert upgraded.migrate() == dbmod.LATEST_VERSION
    assert OperationsStore(upgraded).get_incident(incident["incident_id"])["title"] == "t"
    record, created = OperationRecordStore(upgraded).create(new_op(incident_id=incident["incident_id"]), actor="service:gateway")
    assert created and record["incident_id"] == incident["incident_id"]


def test_splitter_is_unchanged_for_plain_scripts_and_keeps_trigger_bodies_whole():
    plain = "CREATE TABLE a (x INTEGER);\n\n CREATE TABLE b (y TEXT); ;"
    assert dbmod._split(plain) == [s.strip() for s in plain.split(";") if s.strip()]
    assert dbmod._split(dbmod._MIGRATION_1) == [s.strip() for s in dbmod._MIGRATION_1.split(";") if s.strip()]
    script = "CREATE TABLE t (x);\nCREATE TRIGGER g BEFORE DELETE ON t BEGIN SELECT RAISE(ABORT, 'no'); SELECT 1; END;\nCREATE TABLE u (y);"
    parts = dbmod._split(script)
    assert len(parts) == 3 and parts[1].startswith("CREATE TRIGGER g") and parts[1].endswith("END")


def test_an_unterminated_trigger_fails_the_migration_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "MIGRATIONS", [(1, "CREATE TABLE t (x); CREATE TRIGGER g BEFORE DELETE ON t BEGIN SELECT 1;")])
    monkeypatch.setattr(dbmod, "LATEST_VERSION", 1)
    database = OperationsDatabase(tmp_path / "bad.sqlite3")
    with pytest.raises(StoreError):
        database.migrate()
    assert database.schema_version() == 0


# ----------------------------------------------------------------------------------------- create and read
def test_create_and_retrieve(store):
    record, created = store.create(new_op(), actor="service:gateway")
    assert created and record["operation_id"].startswith("op-") and len(record["operation_id"]) == 35
    assert record["state"] == "PROPOSED" and record["version"] == 1 and record["evidence_refs"] == ["E1", "E2"]
    assert record["risk_class"] == "HIGH" and record["policy_set_version"] == "PSET-000001"
    assert record["on_behalf_of"] == "operator.user" and record["ledger_commit_state"] == "not_recorded"
    assert record["execution_status"] == "not_run" and record["verification_status"] == "not_run"
    assert store.get(record["operation_id"]) == record
    assert [e["to_state"] for e in store.events(record["operation_id"])] == ["PROPOSED"]
    assert store.list(state="PROPOSED") == [record]
    assert store.get("op-" + "0" * 32) is None and store.get("not-an-id") is None


def test_create_is_idempotent_while_an_operation_is_open(store):
    first, created = store.create(new_op(idempotency_key="idem-" + "e" * 40), actor="service:gateway")
    again, created_again = store.create(new_op(idempotency_key="idem-" + "e" * 40), actor="service:gateway")
    assert created and not created_again and again["operation_id"] == first["operation_id"]
    store.transition(first["operation_id"], to_state="CANCELLED", reason="withdrawn", actor="operator.user",
                     expected_state="PROPOSED", expected_version=1)
    third, created_third = store.create(new_op(idempotency_key="idem-" + "e" * 40), actor="service:gateway")
    assert created_third and third["operation_id"] != first["operation_id"]


@pytest.mark.parametrize("over,field", [
    ({"requested_by": "dataops"}, "requested_by"),                      # agent without prefix
    ({"requester_kind": "human", "requested_by": "agent:x"}, "requested_by"),  # person with a reserved prefix
    ({"on_behalf_of": "service:gateway"}, "on_behalf_of"),
    ({"idempotency_key": "whatever"}, "idempotency_key"),
    ({"risk_class": "low"}, "risk_class"),
    ({"environment_class": "prod"}, "environment_class"),
    ({"policy_set_version": "v2"}, "policy_set_version"),
    ({"kind": "sql"}, "kind"),
])
def test_invalid_input_is_refused(store, over, field):
    with pytest.raises(InvalidOperation) as err:
        store.create(new_op(**over), actor="service:gateway")
    assert err.value.field == field and store.list() == []


# ---------------------------------------------------------------------------------------------- transitions
def _path_to(target):
    queue, seen = deque([("PROPOSED", [])]), {"PROPOSED"}
    while queue:
        state, path = queue.popleft()
        if state == target:
            return path
        for a, b, _ in TRANSITIONS:
            if a == state and b not in seen:
                seen.add(b)
                queue.append((b, path + [b]))
    raise AssertionError(target)


def _drive(store, op, states):
    for s in states:
        op = store.transition(op["operation_id"], to_state=s, reason="test_step", actor="service:gateway",
                              expected_state=op["state"], expected_version=op["version"])
    return op


def test_every_state_is_reachable():
    assert all(_path_to(s) is not None for s in STATES)


@pytest.mark.parametrize("from_state", STATES)
def test_only_the_permitted_transitions_succeed_from_each_state(store, from_state):
    for to_state in STATES:
        op, _ = store.create(new_op(), actor="service:gateway")
        op = _drive(store, op, _path_to(from_state))
        if transition_allowed(from_state, to_state):
            after = _drive(store, op, [to_state])
            assert after["state"] == to_state and after["version"] == op["version"] + 1
            assert (after["completed_at"] is not None) == (to_state in TERMINAL_STATES)
        else:
            with pytest.raises(InvalidTransition):
                _drive(store, op, [to_state])
            assert store.get(op["operation_id"])["state"] == from_state


def test_events_record_every_transition_in_order(store):
    op, _ = store.create(new_op(), actor="service:gateway")
    _drive(store, op, ["VALIDATING", "PENDING_APPROVAL", "APPROVED"])
    assert [(e["from_state"], e["to_state"]) for e in store.events(op["operation_id"])] == [
        (None, "PROPOSED"), ("PROPOSED", "VALIDATING"), ("VALIDATING", "PENDING_APPROVAL"), ("PENDING_APPROVAL", "APPROVED")]


def test_a_stale_reader_changes_nothing(store):
    op, _ = store.create(new_op(), actor="service:gateway")
    _drive(store, op, ["VALIDATING"])
    with pytest.raises(StaleOperation):
        store.transition(op["operation_id"], to_state="CANCELLED", reason="late", actor="operator.user",
                         expected_state="PROPOSED", expected_version=1)
    assert store.get(op["operation_id"])["state"] == "VALIDATING"


def test_one_in_flight_operation_per_target(store):
    a, _ = store.create(new_op(target={"database": "shared_test"}), actor="service:gateway")
    b, _ = store.create(new_op(target={"database": "shared_test"}), actor="service:gateway")
    path = ["VALIDATING", "AUTHORISED"]
    a, b = _drive(store, a, path), _drive(store, b, path)
    _drive(store, a, ["EXECUTING"])
    with pytest.raises(TargetBusy):
        _drive(store, b, ["EXECUTING"])
    assert store.get(b["operation_id"])["state"] == "AUTHORISED"


def test_uncertain_stays_open_and_blocks_a_duplicate(store):
    key = "idem-" + "f" * 40
    op, _ = store.create(new_op(idempotency_key=key), actor="service:gateway")
    _drive(store, op, ["VALIDATING", "AUTHORISED", "EXECUTING", "UNCERTAIN"])
    again, created = store.create(new_op(idempotency_key=key), actor="service:gateway")
    assert not created and again["operation_id"] == op["operation_id"] and again["state"] == "UNCERTAIN"


def test_approval_is_associated_once(store):
    op, _ = store.create(new_op(), actor="service:gateway")
    linked = store.attach_approval(op["operation_id"], approval_request_id="apr-" + "1" * 32, digest_version=2, expected_version=1)
    assert linked["approval_request_id"] == "apr-" + "1" * 32 and linked["approval_digest_version"] == 2
    with pytest.raises(StaleOperation):
        store.attach_approval(op["operation_id"], approval_request_id="apr-" + "2" * 32, digest_version=2, expected_version=2)


# --------------------------------------------------------------------------- database layer, independent of code
@pytest.mark.parametrize("sql,args", [
    ("UPDATE operations SET state = 'SUCCEEDED', version = version + 1 WHERE operation_id = ?", None),   # not permitted
    ("UPDATE operations SET state = 'VALIDATING' WHERE operation_id = ?", None),                       # no version bump
    ("UPDATE operations SET requested_by = 'admin.user', version = version + 1 WHERE operation_id = ?", None),
    ("UPDATE operations SET idempotency_key = 'idem-x', version = version + 1 WHERE operation_id = ?", None),
    ("UPDATE operation_events SET to_state = 'SUCCEEDED' WHERE operation_id = ?", None),
])
def test_triggers_refuse_direct_changes(store, db, sql, args):
    op, _ = store.create(new_op(), actor="service:gateway")
    with raw(db) as c, pytest.raises(sqlite3.IntegrityError):
        c.execute(sql, (op["operation_id"],))
    assert store.get(op["operation_id"]) == op


def test_an_operation_cannot_be_removed_while_its_history_exists(store, db):
    """Refused by the foreign key from operation_events and, since migration 3, by a protective trigger."""
    op, _ = store.create(new_op(), actor="service:gateway")
    conn = db.connect()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM operations WHERE operation_id = ?", (op["operation_id"],))
    finally:
        conn.close()
    assert store.get(op["operation_id"]) == op


def test_triggers_refuse_leaving_a_terminal_state(store, db):
    op, _ = store.create(new_op(), actor="service:gateway")
    op = _drive(store, op, ["CANCELLED"])
    with raw(db) as c, pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE operations SET state = 'PROPOSED', version = version + 1 WHERE operation_id = ?", (op["operation_id"],))


def test_triggers_refuse_creation_in_another_state_and_changes_to_the_transition_table(db):
    with raw(db) as c:
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO operation_allowed_transitions VALUES ('BLOCKED','EXECUTING','x')")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE operation_allowed_transitions SET to_state = 'EXECUTING'")
        cols = "operation_id, kind, action_type, state, state_reason, proposal_digest, evidence_set_digest, report_status, " \
               "requested_by, requester_kind, environment_id, environment_class, target_json, risk_class, risk_rule, " \
               "risk_policy_version, policy_set_version, policy_set_digest, idempotency_key, created_at, updated_at"
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(f"INSERT INTO operations ({cols}) VALUES ('op-{'9' * 32}', 'recovery_action', 'x', 'APPROVED', 'r', 'd', "
                      "'e', 's', 'u', 'human', 'env', 'unknown', '{}', 'HIGH', 'r', 'v', 'PSET-000001', 'd', 'k', 't', 't')")
