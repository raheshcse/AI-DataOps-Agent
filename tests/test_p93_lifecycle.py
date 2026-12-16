"""Phase 9.3 follow-up D1: retention and expiry really run through the application lifecycle (start-up, the lifespan task, shutdown),
safely when several API processes share one database. Every test uses a disposable temporary database file."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.persistence import diagnostic_runs as dr
from app.persistence.database import OperationsDatabase
from app.persistence.diagnostic_runs import DiagnosticRunStore
from app.services import diagnostic_maintenance as dm
from app.services.diagnostic_maintenance import DiagnosticMaintenance, maintenance_lifespan

ROOT = Path(__file__).resolve().parents[1]
OLD = "2020-01-02T00:00:00.000000Z"
PAST = "2020-01-01T00:00:01.000000Z"


def ts(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@pytest.fixture
def db(tmp_path):
    d = OperationsDatabase(tmp_path / "ops.sqlite3")
    d.migrate()
    return d


def put(conn, rid, who, status, *, done=None, deadline=PAST, cancel=None):
    err = "timeout" if status == "failed" else None
    res = "{}" if status == "completed" else None
    conn.execute("INSERT INTO diagnostic_runs (run_id, decision_id, requested_by, principal_ref, tool, arg_digest, arguments_json, status, error_kind, "
                 "result_json, result_digest, result_bytes, created_at, started_at, completed_at, deadline_at, cancel_requested_at) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("dgr-" + rid, "agd-" + rid, who, "sub-1", "check_missing_values", "sha256:" + rid, "{}", status, err, res, "sha256:r" if res else None,
                  2 if res else None, "2020-01-01T00:00:00.000000Z", "2020-01-01T00:00:00.100000Z" if status == "running" else None,
                  done if status in ("completed", "failed") else None, deadline, cancel))


def seed(db):
    import sqlite3

    with sqlite3.connect(db.path) as c:
        put(c, "aged1", "alice", "completed", done=OLD)                                   # older than 30 days
        put(c, "aged2", "bob", "failed", done=OLD)
        put(c, "overdue_pending", "alice", "pending")                                     # active and past its deadline: expired
        put(c, "overdue_running", "bob", "running")
        put(c, "fresh_pending", "carol", "pending", deadline=ts(timedelta(hours=1)))       # active and inside its deadline: untouched
        put(c, "fresh_done", "alice", "completed", done=ts(timedelta(minutes=-1)))         # finished and recent: kept


def rows(db):
    import sqlite3

    with sqlite3.connect(db.path) as c:
        return {r[0][4:]: (r[1], r[2]) for r in c.execute("SELECT run_id, status, error_kind FROM diagnostic_runs")}


def wait_for(predicate, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


EXPECTED = {"overdue_pending": ("failed", "expired"), "overdue_running": ("failed", "expired"), "fresh_pending": ("pending", None),
            "fresh_done": ("completed", None)}


# ----------------------------------------------------------------------------------------------------- the store passes
def test_one_maintenance_pass_expires_then_applies_retention_and_never_touches_active_rows(db):
    seed(db)
    out = DiagnosticRunStore(db).run_maintenance()
    assert out == {"expired": 2, "aged_out": 2, "over_cap": 0}
    assert rows(db) == EXPECTED


def test_expiry_leaves_a_worker_that_is_still_alive_in_this_process_accounted_for(db):
    seed(db)
    store = DiagnosticRunStore(db)
    assert store.expire_overdue(live={"dgr-overdue_running"}) == 1                  # only overdue_pending
    assert rows(db)["overdue_running"] == ("running", None)
    assert store.expire_overdue() == 1 and rows(db)["overdue_running"] == ("failed", "expired")


def test_a_pass_is_bounded_and_resumes_on_the_next_one(db, monkeypatch):
    import sqlite3

    monkeypatch.setattr(dr, "AGED_BATCH", 100)
    monkeypatch.setattr(dr, "AGED_MAX_BATCHES", 3)
    with sqlite3.connect(db.path) as c:
        for i in range(1000):
            put(c, f"old{i:04d}", "alice", "completed", done=OLD)
        put(c, "active", "alice", "pending", deadline=ts(timedelta(hours=1)))
    store = DiagnosticRunStore(db)
    assert store.apply_retention()["aged_out"] == 300
    assert store.apply_retention()["aged_out"] == 300
    while store.apply_retention()["aged_out"]:
        pass
    assert list(rows(db)) == ["active"]


def test_the_per_principal_cap_pass_is_bounded_by_the_number_of_principals(db, monkeypatch):
    import sqlite3

    monkeypatch.setattr(dr, "CAP_MAX_PRINCIPALS", 2)
    monkeypatch.setattr(dr, "MAX_FAILED_PER_PRINCIPAL", 1)
    with sqlite3.connect(db.path) as c:
        for who in ("a", "b", "c"):
            for i in range(3):
                put(c, f"{who}{i}", who, "failed", done=ts(timedelta(minutes=-i - 1)))
    store = DiagnosticRunStore(db)
    assert store.apply_retention()["over_cap"] == 4                              # a and b trimmed to 1 each; c waits
    assert store.apply_retention()["over_cap"] == 2                              # the next pass reaches c


# ----------------------------------------------------------------------------------------------------- start-up
def test_start_up_reconciles_only_runs_past_their_deadline_and_runs_the_first_pass(db):
    from app.services.container import _build_ecommerce

    seed(db)
    services = SimpleNamespace(notes={}, diagnostic_runs=None, ecommerce_diagnostics=None, assistant_governance=None)
    _build_ecommerce(services, {}, db)                                           # no ECOMMERCE_SERVICE_ENABLED: execution stays off
    assert services.ecommerce_diagnostics is None and "diagnostic_runs" not in services.notes
    state = rows(db)
    assert state["overdue_pending"] == ("failed", "interrupted") and state["overdue_running"] == ("failed", "interrupted")
    assert state["fresh_pending"] == ("pending", None) and "aged1" not in state and "aged2" not in state


# ----------------------------------------------------------------------------------------------------- the lifespan task
def make_parent(peek, **intervals):
    @asynccontextmanager
    async def lifespan(app_):
        async with maintenance_lifespan(app_, peek, **intervals):
            yield

    return FastAPI(lifespan=lifespan)


def test_cleanup_runs_through_the_application_lifespan_and_the_task_is_cancelled_and_awaited_at_shutdown(db):
    seed(db)
    services = SimpleNamespace(diagnostic_runs=DiagnosticRunStore(db), ecommerce_diagnostics=None)
    parent = make_parent(lambda: services, expiry_interval=0.05, retention_interval=0.05)
    with TestClient(parent) as client:
        m = parent.state.diagnostic_maintenance
        assert m.running
        assert wait_for(lambda: rows(db) == EXPECTED), rows(db)                  # cleaned by the task, nobody called the store directly
        passes = m.passes
        assert wait_for(lambda: m.passes > passes)                               # and it keeps running periodically
        assert client.get("/nothing").status_code == 404                         # the app itself is unaffected
    assert not m.running and m.task_finished                                     # cancelled and awaited on shutdown
    after = m.passes
    time.sleep(0.2)
    assert m.passes == after                                                     # no pass after shutdown


def test_the_real_application_lifespan_starts_the_task_and_cleans_up(db, monkeypatch):
    import app.main as main

    seed(db)
    services = SimpleNamespace(diagnostic_runs=DiagnosticRunStore(db), ecommerce_diagnostics=None)
    monkeypatch.setattr(main._api_v1.state.provider, "_services", services)
    monkeypatch.setattr(dm, "DEFAULT_EXPIRY_INTERVAL", 0.05)
    monkeypatch.setattr(dm, "DEFAULT_RETENTION_INTERVAL", 0.05)
    with TestClient(main.app) as client:
        m = main.app.state.diagnostic_maintenance
        assert m.running and client.get("/health").status_code == 200
        assert wait_for(lambda: rows(db) == EXPECTED), rows(db)
    assert not m.running and m.task_finished


def test_the_task_never_builds_the_service_container(db):
    built = []
    from app.api.v1.security import ServicesProvider

    provider = ServicesProvider(lambda: built.append(1) or SimpleNamespace(diagnostic_runs=DiagnosticRunStore(db)))
    m = DiagnosticMaintenance(provider.peek, expiry_interval=0.01)
    assert m.run_pass() is None and built == [] and provider.peek() is None


def test_retention_is_hourly_and_expiry_is_every_pass(db):
    now = [0.0]
    calls = []

    class Spy:
        def run_maintenance(self, *, live=(), retention=True):
            calls.append(retention)
            return {}

    m = DiagnosticMaintenance(lambda: SimpleNamespace(diagnostic_runs=Spy(), ecommerce_diagnostics=None), monotonic=lambda: now[0])
    for t in (0, 60, 120, 3599, 3600, 3660):
        now[0] = float(t)
        m.run_pass()
    assert calls == [True, False, False, False, True, False]
    assert dm.DEFAULT_EXPIRY_INTERVAL == 60.0 and dm.DEFAULT_RETENTION_INTERVAL == 3600.0


def test_a_failing_pass_is_logged_by_type_only_and_the_task_keeps_going(db, caplog):
    attempts = []

    class Broken:
        def run_maintenance(self, *, live=(), retention=True):
            attempts.append(1)
            raise RuntimeError("secret detail must not be logged")

    async def go():
        m = DiagnosticMaintenance(lambda: SimpleNamespace(diagnostic_runs=Broken(), ecommerce_diagnostics=None), expiry_interval=0.01)
        m.start()
        while len(attempts) < 3:
            await asyncio.sleep(0.01)
        await m.stop()
        return m

    with caplog.at_level("WARNING", logger="diagnostic_maintenance"):
        m = asyncio.run(go())
    assert len(attempts) >= 3 and m.task_finished
    assert "RuntimeError" in caplog.text and "secret detail" not in caplog.text


def test_shutdown_waits_for_an_in_flight_pass_instead_of_abandoning_it():
    release, entered = threading.Event(), threading.Event()

    class Slow:
        def run_maintenance(self, *, live=(), retention=True):
            entered.set()
            release.wait(10)
            return {}

    async def go():
        m = DiagnosticMaintenance(lambda: SimpleNamespace(diagnostic_runs=Slow(), ecommerce_diagnostics=None), expiry_interval=5)
        m.start()
        while not entered.is_set():
            await asyncio.sleep(0.01)
        stopper = asyncio.ensure_future(m.stop())
        await asyncio.sleep(0.3)
        still_waiting = not stopper.done()
        release.set()
        await stopper
        return still_waiting, m.task_finished

    assert asyncio.run(go()) == (True, True)


def test_stopping_twice_or_before_starting_is_harmless():
    async def go():
        m = DiagnosticMaintenance(lambda: None)
        await m.stop()
        m.start(); m.start()
        await m.stop(); await m.stop()
        return m.task_finished

    assert asyncio.run(go())


# ----------------------------------------------------------------------------------------------------- several API processes
CHILD = """
import json, sys
sys.path.insert(0, {root!r})
from app.persistence.database import OperationsDatabase
from app.persistence.diagnostic_runs import DiagnosticRunStore
import time
while time.time() < {go}:
    time.sleep(0.001)
print(json.dumps(DiagnosticRunStore(OperationsDatabase({path!r})).run_maintenance()))
"""


def test_concurrent_passes_from_several_threads_and_processes_are_safe_and_do_not_double_delete(db):
    import sqlite3

    with sqlite3.connect(db.path) as c:
        for i in range(1200):
            put(c, f"old{i:04d}", f"p{i % 7}", "completed", done=OLD)
        for i in range(620):                                                      # 120 over the 500 cap for one principal
            put(c, f"new{i:04d}", "big", "completed", done=ts(timedelta(seconds=-(i + 1))))
        for i in range(30):
            put(c, f"act{i:02d}", f"q{i}", "running", deadline=ts(timedelta(hours=1)))
    go = time.time() + 2.0
    procs = [subprocess.Popen([sys.executable, "-I", "-c", CHILD.format(root=str(ROOT), go=go, path=str(db.path))], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) for _ in range(2)]
    results, errors = [], []

    def thread_pass():
        try:
            while time.time() < go:
                time.sleep(0.001)
            results.append(DiagnosticRunStore(db).run_maintenance())
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [threading.Thread(target=thread_pass) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    for p in procs:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err[-500:]
        results.append(json.loads(out.strip().splitlines()[-1]))
    assert errors == [] and len(results) == 4
    assert sum(r["aged_out"] for r in results) == 1200 and sum(r["over_cap"] for r in results) == 120 and sum(r["expired"] for r in results) == 0
    state = rows(db)
    assert len([k for k in state if k.startswith("act")]) == 30 and all(state[k] == ("running", None) for k in state if k.startswith("act"))
    assert len([k for k in state if k.startswith("new")]) == 500 and not [k for k in state if k.startswith("old")]
    assert min(k for k in state if k.startswith("new")) == "new0000"             # the newest 500 survive
