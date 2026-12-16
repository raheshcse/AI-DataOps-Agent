"""Phase 9.3: the ``diagnostic_runs`` migration and store. Every test uses a disposable temporary database file."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import result_contract as rc
from app.persistence.database import LATEST_VERSION, OperationsDatabase, StoreError
from app.persistence.diagnostic_runs import (MAX_ACTIVE_PER_PRINCIPAL, DiagnosticRunStore, RunConflict)
from tests.p93_support import good_result

NOW = [datetime(2026, 12, 12, tzinfo=timezone.utc)]


@pytest.fixture
def db(tmp_path):
    d = OperationsDatabase(tmp_path / "ops.sqlite3")
    d.migrate()
    return d


@pytest.fixture
def store(db):
    NOW[0] = datetime(2026, 12, 12, tzinfo=timezone.utc)
    return DiagnosticRunStore(db, clock=lambda: NOW[0])


_n = [0]


def make(store, who="alice", tool="check_missing_values", args=None, digest=None):
    _n[0] += 1
    return store.create(decision_id=f"agd-{_n[0]:032x}", subject=who, principal_ref="sub-" + "1" * 16, tool=tool, arguments=args or {},
                        arg_digest=digest or f"sha256:{_n[0]:032x}")


def test_migrations_6_and_7_create_the_table_and_the_cancel_column_once_and_are_idempotent(db):
    assert LATEST_VERSION == 8 and db.schema_version() == 8
    db.migrate()
    with sqlite3.connect(db.path) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(diagnostic_runs)")}
        idx = {r[1] for r in c.execute("PRAGMA index_list(diagnostic_runs)")}
    assert {"run_id", "decision_id", "requested_by", "tool", "arg_digest", "status", "error_kind", "result_json", "result_bytes", "deadline_at", "cancel_requested_at"} <= cols
    assert {"ux_diagnostic_runs_active", "ix_diagnostic_runs_owner"} <= idx


def test_the_schema_refuses_bad_rows_by_itself(db):
    base = ("dgr-1", "agd-1", "u", "sub-1", "check_missing_values", "sha256:a", "{}", "pending", None, None, None, None,
            "2026-12-12T00:00:00.000000Z", None, None, "2026-12-12T00:01:15.000000Z", None)
    ins = "INSERT INTO diagnostic_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    with sqlite3.connect(db.path) as c:
        c.execute(ins, base)
        for bad in ({"tool": "run_sql"}, {"status": "cancelled"}, {"status": "completed"}, {"run_id": "x-1"},
                    {"status": "failed", "error_kind": "mystery", "completed_at": "t"}, {"result_bytes": 70000},
                    {"status": "completed", "result_json": "x" * 65537, "result_digest": "d", "result_bytes": 65537, "completed_at": "t"}):
            row = list(base); row[0], row[1] = "dgr-" + str(len(str(bad))) + "z", "agd-" + str(abs(hash(str(bad))))
            for k, v in bad.items():
                row[("run_id decision_id requested_by principal_ref tool arg_digest arguments_json status error_kind result_json result_digest "
                     "result_bytes created_at started_at completed_at deadline_at cancel_requested_at").split().index(k)] = v
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(ins, row)
        dup = list(base); dup[0] = "dgr-2"
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(ins, dup)                                              # decision_id is unique


def test_lifecycle_pending_running_completed_with_a_counts_only_result(store):
    run = make(store)
    assert run["status"] == "pending" and run["result"] is None and run["deadline_at"] > run["created_at"]
    assert store.mark_running(run["run_id"]) and not store.mark_running(run["run_id"])
    assert store.complete(run["run_id"], good_result("check_missing_values"))
    done = store.get(run["run_id"], "alice")
    assert done["status"] == "completed" and done["result"]["status"] == "ok" and done["result_digest"] == rc.result_digest(done["result"])
    assert done["result_bytes"] == len(rc.canonical_bytes(done["result"])) and done["error_kind"] is None
    assert not store.complete(run["run_id"], good_result("check_missing_values")) and not store.fail(run["run_id"], "timeout")


def test_a_result_that_breaks_the_contract_is_never_stored(store):
    run = make(store); store.mark_running(run["run_id"])
    bad = good_result("check_missing_values"); bad["evidence"].append({"ref": "9ef432eb625129730ab3a4c08a0c2c1d"})
    with pytest.raises(rc.ResultRejected):
        store.complete(run["run_id"], bad)
    assert store.get(run["run_id"], "alice")["status"] == "running" and store.get(run["run_id"], "alice")["result"] is None
    assert store.fail(run["run_id"], "output_rejected") and store.get(run["run_id"], "alice")["error_kind"] == "output_rejected"


def test_failure_needs_a_known_error_kind_and_pending_can_fail(store):
    run = make(store)
    with pytest.raises(ValueError):
        store.fail(run["run_id"], "whatever")
    assert store.fail(run["run_id"], "service_unavailable")
    assert store.get(run["run_id"], "alice")["status"] == "failed"


def test_only_the_owner_can_read_list_or_cancel(store):
    mine, theirs = make(store, "alice"), make(store, "bob")
    assert store.get(mine["run_id"], "bob") is None and store.get(mine["run_id"], "") is None and store.get("dgr-nope", "alice") is None
    assert [r["run_id"] for r in store.list_own("alice")] == [mine["run_id"]]
    assert store.list_own("carol") == []
    assert not store.cancel(mine["run_id"], "bob") and store.get(mine["run_id"], "alice")["status"] == "pending"
    assert store.cancel(mine["run_id"], "alice") and store.get(mine["run_id"], "alice")["error_kind"] == "cancelled"
    assert not store.cancel(mine["run_id"], "alice")


def test_active_cap_is_two_per_principal_and_duplicates_are_detected(store):
    a = make(store, args={}, digest="sha256:" + "a" * 32)
    with pytest.raises(RunConflict) as dup:
        make(store, args={}, digest="sha256:" + "a" * 32)
    assert dup.value.code == "duplicate_active" and dup.value.existing["run_id"] == a["run_id"]
    make(store, tool="check_duplicate_keys", digest="sha256:" + "b" * 32)
    assert MAX_ACTIVE_PER_PRINCIPAL == 2
    with pytest.raises(RunConflict) as cap:
        make(store, tool="check_delivery_timeline", digest="sha256:" + "c" * 32)
    assert cap.value.code == "too_many_active"
    make(store, who="bob", digest="sha256:" + "a" * 32)                      # another principal is unaffected
    store.fail(a["run_id"], "timeout")
    make(store, tool="check_delivery_timeline", digest="sha256:" + "c" * 32)  # a slot freed


def test_a_finished_run_does_not_block_the_same_request_again(store):
    r = make(store, digest="sha256:" + "d" * 32); store.fail(r["run_id"], "timeout")
    make(store, digest="sha256:" + "d" * 32)


def test_the_database_refuses_an_unknown_tool_even_if_the_store_were_bypassed(store):
    with pytest.raises(StoreError):
        store.create(decision_id="agd-" + "e" * 32, subject="a", principal_ref="sub-1", tool="run_sql", arguments={}, arg_digest="sha256:x")


def test_startup_reconciliation_only_interrupts_runs_that_are_past_their_deadline(store):
    """Another API process may own a run that is still inside its deadline, so start-up must not touch it."""
    a, b = make(store, digest="sha256:" + "1" * 32), make(store, digest="sha256:" + "2" * 32, tool="check_duplicate_keys")
    store.mark_running(b["run_id"])
    c = make(store, who="bob"); store.mark_running(c["run_id"]); store.complete(c["run_id"], good_result("check_missing_values"))
    assert store.reconcile_interrupted() == 0                                  # inside the deadline: left alone
    assert store.get(a["run_id"], "alice")["status"] == "pending" and store.get(b["run_id"], "alice")["status"] == "running"
    NOW[0] += timedelta(seconds=76)
    assert store.reconcile_interrupted() == 2
    assert {store.get(a["run_id"], "alice")["error_kind"], store.get(b["run_id"], "alice")["error_kind"]} == {"interrupted"}
    assert store.get(c["run_id"], "bob")["status"] == "completed"              # finished rows are never touched


def test_overdue_runs_expire(store):
    a = make(store)
    NOW[0] += timedelta(seconds=74)
    assert store.expire_overdue() == 0
    NOW[0] += timedelta(seconds=2)
    assert store.expire_overdue() == 1 and store.get(a["run_id"], "alice")["error_kind"] == "expired"


def test_retention_30_days_caps_and_never_touches_active_runs(store):
    old = make(store, digest="sha256:" + "5" * 32); store.fail(old["run_id"], "timeout")
    active = make(store, digest="sha256:" + "6" * 32)
    NOW[0] += timedelta(days=31)
    fresh = make(store, digest="sha256:" + "7" * 32); store.fail(fresh["run_id"], "timeout")
    res = store.apply_retention()
    assert res["aged_out"] == 1 and store.get(old["run_id"], "alice") is None
    assert store.get(active["run_id"], "alice")["status"] == "pending" and store.get(fresh["run_id"], "alice") is not None


def test_per_principal_caps_keep_the_newest_500_completed_and_100_failed(db):
    t = [datetime(2026, 12, 12, tzinfo=timezone.utc)]
    s = DiagnosticRunStore(db, clock=lambda: t[0])
    with sqlite3.connect(db.path) as c:
        for i in range(510):
            c.execute("INSERT INTO diagnostic_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (f"dgr-c{i:04d}", f"agd-c{i:04d}", "alice", "sub-1", "check_missing_values", "sha256:a", "{}", "completed", None, "{}", "sha256:r", 2,
                       "2026-12-12T00:00:00.000000Z", None, f"2026-12-12T01:{i // 60:02d}:{i % 60:02d}.000000Z", "2026-12-12T00:01:15.000000Z", None))
        for i in range(105):
            c.execute("INSERT INTO diagnostic_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (f"dgr-f{i:04d}", f"agd-f{i:04d}", "alice", "sub-1", "check_missing_values", "sha256:a", "{}", "failed", "timeout", None, None, None,
                       "2026-12-12T00:00:00.000000Z", None, f"2026-12-12T02:00:{i % 60:02d}.{i:06d}Z", "2026-12-12T00:01:15.000000Z", None))
        c.execute("INSERT INTO diagnostic_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  ("dgr-bob", "agd-bob", "bob", "sub-2", "check_missing_values", "sha256:a", "{}", "failed", "timeout", None, None, None,
                   "2026-12-12T00:00:00.000000Z", None, "2026-12-12T00:00:01.000000Z", "2026-12-12T00:01:15.000000Z", None))
    assert s.apply_retention()["over_cap"] == 15
    with sqlite3.connect(db.path) as c:
        assert c.execute("SELECT COUNT(*) FROM diagnostic_runs WHERE requested_by='alice' AND status='completed'").fetchone()[0] == 500
        assert c.execute("SELECT COUNT(*) FROM diagnostic_runs WHERE requested_by='alice' AND status='failed'").fetchone()[0] == 100
        assert c.execute("SELECT COUNT(*) FROM diagnostic_runs WHERE requested_by='bob'").fetchone()[0] == 1
        assert c.execute("SELECT MIN(run_id) FROM diagnostic_runs WHERE requested_by='alice' AND status='completed'").fetchone()[0] == "dgr-c0010"   # the oldest were dropped


def test_all_store_statements_are_parameterised():
    import ast, pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "app/persistence/diagnostic_runs.py").read_text()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "execute" and node.args:
            a = node.args[0]
            assert not (isinstance(a, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) and "COLUMNS" not in ast.unparse(v) for v in a.values)), ast.unparse(a)[:80]
