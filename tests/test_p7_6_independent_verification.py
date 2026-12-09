"""Milestone 7.6: independent verification. TEST DOUBLES only: the verifier is ``SimulatedReadOnlyVerifier`` on its own
read-only handle; the real verifier identity (F4) is not approved and ``UnavailableVerifier`` can never pass.

The rule under test: an operation is SUCCEEDED only if an independent verifier, with an identity different from the
writer's, read the target after the commit and found exactly the approved effect. The writer's own claim never counts."""

import pytest

from app.gateway.real import UnavailableVerifier
from app.gateway.verification import (FAILED, INCONCLUSIVE, PASSED, UNAVAILABLE, TargetRef, VerificationOutcome,
                                      VerificationRequest, VerificationService, VerifierReport, settle)
from tests.gateway_support import make_gateway_env, params


def test_the_executors_success_claim_alone_never_makes_success(tmp_path):
    env = make_gateway_env(tmp_path, writer_mode="claim_success_no_effect")  # a lying executor
    d = env.approved_operation()
    out = env.run(d.operation_id)
    op = env.op(d.operation_id)
    assert out.state == "UNCERTAIN" and op["uncertain_kind"] == "verification_mismatch"
    assert op["failure_code"] == "effect_absent_after_commit" and op["verification_status"] == "failed"
    assert op["execution_status"] == "committed"  # what the writer said is recorded, but it is not the outcome


def test_a_partial_effect_is_detected(tmp_path):
    env = make_gateway_env(tmp_path, writer_mode="partial")
    d = env.approved_operation(params(keys=(1, 2)))
    out = env.run(d.operation_id)
    assert out.state == "UNCERTAIN" and env.op(d.operation_id)["uncertain_kind"] == "verification_mismatch"
    findings = [e.payload.get("findings") for e in env.base.recorder._entries() if e.payload.get("event") == "EV-18"]
    assert findings == [["field_not_updated"]]


def test_an_unexpected_change_to_another_column_is_detected(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    original = env.writer.apply

    def apply_and_touch(grant, plan, **kw):
        result = original(grant, plan, **kw)
        env.target.interfere("1", "region", "us")  # a column outside the permitted set changed
        return result

    env.writer.apply = apply_and_touch
    out = env.run(d.operation_id)
    assert out.state == "UNCERTAIN"
    findings = [e.payload.get("findings") for e in env.base.recorder._entries() if e.payload.get("event") == "EV-18"]
    assert findings == [["other_columns_changed"]]


def test_a_missing_key_after_commit_is_detected(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    original = env.writer.apply

    def apply_and_duplicate(grant, plan, **kw):
        result = original(grant, plan, **kw)
        env.target.duplicate("1")
        return result

    env.writer.apply = apply_and_duplicate
    out = env.run(d.operation_id)
    assert out.state == "UNCERTAIN"
    assert [e.payload.get("findings") for e in env.base.recorder._entries()
            if e.payload.get("event") == "EV-18"] == [["key_duplicated"]]


def test_an_unavailable_verifier_after_a_commit_is_uncertain_after_bounded_retries(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.verifier.mode = "unavailable"  # ready at G7, then the connection fails after the write
    out = env.run(d.operation_id)
    op = env.op(d.operation_id)
    assert out.state == "UNCERTAIN" and op["uncertain_kind"] == "verification_unavailable"
    assert op["verification_status"] == "unavailable" and env.verifier.calls == 3  # read-only: retried, at most 3 times
    assert env.target.commits == 1  # the write is not retried


def test_a_flaky_verifier_passes_within_the_retry_bound(tmp_path):
    env = make_gateway_env(tmp_path, verifier_mode="flaky:2")
    d = env.approved_operation()
    out = env.run(d.operation_id)
    assert out.state == "SUCCEEDED" and env.verifier.calls == 3


def test_a_verifier_with_the_writers_identity_is_not_independent(tmp_path):
    env = make_gateway_env(tmp_path, verifier_identity="svc-dataops-writer-sim")
    d = env.approved_operation()
    out = env.run(d.operation_id)
    assert out.state == "UNCERTAIN" and env.op(d.operation_id)["verification_status"] == "inconclusive"


def test_a_verifier_that_is_not_ready_blocks_before_anything_is_spent(tmp_path):
    env = make_gateway_env(tmp_path, verifier_mode="not_ready")
    d = env.approved_operation()
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and "verifier_unavailable" in out.reasons and env.target.commits == 0


def test_the_production_verifier_can_never_pass():
    v = UnavailableVerifier()
    assert v.readiness()
    service = VerificationService(v)
    request = VerificationRequest("op-x", TargetRef("e", "d", "s", "t"), "k", ("1",), {"a": 1}, {"1": {"a": 0}}, {"1": "x"})
    out = service.verify(request, executor_identity="writer")
    assert out.status == UNAVAILABLE and out.attempts == 3


class _Fixed:
    def __init__(self, report=None, identity="verifier", error=None):
        self.report, self.identity, self.error = report, identity, error

    def readiness(self):
        return ()

    def probe(self, *a):
        return {}

    def check(self, request):
        if self.error:
            raise self.error
        return self.report


def _report(status=PASSED, identity="verifier", effect="applied"):
    return VerifierReport(status, () if status == PASSED else ("x",), "d" * 64, 1, identity, effect)


@pytest.mark.parametrize("executor,verification,state,kind", [
    ("committed", VerificationOutcome(PASSED, _report(), 1, "passed"), "SUCCEEDED", None),
    ("committed", VerificationOutcome(FAILED, _report(FAILED, effect="absent"), 1, "failed"), "UNCERTAIN", "verification_mismatch"),
    ("committed", VerificationOutcome(FAILED, _report(FAILED, effect="other"), 1, "failed"), "UNCERTAIN", "verification_mismatch"),
    ("committed", VerificationOutcome(INCONCLUSIVE, None, 1, "x"), "UNCERTAIN", "verification_unavailable"),
    ("committed", VerificationOutcome(UNAVAILABLE, None, 3, "x"), "UNCERTAIN", "verification_unavailable"),
    ("committed", VerificationOutcome(PASSED, _report(), 1, "passed", independent=False), "UNCERTAIN", "verification_unavailable"),
    ("committed", None, "UNCERTAIN", "verification_unavailable"),
    ("rolled_back", None, "FAILED", None),
    ("unknown", VerificationOutcome(PASSED, _report(), 1, "passed"), "UNCERTAIN", "interrupted"),
])
def test_the_outcome_table(executor, verification, state, kind):
    got_state, got_kind, _ = settle(executor, verification)
    assert (got_state, got_kind) == (state, kind)


def test_a_verifier_reporting_under_another_identity_is_not_trusted():
    service = VerificationService(_Fixed(_report(identity="someone-else")))
    request = VerificationRequest("op-x", TargetRef("e", "d", "s", "t"), "k", ("1",), {"a": 1}, {"1": {"a": 0}}, {"1": "x"})
    out = service.verify(request, executor_identity="writer")
    assert out.status == INCONCLUSIVE and not out.independent


def test_a_verifier_fault_is_unavailable_never_a_pass():
    service = VerificationService(_Fixed(error=RuntimeError("driver bug")), attempts=2)
    request = VerificationRequest("op-x", TargetRef("e", "d", "s", "t"), "k", ("1",), {"a": 1}, {"1": {"a": 0}}, {"1": "x"})
    out = service.verify(request, executor_identity="writer")
    assert out.status == UNAVAILABLE and out.attempts == 2 and out.reason.startswith("verifier_error")
