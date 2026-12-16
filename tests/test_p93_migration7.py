"""Phase 9.3 follow-up: migration 6 is immutable again, migration 7 adds ``cancel_requested_at`` safely on every database, and the one DDL
statement is the only schema change the persistence safety test allows. Every test uses a disposable temporary database file."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.persistence import database as dbmod
from app.persistence import diagnostic_runs as dr
from app.persistence.database import LATEST_VERSION, MIGRATIONS, OperationsDatabase, StoreError
from app.persistence.diagnostic_runs import DiagnosticRunStore
from tests.delete_guard import APPROVED_DDL, violations

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "app" / "persistence").glob("*.py")}
DB_SRC = SOURCES["database.py"]
DDL_LINE = 'ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT'

# sha256 of every released migration script: none of them may ever change.
PINNED = {1: "383dcb861e20113b", 2: "1db1f759d2142084", 3: "6fdf5e7b99246ba6", 4: "bb0b3ea2c64cb27e", 5: "5a83eecf5508f7c2", 6: "14c84d43768bd7a7"}
MIGRATION_7_SHA = "e3339c71a90837e1"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ----------------------------------------------------------------------------------------------------- history is immutable
def test_released_migrations_are_byte_identical_and_migration_7_is_the_single_reviewed_statement():
    assert {v: sha(s) for v, s in MIGRATIONS if v <= 6} == PINNED
    assert [v for v, _ in MIGRATIONS] == [1, 2, 3, 4, 5, 6, 7, 8] and LATEST_VERSION == 8
    seven = dict(MIGRATIONS)[7]
    assert seven == DDL_LINE == APPROVED_DDL and sha(seven) == MIGRATION_7_SHA
    assert "cancel_requested_at" not in dict(MIGRATIONS)[6]                      # migration 6 does not mention the column


def at_version(path: Path, version: int, monkeypatch, scripts: dict[int, str] | None = None) -> OperationsDatabase:
    """A database that has applied exactly migrations 1..version (optionally with a substituted script for one of them)."""
    with monkeypatch.context() as m:
        chosen = [(v, (scripts or {}).get(v, s)) for v, s in MIGRATIONS if v <= version]
        m.setattr(dbmod, "MIGRATIONS", chosen)
        m.setattr(dbmod, "LATEST_VERSION", version)
        db = OperationsDatabase(path)
        assert db.migrate() == version
    return db


def draft_six() -> str:
    """The earlier, never-released draft of migration 6 that already contained the column and its CHECK."""
    original = dict(MIGRATIONS)[6]
    anchor = "    deadline_at    TEXT NOT NULL,\n"
    assert original.count(anchor) == 1
    return original.replace(anchor, anchor + "    cancel_requested_at TEXT,\n    CHECK (cancel_requested_at IS NULL OR status <> 'pending'),\n")


def columns(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as c:
        return [r[1] for r in c.execute("PRAGMA table_info(diagnostic_runs)")]


def history(path: Path) -> list[int]:
    with closing(sqlite3.connect(path)) as c:
        return [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")]


# Migration 8 (Phase 10.1) adds four new, empty assistant tables. The upgrade tests compare the PRE-EXISTING data, so these are excluded by default.
PHASE_10_1_TABLES = ("assistant_conversations", "assistant_messages", "assistant_message_keys", "assistant_model_calls")


def dump(path: Path, skip=("schema_migrations",) + PHASE_10_1_TABLES) -> dict[str, list[tuple]]:
    with closing(sqlite3.connect(path)) as c:
        names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: sorted(c.execute(f"SELECT * FROM {n}").fetchall(), key=repr) for n in names if n not in skip}


def seed_records(path: Path) -> None:
    """Records of three kinds: operations data, a diagnostic run in each state, and a governance-adjacent row."""
    from app.persistence import OperationsStore

    OperationsStore(OperationsDatabase(path)).create_incident(title="Duplicate orders", description="d" * 12, incident_type="other", severity="low",
                                                              external_ref="TICKET-1", idempotency_key="key-12345678", created_by="alice")
    with closing(sqlite3.connect(path)) as c:
        c.execute("INSERT INTO api_idempotency_keys SELECT * FROM api_idempotency_keys WHERE 0")           # table exists and is untouched
        for rid, status, err, res in (("a", "pending", None, None), ("b", "running", None, None), ("c", "completed", None, "{}"), ("d", "failed", "timeout", None)):
            c.execute("INSERT INTO diagnostic_runs (run_id, decision_id, requested_by, principal_ref, tool, arg_digest, arguments_json, status, error_kind, "
                      "result_json, result_digest, result_bytes, created_at, started_at, completed_at, deadline_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      ("dgr-" + rid, "agd-" + rid, "alice", "sub-1", "check_missing_values", "sha256:" + rid, "{}", status, err, res,
                       "sha256:r" if res else None, 2 if res else None, "2026-12-12T00:00:00.000000Z", "2026-12-12T00:00:01.000000Z" if status != "pending" else None,
                       "2026-12-12T00:00:02.000000Z" if status in ("completed", "failed") else None, "2026-12-12T00:01:15.000000Z"))
        c.commit()


# ----------------------------------------------------------------------------------------------------- the four scenarios
def test_a_fresh_installation_applies_migrations_one_to_seven_in_order(tmp_path):
    db = OperationsDatabase(tmp_path / "fresh.sqlite3")
    assert db.migrate() == 8 and db.schema_version() == 8 and history(db.path) == [1, 2, 3, 4, 5, 6, 7, 8]
    cols = columns(db.path)
    assert cols[-1] == "cancel_requested_at" and cols.count("cancel_requested_at") == 1
    with closing(sqlite3.connect(db.path)) as c:
        assert dict((r[1], r[2:5]) for r in c.execute("PRAGMA table_info(diagnostic_runs)"))["cancel_requested_at"] == ("TEXT", 0, None)   # nullable, no default
    assert db.migrate() == 8 and history(db.path) == [1, 2, 3, 4, 5, 6, 7, 8]            # idempotent


def test_an_existing_database_with_the_original_migration_6_is_upgraded_in_place_and_nothing_is_lost(tmp_path, monkeypatch):
    path = tmp_path / "ops.sqlite3"
    at_version(path, 6, monkeypatch)
    assert "cancel_requested_at" not in columns(path) and history(path) == [1, 2, 3, 4, 5, 6]
    seed_records(path)
    before, inode = dump(path), os.stat(path).st_ino
    with closing(sqlite3.connect(path)) as c:
        applied_before = c.execute("SELECT version, applied_at FROM schema_migrations ORDER BY version").fetchall()
    assert OperationsDatabase(path).migrate() == 8
    after = dump(path)
    assert history(path) == [1, 2, 3, 4, 5, 6, 7, 8] and os.stat(path).st_ino == inode            # the same file, not recreated
    assert set(after) == set(before) and all(after[t] == before[t] for t in before if t != "diagnostic_runs")      # every other table identical
    assert [r[:-1] for r in after["diagnostic_runs"]] == [r for r in before["diagnostic_runs"]] and all(r[-1] is None for r in after["diagnostic_runs"])
    assert len(after["diagnostic_runs"]) == 4 and any(after["incidents"])
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("SELECT version, applied_at FROM schema_migrations WHERE version <= 6 ORDER BY version").fetchall() == applied_before   # history untouched
    # the upgraded database works with the store, including the new column
    store = DiagnosticRunStore(OperationsDatabase(path))
    assert store.cancel("dgr-b", "alice") == "requested" and store.get("dgr-b", "alice")["cancel_requested_at"]
    assert store.cancel("dgr-a", "alice") == "cancelled" and store.get("dgr-c", "alice")["cancel_requested_at"] is None


def test_a_database_that_already_has_the_column_from_an_earlier_draft_upgrades_without_error(tmp_path, monkeypatch):
    path = tmp_path / "draft.sqlite3"
    at_version(path, 6, monkeypatch, scripts={6: draft_six()})
    assert columns(path)[-1] == "cancel_requested_at" and history(path) == [1, 2, 3, 4, 5, 6]
    with closing(sqlite3.connect(path)) as c:
        c.execute("INSERT INTO diagnostic_runs (run_id, decision_id, requested_by, principal_ref, tool, arg_digest, arguments_json, status, created_at, "
                  "started_at, deadline_at, cancel_requested_at) VALUES ('dgr-x','agd-x','alice','sub-1','check_missing_values','sha256:x','{}','running',"
                  "'2026-12-12T00:00:00.000000Z','2026-12-12T00:00:01.000000Z','2026-12-12T00:01:15.000000Z','2026-12-12T00:00:30.000000Z')")
        c.commit()
    before = dump(path)
    assert OperationsDatabase(path).migrate() == 8
    assert history(path) == [1, 2, 3, 4, 5, 6, 7, 8] and columns(path).count("cancel_requested_at") == 1 and dump(path) == before   # nothing changed but the version
    assert DiagnosticRunStore(OperationsDatabase(path)).get("dgr-x", "alice")["cancel_requested_at"] == "2026-12-12T00:00:30.000000Z"


def test_the_upgrade_is_idempotent_and_a_second_run_changes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "ops.sqlite3"
    at_version(path, 6, monkeypatch)
    seed_records(path)
    db = OperationsDatabase(path)
    db.migrate()
    snapshot = dump(path, skip=())
    for _ in range(3):
        assert db.migrate() == 8
    assert dump(path, skip=()) == snapshot


def test_a_failing_migration_7_rolls_back_and_leaves_version_6_and_every_row_intact(tmp_path, monkeypatch):
    path = tmp_path / "ops.sqlite3"
    at_version(path, 6, monkeypatch)
    seed_records(path)
    before = dump(path, skip=())
    with monkeypatch.context() as m:
        m.setattr(dbmod, "MIGRATIONS", [(v, s) for v, s in MIGRATIONS if v <= 6] + [(7, "CREATE TABLE half_done (x INTEGER); SELECT * FROM no_such_table")])
        m.setattr(dbmod, "LATEST_VERSION", 7)
        with pytest.raises(StoreError):
            OperationsDatabase(path).migrate()
    assert dump(path, skip=()) == before and history(path) == [1, 2, 3, 4, 5, 6]            # the half-applied script left nothing behind


def test_a_database_newer_than_the_application_is_still_refused(tmp_path):
    db = OperationsDatabase(tmp_path / "ops.sqlite3")
    db.migrate()
    with closing(sqlite3.connect(db.path)) as c:
        c.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (9, 'x')")
        c.commit()
    with pytest.raises(StoreError):
        db.migrate()


# ----------------------------------------------------------------------------------------------------- the static exception
def check(db_src: str, **others: str) -> list[str]:
    return violations({**SOURCES, "database.py": db_src, **others})


def swap(old: str, new: str, src: str = DB_SRC) -> str:
    assert src.count(old) == 1, old[:60]
    return src.replace(old, new)


def test_the_real_package_passes_with_the_one_ddl_statement_and_nothing_else():
    assert violations(SOURCES) == []
    assert len(re.findall(r"\bALTER\s+TABLE\b", DB_SRC, flags=re.I)) >= 1 and DB_SRC.count(DDL_LINE) == 1
    for name, text in SOURCES.items():
        if name != "database.py":
            assert not re.search(r"\bALTER\b", text.replace("ALTER", "ALTER") if False else re.sub(r'""".*?"""', "", text, flags=re.S)), name


Q = '"' + DDL_LINE + '"'
DDL_MUTATIONS = {
    "unrelated_alter_other_table": lambda: swap(Q, '"ALTER TABLE operations ADD COLUMN x TEXT"'),
    "unrelated_alter_other_column": lambda: swap(Q, '"ALTER TABLE diagnostic_runs ADD COLUMN other TEXT"'),
    "alter_adds_a_second_column": lambda: DB_SRC + '\n_X = "ALTER TABLE diagnostic_runs ADD COLUMN second TEXT"\n',
    "alter_drop_column": lambda: DB_SRC + '\n_X = "ALTER TABLE diagnostic_runs DROP COLUMN status"\n',
    "alter_rename_table": lambda: DB_SRC + '\n_X = "ALTER TABLE diagnostic_runs RENAME TO x"\n',
    "alter_rename_column": lambda: DB_SRC + '\n_X = "ALTER TABLE diagnostic_runs RENAME COLUMN status TO s"\n',
    "approved_ddl_with_not_null": lambda: swap(Q, '"ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT NOT NULL DEFAULT \'\'"'),
    "approved_ddl_with_a_default": lambda: swap(Q, '"ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT DEFAULT \'x\'"'),
    "approved_ddl_with_another_type": lambda: swap(Q, '"ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at INTEGER"'),
    "approved_ddl_other_column_name": lambda: swap(Q, '"ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested TEXT"'),
    "approved_ddl_other_table": lambda: swap(Q, '"ALTER TABLE incidents ADD COLUMN cancel_requested_at TEXT"'),
    "approved_ddl_with_a_second_statement": lambda: swap(Q, '"ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT; DROP TABLE diagnostic_runs"'),
    "approved_ddl_with_a_comment": lambda: swap(Q, '"ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT -- ok"'),
    "approved_ddl_with_a_leading_comment": lambda: swap(Q, '"-- ok\\nALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT"'),
    "approved_ddl_with_changed_case": lambda: swap(Q, '"alter table diagnostic_runs add column cancel_requested_at text"'),
    "a_second_copy_of_the_approved_ddl": lambda: DB_SRC + "\n_COPY = " + Q + "\n",
    "the_approved_ddl_removed": lambda: swap(Q, '"SELECT 1"'),
    "the_ddl_name_rebound_to_something_else": lambda: DB_SRC + '\n_MIGRATION_7_DDL = "SELECT 1"\n',
    "assembled_from_pieces": lambda: DB_SRC + '\n_X = "ALT" + "ER TABLE diagnostic_runs ADD COLUMN y TEXT"\n',
    "fstring_alter": lambda: DB_SRC + '\n_T = "t"\n_X = f"ALTER TABLE {_T} ADD COLUMN y TEXT"\n',
    # destructive SQL and drops in the migration file
    "drop_table": lambda: DB_SRC + '\n_X = "DROP TABLE diagnostic_runs"\n',
    "drop_index": lambda: DB_SRC + '\n_X = "DROP INDEX ix_diagnostic_runs_owner"\n',
    "delete_from": lambda: DB_SRC + '\n_X = "DELETE FROM diagnostic_runs"\n',
    "delete_behind_a_comment": lambda: DB_SRC + '\n_X = "-- x\\nDELETE FROM operations"\n',
    "truncate": lambda: DB_SRC + '\n_X = "TRUNCATE TABLE operations"\n',
    "migration_7_gains_a_destructive_tail": lambda: swap("_MIGRATION_7 = _MIGRATION_7_DDL", '_MIGRATION_7 = _MIGRATION_7_DDL + "; DROP TABLE operations"'),
}


@pytest.mark.parametrize("name", sorted(DDL_MUTATIONS))
def test_every_mutation_of_the_migration_ddl_exception_is_rejected(name):
    assert check(DDL_MUTATIONS[name]()), f"mutation {name} was NOT rejected"


def test_the_approved_ddl_is_rejected_anywhere_but_the_designated_migration_file():
    run_src = SOURCES["diagnostic_runs.py"]
    assert violations({**SOURCES, "diagnostic_runs.py": run_src + "\n_X = " + Q + "\n"})
    assert violations({**SOURCES, "other_store.py": "_X = " + Q + "\n"})


def test_the_unmutated_database_source_is_still_accepted_and_there_are_enough_mutations():
    assert check(DB_SRC) == [] and len(DDL_MUTATIONS) >= 25


def test_whitespace_only_reformatting_of_the_statement_is_not_an_allowed_change():
    assert check(swap(Q, '"ALTER TABLE  diagnostic_runs ADD COLUMN cancel_requested_at TEXT"'))     # the DDL exception is verbatim, not folded
