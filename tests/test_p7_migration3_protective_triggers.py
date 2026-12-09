"""CF7-04 option A (owner-approved): migration 3 adds protective triggers that refuse row removal from the three operation
tables, whatever the connection's foreign-key setting; and the persistence static test accepts exactly that trigger form
while still rejecting every other destructive statement. Temporary databases only."""

import sqlite3

import pytest

import app.persistence.database as dbmod
import tests.test_api_persistence as static_test
from app.persistence import OperationsDatabase, StoreError
from app.persistence.operations import OperationRecordStore
from tests.test_p7_operation_record import new_op

TRIGGERS = {
    "trg_operations_no_delete": ("operations", "operations_are_not_deleted"),
    "trg_operation_events_no_delete": ("operation_events", "operation_events_are_append_only"),
    "trg_transitions_no_delete": ("operation_allowed_transitions", "transition_table_is_fixed"),
}


@pytest.fixture
def db(tmp_path):
    database = OperationsDatabase(tmp_path / "ops.sqlite3")
    database.migrate()
    return database


@pytest.fixture
def op(db):
    record, _ = OperationRecordStore(db).create(new_op(), actor="service:gateway")
    return record["operation_id"]


def plain(db):
    """A plain sqlite3 connection: foreign keys are OFF (SQLite's default)."""
    conn = sqlite3.connect(str(db.path))
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 0
    return conn


def counts(db):
    with sqlite3.connect(str(db.path)) as c:
        return tuple(c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                     for t in ("operations", "operation_events", "operation_allowed_transitions"))


def trigger_names(db):
    with sqlite3.connect(str(db.path)) as c:
        return sorted(r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'"))


# ------------------------------------------------------------------------------------------------ the triggers
def test_migration_3_defines_exactly_the_three_protective_triggers(db):
    with sqlite3.connect(str(db.path)) as c:
        rows = {name: (table, sql) for name, table, sql in
                c.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type='trigger' AND name LIKE '%no_delete' "
                          "AND tbl_name IN ('operations', 'operation_events', 'operation_allowed_transitions')")}  # migration 5 adds its own (tested in test_p7_7)
    assert set(rows) == set(TRIGGERS)
    for name, (table, code) in TRIGGERS.items():
        assert rows[name][0] == table and f"RAISE(ABORT, '{code}')" in rows[name][1] and "BEFORE DELETE" in rows[name][1]


@pytest.mark.parametrize("connection", ["store", "plain_foreign_keys_off"])
@pytest.mark.parametrize("table,where,code", [
    ("operations", "operation_id = ?", "operations_are_not_deleted"),
    ("operation_events", "operation_id = ?", "operation_events_are_append_only"),
    ("operation_allowed_transitions", "? <> ''", "transition_table_is_fixed"),
])
def test_each_protected_table_refuses_deletion(db, op, connection, table, where, code):
    before = counts(db)
    conn = db.connect() if connection == "store" else plain(db)
    try:
        with pytest.raises(sqlite3.IntegrityError, match=code):
            conn.execute(f"DELETE FROM {table} WHERE {where}", (op,))
    finally:
        conn.close()
    assert counts(db) == before


def test_store_connection_has_foreign_keys_on_and_is_still_refused(db, op):
    conn = db.connect()
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError, match="operations_are_not_deleted"):
            conn.execute("DELETE FROM operations WHERE operation_id = ?", (op,))
    finally:
        conn.close()


@pytest.mark.parametrize("connection", ["store", "plain_foreign_keys_off"])
def test_deleting_history_before_its_operation_is_refused(db, op, connection):
    before = counts(db)
    conn = db.connect() if connection == "store" else plain(db)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="operation_events_are_append_only"):
            conn.execute("DELETE FROM operation_events WHERE operation_id = ?", (op,))
        with pytest.raises(sqlite3.IntegrityError, match="operations_are_not_deleted"):
            conn.execute("DELETE FROM operations WHERE operation_id = ?", (op,))
    finally:
        conn.close()
    assert counts(db) == before


def test_deleting_transition_rules_is_refused_one_or_all(db):
    conn = plain(db)
    try:
        for sql in ("DELETE FROM operation_allowed_transitions WHERE from_state = 'APPROVED' AND to_state = 'EXECUTING'",
                    "DELETE FROM operation_allowed_transitions"):
            with pytest.raises(sqlite3.IntegrityError, match="transition_table_is_fixed"):
                conn.execute(sql)
    finally:
        conn.close()
    assert counts(db)[2] == 27


# ------------------------------------------------------------------------------------------------ migration
def test_migration_3_applies_to_a_fresh_database(tmp_path):
    database = OperationsDatabase(tmp_path / "fresh.sqlite3")
    assert database.schema_version() == 0
    assert database.migrate() == dbmod.LATEST_VERSION == database.schema_version() >= 3
    assert set(TRIGGERS) <= set(trigger_names(database))


def test_migration_3_upgrades_a_version_2_database_and_keeps_its_data(tmp_path, monkeypatch):
    path = tmp_path / "v2.sqlite3"
    monkeypatch.setattr(dbmod, "MIGRATIONS", dbmod.MIGRATIONS[:2])
    monkeypatch.setattr(dbmod, "LATEST_VERSION", 2)
    v2 = OperationsDatabase(path)
    assert v2.migrate() == 2
    record, _ = OperationRecordStore(v2).create(new_op(), actor="service:gateway")
    assert not set(TRIGGERS) & set(trigger_names(v2))
    before = counts(v2)
    monkeypatch.undo()
    upgraded = OperationsDatabase(path)
    assert upgraded.migrate() == dbmod.LATEST_VERSION == upgraded.schema_version() >= 3
    assert counts(upgraded) == before
    assert OperationRecordStore(upgraded).get(record["operation_id"])["state"] == "PROPOSED"
    assert set(TRIGGERS) <= set(trigger_names(upgraded))


def test_rerunning_migrations_creates_no_duplicates_and_keeps_the_schema_intact(db):
    names_before = trigger_names(db)
    with sqlite3.connect(str(db.path)) as c:
        schema_before = sorted(c.execute("SELECT type, name, sql FROM sqlite_master").fetchall(), key=str)
    for _ in range(3):
        assert db.migrate() == dbmod.LATEST_VERSION
    with sqlite3.connect(str(db.path)) as c:
        schema_after = sorted(c.execute("SELECT type, name, sql FROM sqlite_master").fetchall(), key=str)
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, dbmod.LATEST_VERSION + 1))
    assert trigger_names(db) == names_before and len(names_before) == len(set(names_before))
    assert schema_after == schema_before


def test_a_failing_migration_3_rolls_back_completely(tmp_path, monkeypatch):
    """A version-2 database that already has a trigger of one of the names makes migration 3 fail part-way. Nothing of
    migration 3 may remain and the version must stay at 2."""
    path = tmp_path / "v2.sqlite3"
    monkeypatch.setattr(dbmod, "MIGRATIONS", dbmod.MIGRATIONS[:2])
    monkeypatch.setattr(dbmod, "LATEST_VERSION", 2)
    OperationsDatabase(path).migrate()
    monkeypatch.undo()
    with sqlite3.connect(str(path)) as c:  # occupies the THIRD trigger's name, so the first two are created, then it fails
        c.execute("CREATE TRIGGER trg_transitions_no_delete BEFORE UPDATE ON operation_allowed_transitions "
                  "BEGIN SELECT RAISE(ABORT, 'pre_existing'); END")
    database = OperationsDatabase(path)
    with pytest.raises(StoreError):
        database.migrate()
    assert database.schema_version() == 2
    names = trigger_names(database)
    assert "trg_operations_no_delete" not in names and "trg_operation_events_no_delete" not in names


# ------------------------------------------------------------------------------------------------ static test
def _run_static_test_on(tmp_path, monkeypatch, source: str) -> None:
    pkg = tmp_path / "app" / "persistence"
    pkg.mkdir(parents=True)
    (pkg / "module.py").write_text(source, encoding="utf-8")
    monkeypatch.setattr(static_test, "ROOT", tmp_path)
    static_test.test_the_persistence_layer_cannot_reach_sql_server_or_destroy_data()


def test_the_static_test_accepts_the_real_package_and_the_complete_protective_trigger(tmp_path, monkeypatch):
    static_test.test_the_persistence_layer_cannot_reach_sql_server_or_destroy_data()  # the real app/persistence
    _run_static_test_on(tmp_path, monkeypatch, 'S = """\nCREATE TRIGGER t1 BEFORE DELETE ON things\n'
                                               "BEGIN SELECT RAISE(ABORT, 'things_are_kept'); END;\n\"\"\"\n")


@pytest.mark.parametrize("sql", [
    "DELETE FROM operations",
    "DROP TABLE operations",
    "ALTER TABLE operations ADD COLUMN x",
    "CREATE TABLE x (y); DROP TABLE x",
    "UPDATE t SET a = 1; DELETE FROM t",
    "CREATE TRIGGER t1 BEFORE DELETE ON t BEGIN DELETE FROM other; END",
    "CREATE TRIGGER t1 BEFORE DELETE ON t BEGIN SELECT RAISE(ABORT, 'x'); DELETE FROM other; END",
    "CREATE TRIGGER t1 AFTER INSERT ON t BEGIN DELETE FROM other; END",
    "CREATE TRIGGER t1 BEFORE DELETE ON t BEGIN SELECT RAISE(ABORT, 'x'); END; DELETE FROM t",
    "CREATE TRIGGER t1 BEFORE DELETE ON t BEGIN SELECT RAISE(IGNORE); END",
    "CREATE TABLE x (y); TRUNCATE TABLE x",  # the scan covers SQL-led strings; a bare TRUNCATE-led string never was (pre-existing)
    "BEGIN; DELETE FROM t; COMMIT",
])
def test_the_static_test_still_rejects_destructive_sql(tmp_path, monkeypatch, sql):
    with pytest.raises(AssertionError):
        _run_static_test_on(tmp_path, monkeypatch, f"S = {sql!r}\n")
