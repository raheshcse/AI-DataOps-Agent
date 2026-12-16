"""Phase 7.9: what really happens when a writer outlives its execution budget.

``GovernedExecutionService._deliver`` runs the writer on a ``ThreadPoolExecutor`` thread and waits ``budget`` seconds for
its future. A Python future timeout does NOT cancel the thread: the writer keeps running and may still COMMIT after the
operation was marked UNCERTAIN. These tests pin that down with a deterministic gated test double (an ``Event``, not a sleep
race) and assert the safety properties the design actually provides:

* the operation is UNCERTAIN, never SUCCEEDED/FAILED, and a late commit changes none of the records;
* the target barrier (INV-016) holds while the writer thread is still running AND after it has finished, because only a
  person may leave UNCERTAIN (HUM-006): the reconciler never resolves it and nothing retries;
* the probe attached to the UNCERTAIN record is evidence only and can be stale (it said "absent", the row changed later).

What this does NOT show, and the documentation must say: a late commit is NOT written to the ledger by the application, and
the real writer must therefore cancel or fence the statement SERVER-SIDE before the real writer may be enabled.
Everything here uses test doubles; no database is touched.
"""

from __future__ import annotations

import threading
import time

from app.gateway.policy_set import Limits, PolicySet
from app.services.operation_reconciler import OperationReconciler
from tests.gateway_support import SEED_ROWS, make_gateway_env, params


class GatedWriter:
    """TEST DOUBLE. Redeems the grant at once (as a real writer would before sending the statement), then blocks until
    ``release`` is set, then applies the change through the in-memory writer. Records that it finished."""

    def __init__(self, inner) -> None:
        self.inner = inner
        self.identity = inner.identity
        self.release = threading.Event()
        self.finished = threading.Event()
        self.calls = 0

    def readiness(self):
        return self.inner.readiness()

    def apply(self, grant, plan, *, redeem, budget):
        self.calls += 1
        assert redeem(str(grant["grant_id"]))          # the single-use grant is spent BEFORE the stall
        assert self.release.wait(30), "the test never released the writer"
        try:
            return self.inner.apply(grant, plan, redeem=lambda _grant_id: True, budget=budget)
        finally:
            self.finished.set()


def writer_threads_alive() -> bool:
    return any(t.name.startswith("governed-write") and t.is_alive() for t in threading.enumerate())


def wait_until(predicate, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def stalled(tmp_path):
    """An environment whose writer stalls past a 1 second budget. Returns (env, gate, decision, outcome)."""
    env = make_gateway_env(tmp_path, policy=PolicySet(limits=Limits(execution_budget_seconds=1)))
    gate = GatedWriter(env.writer)
    env.execution.writer = gate
    decision = env.approved_operation()
    outcome = env.run(decision.operation_id)
    return env, gate, decision, outcome


def release_and_finish(gate) -> None:
    gate.release.set()
    assert gate.finished.wait(10), "the writer never finished"
    assert wait_until(lambda: not writer_threads_alive()), "the writer thread did not exit"


def test_a_timed_out_writer_is_uncertain_while_its_thread_is_still_running(tmp_path):
    env, gate, decision, out = stalled(tmp_path)
    try:
        op = env.op(decision.operation_id)
        assert out.state == "UNCERTAIN" and out.outcome != "succeeded"
        assert op["failure_code"] == "execution_budget_exceeded" and op["uncertain_kind"] == "interrupted"
        assert op["execution_status"] == "unknown"
        assert writer_threads_alive() and not gate.finished.is_set()    # the timeout did NOT stop the writer
        assert env.target.commits == 0                                  # ... and it has not committed yet
        assert env.base.approvals.store.claim_state(decision.approval_request_id) == "uncertain"
    finally:
        release_and_finish(gate)


def test_a_late_commit_after_the_timeout_changes_no_record_and_never_becomes_success(tmp_path):
    env, gate, decision, out = stalled(tmp_path)
    try:
        before_op, before_events = env.op(decision.operation_id), env.events()
        probe = [e.payload.get("probe") for e in env.base.recorder._entries() if e.payload.get("event") == "EV-20"]
        assert probe == ["absent"]                                       # what the read-only probe saw at timeout
    finally:
        release_and_finish(gate)
    # The writer committed AFTER the operation was declared UNCERTAIN: a timeout is not a cancellation.
    assert env.target.commits == 1 and gate.calls == 1
    assert env.target.snapshot()["1"][0] != SEED_ROWS["1"]
    after_op = env.op(decision.operation_id)
    assert after_op["state"] == "UNCERTAIN" and after_op["version"] == before_op["version"]   # nothing moved it
    assert after_op["state"] not in ("SUCCEEDED", "FAILED")
    assert env.base.approvals.store.claim_state(decision.approval_request_id) == "uncertain"
    # LIMITATION (documented): the application does not record the late completion. The probe in the ledger is stale
    # ("absent") although the row changed; only a person comparing the real target can resolve it.
    assert env.events() == before_events


def test_the_target_barrier_holds_during_and_after_a_late_commit(tmp_path):
    env, gate, decision, out = stalled(tmp_path)
    second = env.approved_operation(params(keys=(3,), new={"status": "closed"}, before={"3": {"status": "active"}}))
    try:
        assert env.run(second.operation_id).reasons == ("target_busy",)   # writer thread still running
        assert env.op(second.operation_id)["state"] == "BLOCKED" and env.target.commits == 0
    finally:
        release_and_finish(gate)
    third = env.approved_operation(params(keys=(5,)))                     # a fresh request AFTER the writer has finished
    assert env.run(third.operation_id).reasons == ("target_busy",)        # still held until a person resolves the first
    assert env.op(third.operation_id)["state"] == "BLOCKED"
    assert env.target.commits == 1 and gate.calls == 1                    # only the first operation ever wrote


def test_the_reconciler_never_resolves_an_uncertain_operation_even_after_the_late_commit(tmp_path):
    env, gate, decision, out = stalled(tmp_path)
    reconciler = OperationReconciler(env.base.approvals, env.operations)
    try:
        assert decision.operation_id not in [c[0] for c in reconciler.run_once().changed]
    finally:
        release_and_finish(gate)
    report = reconciler.run_once()
    assert decision.operation_id not in [c[0] for c in report.changed]
    assert env.op(decision.operation_id)["state"] == "UNCERTAIN"


def test_nothing_retries_the_execution_after_a_timeout(tmp_path):
    env, gate, decision, out = stalled(tmp_path)
    try:
        again = env.run(decision.operation_id)
        assert again.outcome == "refused"
        assert gate.calls == 1                                             # no second writer invocation
    finally:
        release_and_finish(gate)
    assert env.run(decision.operation_id).outcome == "refused"
    assert env.target.commits == 1 and gate.calls == 1
