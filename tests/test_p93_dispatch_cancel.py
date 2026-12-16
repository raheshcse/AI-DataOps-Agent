"""Phase 9.3 follow-up D4 (dispatch / run-creation ordering) and D6 (cancellation semantics).

The Ecommerce capability is a TEST-ONLY fixture (as in test_p93_invocation_auth); the production registry is untouched."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest

from app.assistant_gov.service import Principal
from app.integrations import ecommerce_service_client as client_mod
from app.persistence import diagnostic_runs as dr
from app.persistence.database import StoreError
from app.persistence.diagnostic_runs import DiagnosticRunStore, RunConflict
from app.services.ecommerce_diagnostics import DispatchRefused
from tests.api_support import api, auth, build_api  # noqa: F401
from tests.test_p93_api import admit, start, world  # noqa: F401
from tests.test_p93_invocation_auth import CID, TOOL, fixture_cap  # noqa: F401

P = Principal("investigation_runner.user", frozenset({"investigation:run"}))
ME = P.subject


def run_url(run_id):
    return f"/ecommerce/diagnostics/runs/{run_id}"


def get(world, run_id):
    return world.api.get(run_url(run_id), "investigation_runner").json()


def key(n):
    return {"Idempotency-Key": f"key-{n}-".ljust(20, "x")}


# =========================================================================================================== D4
def test_a_run_creation_failure_closes_the_decision_sends_nothing_and_the_authorisation_is_not_reusable(world, monkeypatch):
    d = admit(world)
    real = world.store.create
    monkeypatch.setattr(world.store, "create", lambda **kw: (_ for _ in ()).throw(StoreError("disk full")))
    r = start(world, d, headers=key(1))
    assert r.status_code == 503 and r.json()["error"]["code"] == "diagnostic_run_not_recorded"
    assert r.json()["error"]["details"]["authorisation_consumed"] is True
    assert world.fake.calls == [] and world.store.list_own(ME) == []                       # nothing sent, no half-recorded run
    assert world.gov._open[d].dispatched is True and world.gov._open[d].completed is True   # governance state matches reality
    monkeypatch.setattr(world.store, "create", real)
    again = start(world, d, headers=key(2))                                                # the same decision cannot be dispatched again
    assert again.status_code == 403 and again.json()["error"]["details"]["reason"] == "decision_completed"
    assert world.fake.calls == []
    # recovery: a fresh admission works end to end
    ok = start(world, admit(world), headers=key(3))
    assert ok.status_code == 202 and get(world, ok.json()["run_id"])["status"] == "completed" and len(world.fake.calls) == 1


def test_losing_the_cap_race_after_authorisation_closes_the_decision_and_tells_the_caller_it_is_consumed(world, monkeypatch):
    d = admit(world)
    monkeypatch.setattr(world.store, "create", lambda **kw: (_ for _ in ()).throw(RunConflict("too_many_active")))
    r = start(world, d, headers=key(1))
    body = r.json()["error"]["details"]
    assert r.status_code == 409 and body["reason"] == "too_many_active" and body["authorisation_consumed"] is True
    assert world.fake.calls == [] and world.gov._open[d].completed is True


def test_a_predictable_refusal_never_spends_the_authorisation_and_the_decision_stays_usable(world):
    svc = world.api.services.ecommerce_diagnostics
    d1, d2, d3 = admit(world, {"table": "a"}), admit(world, {"table": "b"}), admit(world, {"table": "c"})
    first, _ = svc.start(P, TOOL, d1, {"table": "a"})
    svc.start(P, TOOL, d2, {"table": "b"})
    r = start(world, d3, args={"table": "c"}, headers=key(1))
    assert r.status_code == 409 and r.json()["error"]["details"] == {"reason": "too_many_active", "authorisation_consumed": False}
    assert world.gov._open[d3].dispatched is False and world.gov._open[d3].completed is False
    world.store.fail(first["run_id"], "timeout")                                              # a slot frees
    ok = start(world, d3, args={"table": "c"}, headers=key(2))                                 # the SAME decision now works
    assert ok.status_code == 202


def test_a_duplicate_request_is_refused_before_any_authorisation_is_spent(world):
    svc = world.api.services.ecommerce_diagnostics
    d1, d2 = admit(world), admit(world)
    first, _ = svc.start(P, TOOL, d1, {"table": "orders"})                                     # still pending
    r = start(world, d2, headers=key(1))
    details = r.json()["error"]["details"]
    assert r.status_code == 409 and details["reason"] == "duplicate_active" and details["run_id"] == first["run_id"]
    assert details["authorisation_consumed"] is False and world.gov._open[d2].dispatched is False
    assert world.fake.calls == [] and len(world.store.list_own(ME)) == 1


def test_concurrent_dispatch_of_one_decision_creates_exactly_one_authorisation_and_one_run(world, monkeypatch):
    svc = world.api.services.ecommerce_diagnostics
    d = admit(world)
    minted = []
    real_sign = world.gov._ia_signer.sign
    monkeypatch.setattr(world.gov._ia_signer, "sign", lambda **kw: minted.append(1) or real_sign(**kw))
    barrier, results = threading.Barrier(12), []

    def go():
        barrier.wait()
        try:
            results.append(("ok", svc.start(P, TOOL, d, {"table": "orders"})[0]["run_id"]))
        except (DispatchRefused, RunConflict) as exc:
            results.append(("refused", getattr(exc, "reason", None) or exc.code))

    threads = [threading.Thread(target=go) for _ in range(12)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert sum(1 for kind, _ in results if kind == "ok") == 1 and len(results) == 12
    assert len(minted) == 1 and len(world.store.list_own(ME)) == 1 and world.fake.calls == []
    assert {v for k, v in results if k == "refused"} <= {"already_dispatched", "duplicate_active"}


def test_a_decision_cancelled_before_it_started_is_closed_not_left_open(world):
    d = admit(world)
    svc = world.api.services.ecommerce_diagnostics
    run, dispatch = svc.start(P, TOOL, d, {"table": "orders"})
    assert world.store.cancel(run["run_id"], ME) == "cancelled"
    svc.execute(run["run_id"], P, dispatch)
    assert world.fake.calls == [] and world.gov._open[d].completed is True
    assert svc.live_run_ids() == frozenset()


def test_the_authorisation_issue_is_still_refused_without_a_valid_admission(world):
    svc = world.api.services.ecommerce_diagnostics
    with pytest.raises(DispatchRefused) as e:
        svc.start(P, TOOL, "agd-" + "9" * 32, {"table": "orders"})
    assert e.value.reason == "unknown_decision" and world.fake.calls == []


# =========================================================================================================== D6
def running_worker(world, d, args=None):
    """Start a run and leave its worker blocked inside the service call (the 'running' case)."""
    world.fake.gate = threading.Event()
    svc = world.api.services.ecommerce_diagnostics
    run, dispatch = svc.start(P, TOOL, d, args or {"table": "orders"})
    worker = threading.Thread(target=svc.execute, args=(run["run_id"], P, dispatch), daemon=True)
    worker.start()
    assert world.fake.entered.wait(10)
    return svc, run["run_id"], worker


def test_cancelling_a_pending_run_is_confirmed_because_nothing_was_sent(world):
    svc = world.api.services.ecommerce_diagnostics
    run, _ = svc.start(P, TOOL, admit(world), {"table": "orders"})
    r = world.api.post(run_url(run["run_id"]) + "/cancel", "investigation_runner")
    assert r.status_code == 200 and r.json()["status"] == "failed" and r.json()["error_kind"] == "cancelled"
    assert r.json()["cancellation"] == "confirmed_before_start" and world.fake.calls == []


def test_cancelling_a_running_run_is_only_a_request_and_the_worker_stays_accounted_for(world):
    d = admit(world)
    svc, run_id, worker = running_worker(world, d)
    assert svc.live_run_ids() == {run_id}
    r = world.api.post(run_url(run_id) + "/cancel", "investigation_runner")
    assert r.status_code == 202                                                             # accepted, NOT done
    body = r.json()
    assert body["status"] == "running" and body["cancellation"] == "requested" and body["cancel_requested_at"] and body["completed_at"] is None
    assert world.api.post(run_url(run_id) + "/cancel", "investigation_runner").status_code == 202    # repeating it is harmless
    again = get(world, run_id)
    assert again["status"] == "running" and again["cancel_requested_at"] == body["cancel_requested_at"]     # first request time kept
    assert svc.live_run_ids() == {run_id} and len(world.fake.calls) == 1                    # the cancel route made no service call
    world.fake.gate.set()
    worker.join(20)
    assert not worker.is_alive() and svc.live_run_ids() == frozenset()
    final = get(world, run_id)
    assert final["status"] == "completed" and final["cancellation"] == "not_effective"      # the result arrived before the request could matter
    assert world.gov._open[d].completed is True


def test_a_worker_that_exits_without_a_result_after_a_cancel_request_is_recorded_as_cancelled(world):
    d = admit(world)
    svc, run_id, worker = running_worker(world, d)
    assert world.api.post(run_url(run_id) + "/cancel", "investigation_runner").status_code == 202
    world.fake.mode = "down"
    world.fake.gate.set()
    worker.join(20)
    final = get(world, run_id)
    assert final["status"] == "failed" and final["error_kind"] == "cancelled" and final["cancellation"] == "worker_exited"
    assert final["completed_at"] and "Nothing is claimed" in final["error_message"] and svc.live_run_ids() == frozenset()
    assert world.api.post(run_url(run_id) + "/cancel", "investigation_runner").status_code == 404      # finished: nothing left to cancel


def test_expiry_does_not_mark_a_live_worker_gone_and_the_slot_stays_held_until_it_exits(world):
    d = admit(world)
    svc, run_id, worker = running_worker(world, d)
    late = DiagnosticRunStore(world.store.database, clock=lambda: datetime.now(timezone.utc) + timedelta(minutes=10))
    assert late.expire_overdue(svc.live_run_ids()) == 0 and get(world, run_id)["status"] == "running"
    other = admit(world, {"table": "b"})
    second, _ = svc.start(P, TOOL, other, {"table": "b"})
    assert late.expire_overdue(svc.live_run_ids()) == 1                                    # the stuck PENDING run (no worker) does expire
    assert get(world, second["run_id"])["error_kind"] == "expired" and get(world, run_id)["status"] == "running"
    world.fake.gate.set()
    worker.join(20)
    assert get(world, run_id)["status"] == "completed"


def test_the_client_timeout_stays_below_the_run_deadline_and_a_timeout_fails_the_run_with_a_clear_message(world):
    assert client_mod.CONNECT_TIMEOUT + client_mod.READ_TIMEOUT < dr.DEADLINE.total_seconds()
    world.fake.mode = "timeout"
    r = start(world, admit(world), headers=key(1))
    run = get(world, r.json()["run_id"])
    assert run["status"] == "failed" and run["error_kind"] == "timeout" and "consumed" in run["error_message"]


def test_a_busy_service_is_reported_as_busy_and_the_authorisation_is_reported_consumed(world):
    world.fake.mode = "busy"
    d = admit(world)
    r = start(world, d, headers=key(1))
    run = get(world, r.json()["run_id"])
    assert run["status"] == "failed" and run["error_kind"] == "busy"
    assert "ONE diagnostic" in run["error_message"] and "consumed" in run["error_message"]
    world.fake.mode = "ok"
    assert start(world, d, headers=key(2)).status_code == 403                               # the same decision is not retried
    assert start(world, admit(world), headers=key(3)).status_code == 202                    # a new admission runs


def test_cancelling_never_reads_or_writes_anything_but_the_run_record(world):
    svc, run_id, worker = running_worker(world, admit(world))
    before = len(world.fake.calls)
    world.api.post(run_url(run_id) + "/cancel", "investigation_runner")
    assert len(world.fake.calls) == before                                                  # no request to the service, hence no query
    world.fake.gate.set()
    worker.join(20)
