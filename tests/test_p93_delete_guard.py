"""Phase 9.3 follow-up D2: the DELETE guard is exact, and mutation tests prove it rejects every way of widening a retention DELETE."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.persistence import diagnostic_runs as dr
from app.persistence.database import OperationsDatabase
from tests.delete_guard import APPROVED_DELETES, fold, violations

ROOT = Path(__file__).resolve().parents[1]
PERSIST = ROOT / "app" / "persistence"
SOURCES = {p.name: p.read_text(encoding="utf-8") for p in PERSIST.glob("*.py")}
RUNS = SOURCES["diagnostic_runs.py"]

# The physical literal lines of the two statements in diagnostic_runs.py (each mutation targets exactly one of them).
A1 = "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at IS NOT NULL AND completed_at < ? \""
A2 = "\"AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at < ? \""
A3 = "\"ORDER BY completed_at, run_id LIMIT ?)\""
C1 = "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND requested_by = ? \""
C2 = "\"AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE requested_by = ? AND status = ? \""
C3 = "\"ORDER BY completed_at DESC, run_id DESC LIMIT -1 OFFSET ?)\""


def mutate(old: str, new: str, *, source: str = RUNS) -> str:
    assert source.count(old) == 1, f"mutation anchor must occur exactly once: {old[:60]}"
    return source.replace(old, new)


def check(runs: str, **others: str) -> list[str]:
    return violations({**SOURCES, "diagnostic_runs.py": runs, **others})


# ----------------------------------------------------------------------------------------------------- the real source
def test_the_real_persistence_layer_passes_and_permits_exactly_the_two_approved_deletes():
    assert violations(SOURCES) == []
    assert fold(dr.AGED_DELETE) == APPROVED_DELETES[0] and fold(dr.CAP_DELETE) == APPROVED_DELETES[1]
    assert len(APPROVED_DELETES) == 2
    # exactly two DELETE statements in the whole package, both in diagnostic_runs.py, plus the protective triggers' BEFORE DELETE bodies
    import re
    stripped = {n: re.sub(r"CREATE TRIGGER \w+ BEFORE DELETE ON \w+\s+BEGIN SELECT RAISE\(ABORT, '[a-z_]+'\); END;?", "", t, flags=re.I) for n, t in SOURCES.items()}
    total = sum(len(re.findall(r"DELETE\s+FROM", t, flags=re.I)) for t in stripped.values())
    assert total == 2 and len(re.findall(r"DELETE\s+FROM", stripped["diagnostic_runs.py"], flags=re.I)) == 2


def test_both_statements_hard_code_the_finished_statuses_in_the_outer_delete():
    for sql in (dr.AGED_DELETE, dr.CAP_DELETE):
        outer = sql.split("run_id IN (SELECT", 1)[0]
        assert "status IN ('completed','failed')" in outer and "pending" not in sql and "running" not in sql


# ----------------------------------------------------------------------------------------------------- mutation tests
MUTATIONS = {
    # appended / extra conditions
    "or_1_equals_1_aged_tail": lambda: mutate(A3, "\"ORDER BY completed_at, run_id LIMIT ?) OR 1=1\""),
    "or_1_equals_1_aged_outer": lambda: mutate(A1, "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at IS NOT NULL AND completed_at < ? OR 1=1 \""),
    "or_1_equals_1_cap_tail": lambda: mutate(C3, "\"ORDER BY completed_at DESC, run_id DESC LIMIT -1 OFFSET ?) OR 1=1\""),
    "or_1_equals_1_cap_outer": lambda: mutate(C1, "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND requested_by = ? OR 1=1 \""),
    "appended_second_statement": lambda: mutate(C3, "\"ORDER BY completed_at DESC, run_id DESC LIMIT -1 OFFSET ?); DELETE FROM diagnostic_runs\""),
    "sql_comment_injected": lambda: mutate(C3, "\"ORDER BY completed_at DESC, run_id DESC LIMIT -1 OFFSET ?) -- keep\""),
    "block_comment_injected": lambda: mutate(A2, "\"AND run_id IN (/* x */ SELECT run_id FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at < ? \""),
    # a third copy of an approved statement
    "third_copy_of_aged": lambda: RUNS + "\n_COPY = " + A1 + " " + A2 + " " + A3 + "\n",
    "third_copy_of_cap": lambda: RUNS + "\n_COPY = " + C1 + " " + C2 + " " + C3 + "\n",
    # removal of predicates
    "aged_outer_status_predicate_removed": lambda: mutate(A1, "\"DELETE FROM diagnostic_runs WHERE completed_at IS NOT NULL AND completed_at < ? \""),
    "aged_inner_status_predicate_removed": lambda: mutate(A2, "\"AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE completed_at < ? \""),
    "cap_outer_status_predicate_removed": lambda: mutate(C1, "\"DELETE FROM diagnostic_runs WHERE requested_by = ? \""),
    "cap_inner_status_predicate_removed": lambda: mutate(C2, "\"AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE requested_by = ? \""),
    "cap_outer_principal_predicate_removed": lambda: mutate(C1, "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') \""),
    "cap_inner_principal_predicate_removed": lambda: mutate(C2, "\"AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE status = ? \""),
    "aged_outer_timestamp_predicate_removed": lambda: mutate(A1, "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at IS NOT NULL \""),
    "aged_inner_timestamp_predicate_removed": lambda: mutate(A2, "\"AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE status IN ('completed','failed') \""),
    "aged_not_null_guard_removed": lambda: mutate(A1, "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at < ? \""),
    # other tables
    "delete_from_another_table": lambda: RUNS + "\n_X = \"DELETE FROM operations WHERE 1=1\"\n",
    "delete_from_the_ledger_outbox": lambda: RUNS + "\n_X = \"DELETE FROM ledger_outbox\"\n",
    "approved_statement_retargeted": lambda: mutate(A1, "\"DELETE FROM operation_events WHERE status IN ('completed','failed') AND completed_at IS NOT NULL AND completed_at < ? \""),
    "drop_table": lambda: RUNS + "\n_X = \"DROP TABLE diagnostic_runs\"\n",
    "alter_table": lambda: RUNS + "\n_X = \"ALTER TABLE diagnostic_runs ADD COLUMN x TEXT\"\n",
    "truncate": lambda: RUNS + "\n_X = \"TRUNCATE TABLE diagnostic_runs\"\n",
    "delete_hidden_behind_a_leading_comment": lambda: RUNS + "\n_X = \"-- tidy\\nDELETE FROM diagnostic_runs\"\n",
    # an altered approved statement
    "aged_comparison_changed": lambda: mutate(A1, "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at IS NOT NULL AND completed_at <= ? \""),
    "cap_order_reversed_would_delete_the_newest": lambda: mutate(C3, "\"ORDER BY completed_at ASC, run_id DESC LIMIT -1 OFFSET ?)\""),
    "cap_limit_changed": lambda: mutate(C3, "\"ORDER BY completed_at DESC, run_id DESC LIMIT 5 OFFSET ?)\""),
    "aged_batch_limit_removed": lambda: mutate(A3, "\"ORDER BY completed_at, run_id)\""),
    # deleting active rows
    "aged_deletes_pending": lambda: mutate(A1, "\"DELETE FROM diagnostic_runs WHERE status IN ('completed','failed','pending') AND completed_at IS NOT NULL AND completed_at < ? \""),
    "aged_targets_running": lambda: mutate(A1, "\"DELETE FROM diagnostic_runs WHERE status IN ('running') AND completed_at IS NOT NULL AND completed_at < ? \""),
    "cap_targets_pending_and_running": lambda: mutate(C1, "\"DELETE FROM diagnostic_runs WHERE status IN ('pending','running') AND requested_by = ? \""),
    "cap_inner_selects_active_rows": lambda: mutate(C2, "\"AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE requested_by = ? AND status IN ('pending','running') \""),
    # one of the two removed or renamed
    "an_approved_statement_is_missing": lambda: mutate(C3, "\"ORDER BY completed_at DESC, run_id DESC LIMIT -1 OFFSET ?)\"").replace(C1, "\"SELECT 1 \""),
    # building or running SQL dynamically
    "concatenated_condition_at_the_call": lambda: mutate("conn.execute(AGED_DELETE, (cutoff, cutoff, AGED_BATCH))", "conn.execute(AGED_DELETE + \" OR 1=1\", (cutoff, cutoff, AGED_BATCH))"),
    "formatted_condition_at_the_call": lambda: mutate("conn.execute(CAP_DELETE, (who, who, status, cap))", "conn.execute(CAP_DELETE.replace('requested_by', 'status'), (who, who, status, cap))"),
    "executescript_is_refused": lambda: RUNS + "\n\ndef _x(conn):\n    conn.executescript(AGED_DELETE)\n",
    "assembled_from_pieces": lambda: RUNS + "\n_X = \"DEL\" + \"ETE FROM diagnostic_runs\"\n",
    "fstring_delete": lambda: RUNS + "\n_T = 'diagnostic_runs'\n_X = f\"DELETE FROM {_T}\"\n",
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_every_mutation_of_the_delete_guard_is_rejected(name):
    assert check(MUTATIONS[name]()), f"mutation {name} was NOT rejected"


def test_an_approved_statement_copied_into_another_persistence_file_is_rejected():
    copy = "\n_X = " + A1 + " " + A2 + " " + A3 + "\n"
    assert check(RUNS, **{"database.py": SOURCES["database.py"] + copy})


def test_the_unmutated_source_is_still_accepted_after_all_mutations_ran():
    assert check(RUNS) == []
    assert len(MUTATIONS) >= 30


def test_whitespace_only_reformatting_of_an_approved_statement_is_the_only_allowed_change():
    assert check(mutate(A3, "\"ORDER BY   completed_at,   run_id LIMIT ?)\"")) == []


# ----------------------------------------------------------------------------------------------------- behaviour: a wrong parameter cannot reach an active row
@pytest.fixture
def db(tmp_path):
    d = OperationsDatabase(tmp_path / "ops.sqlite3")
    d.migrate()
    return d


def put(conn, rid, who, status, done, tool="check_missing_values"):
    err = "timeout" if status == "failed" else None
    res = "{}" if status == "completed" else None
    conn.execute("INSERT INTO diagnostic_runs (run_id, decision_id, requested_by, principal_ref, tool, arg_digest, arguments_json, status, error_kind, "
                 "result_json, result_digest, result_bytes, created_at, started_at, completed_at, deadline_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (rid, "agd-" + rid, who, "sub-1", tool, "sha256:" + rid, "{}", status, err, res, "sha256:r" if res else None, 2 if res else None,
                  "2020-01-01T00:00:00.000000Z", "2020-01-01T00:00:00.100000Z" if status == "running" else None,
                  done if status in ("completed", "failed") else None, "2020-01-01T00:00:01.000000Z"))


def test_a_hostile_status_or_cutoff_parameter_cannot_delete_an_active_row(db):
    with sqlite3.connect(db.path) as conn:
        put(conn, "dgr-p1", "alice", "pending", None)
        put(conn, "dgr-r1", "alice", "running", None)
        put(conn, "dgr-c1", "alice", "completed", "2020-01-02T00:00:00.000000Z")
        for status in ("pending", "running", "bogus", "completed OR 1=1"):
            assert conn.execute(dr.CAP_DELETE, ("alice", "alice", status, 0)).rowcount == 0
        assert conn.execute(dr.CAP_DELETE, ("bob", "alice", "pending", 0)).rowcount == 0          # outer principal differs
        assert conn.execute(dr.CAP_DELETE, ("alice", "bob", "completed", 0)).rowcount == 0         # inner principal differs
        assert conn.execute(dr.AGED_DELETE, ("9999-12-31T00:00:00.000000Z", "9999-12-31T00:00:00.000000Z", 1000)).rowcount == 1   # only the finished row
        left = sorted(r[0] for r in conn.execute("SELECT run_id FROM diagnostic_runs"))
    assert left == ["dgr-p1", "dgr-r1"]
