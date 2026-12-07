"""V2: ledger enforcement evidence (vsl-core 0.4.0 ``write_action`` / ``enforcement``).

What these prove: an executed recovery has exactly one action record, written after the gate-decision records of the same
decision, so vsl-core itself judges ``BEFORE_ACTION``; an outcome in which nothing was done has none; a failure to write the
record is reported honestly, never as a clean success and never retried; old-format ledgers stay readable and are never
reported as violations.
"""

import pytest
from vsl_core.ledger import JsonlLedgerStore, VerbaLedger

from app.governance import GovernanceConfigError, GovernanceRecorder
from app.governance import audit_cli
from app.governance import ledger_view as lv
from app.governance.vsl_compat import enforcement_by_decision
from tests.recovery_support import TOKENS, approve, make_env, prop, start
from tests.test_recovery_workflow import paused, resume


def actions(env):
    return [e for e in env.recorder.ledger.store.all_entries() if isinstance(e.payload.get("action"), dict)]


def gates(env):
    return [e for e in env.recorder.ledger.store.all_entries() if "primitive_name" in e.payload]


def by_outcome(env, outcome):
    return [e for e in env.recorder.ledger.store.all_entries() if e.payload.get("outcome") == outcome]


# --------------------------------------------------------------------------------------- the success path
def test_an_executed_recovery_has_one_action_record_after_every_allowing_gate_and_enforcement_is_before_action(tmp_path):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    done = resume(env, out)
    assert done.status == "executed" and env.executor.count == 1

    (action,) = actions(env)  # exactly one: no duplicate record
    attempt, = by_outcome(env, "recovery_attempt")
    assert action.payload["action"] == {"name": done.governance.action}
    assert action.payload["execution_result"] == "returned" and action.payload["request_id"] == out.request_id
    assert action.caused_by == attempt.entry_id
    decision = action.decision_id
    assert decision == attempt.decision_id and {g.decision_id for g in gates(env)} == {decision}
    assert all(g.payload["allowed"] is True and g.sequence < action.sequence for g in gates(env))
    assert env.recorder.enforcement(decision) == "BEFORE_ACTION"
    assert enforcement_by_decision(env.recorder.ledger.store.all_entries())[decision] == "BEFORE_ACTION"
    assert env.recorder.ledger.verify_integrity() and env.recorder.ledger.audit().all_passed
    assert by_outcome(env, "recovery_succeeded")[0].sequence > action.sequence  # the result record follows the effect record


def test_the_audit_cli_reports_enforcement_and_still_passes(tmp_path):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    resume(env, out)
    code, report = audit_cli.run_audit(env.ledger_path, None)
    assert code == 0 and report["enforcement"]["passed"] and report["enforcement"]["counts"]["BEFORE_ACTION"] == 1
    assert set(report["vsl_versions"]) == {"super-semantics-vsl", "vsl-langgraph"}


def test_the_explorer_summary_carries_the_same_enforcement_evidence(tmp_path):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    resume(env, out)
    snap, _ = lv.LedgerReader(env.ledger_path).snapshot()
    summary = lv.summary(snap)["enforcement"]
    assert summary["by_verdict"]["BEFORE_ACTION"] == 1 and summary["by_verdict"]["AFTER_ACTION"] == 0
    assert summary["after_action_decisions"] == [] and "NOT_OBSERVED" in summary["note"]


# ---------------------------------------------------------------- nothing was done => no action record
def test_denials_and_blocked_outcomes_never_write_an_action_record(tmp_path):
    # rejection, suspension, precondition failure, PreNode denial: the executor is never reached
    envr, outr = paused(tmp_path, name="r")
    envr.approvals.reject(outr.request_id, TOKENS["admin"], "no")
    assert resume(envr, outr).status == "rejected" and envr.executor.count == 0 and actions(envr) == []

    env, out = paused(tmp_path)
    env.recorder.mark_suspended_locally()
    approve(env, out.request_id)
    assert resume(env, out).status == "refused_suspended"
    assert env.executor.count == 0 and actions(env) == []

    env2 = make_env(tmp_path, name="b")
    out2 = start(env2, prop("remove_injected_condition", {"scenario_key": "duplicate-records"}))  # scenario not active
    approve(env2, out2.request_id)
    assert resume(env2, out2).status == "recovery_failed" and env2.executor.count == 0 and actions(env2) == []

    env3 = make_env(tmp_path, name="c")
    out3 = start(env3, prop(status="no_issue_found"))  # PreNode denial before any request exists
    assert out3.status != "executed" and env3.executor.count == 0 and actions(env3) == []
    for e in (envr, env, env2, env3):
        assert "AFTER_ACTION" not in set(enforcement_by_decision(e.recorder.ledger.store.all_entries()).values())


def test_a_duplicate_operation_is_blocked_without_a_second_effect_or_action_record(tmp_path):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    assert resume(env, out).status == "executed"
    for _ in range(3):
        again = resume(env, out)
        assert again.status == "approval_already_used" and env.executor.count == 1
    assert len(actions(env)) == 1


# ---------------------------------------------------------------------- unusual outcomes keep their meaning
def test_an_exception_during_execution_is_uncertain_has_one_action_record_and_is_not_retried(tmp_path):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    env.executor.fail_with = RuntimeError("boom")
    done = resume(env, out)
    assert done.status == "recovery_uncertain" and not done.executed and env.executor.count == 1
    (action,) = actions(env)
    assert action.payload["execution_result"] == "raised"  # the effect may have happened: the evidence says an attempt ran
    assert resume(env, out).status == "approval_already_used" and env.executor.count == 1 and len(actions(env)) == 1
    assert by_outcome(env, "recovery_escalated")  # a person takes over


def test_a_failed_postcondition_is_still_verification_failed_and_has_an_action_record(tmp_path):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    env.executor.skip_effect = True
    done = resume(env, out)
    assert done.status == "recovery_verification_failed" and not done.executed
    assert len(actions(env)) == 1 and env.recorder.enforcement(actions(env)[0].decision_id) == "BEFORE_ACTION"


# --------------------------------------------------------------------- the evidence cannot be written
def test_a_failed_action_record_after_a_verified_effect_is_never_a_clean_success_and_is_not_retried(tmp_path, monkeypatch):
    env, out = paused(tmp_path)
    approve(env, out.request_id)

    def refuse(**_kw):
        raise OSError("disk full")

    monkeypatch.setattr(env.recorder.ledger, "write_action", refuse)
    done = resume(env, out)
    assert done.status == "governance_error" and done.execution_status == "succeeded_unrecorded"
    assert "action_record_failed" in done.reasons and env.executor.count == 1  # the effect happened and the outcome says so
    assert done.status != "executed" and actions(env) == []
    assert resume(env, out).status == "approval_already_used" and env.executor.count == 1  # never retried


def test_a_failed_action_record_after_a_failed_verification_keeps_the_failure(tmp_path, monkeypatch):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    env.executor.skip_effect = True
    monkeypatch.setattr(env.recorder.ledger, "write_action", lambda **_kw: (_ for _ in ()).throw(OSError("x")))
    done = resume(env, out)
    assert done.status == "recovery_verification_failed" and "action_record_failed" in done.reasons and not done.executed


# ------------------------------------------------------------------------- violations are detectable
def test_an_action_recorded_without_an_allowing_gate_before_it_is_after_action_and_fails_the_audit(tmp_path):
    path = tmp_path / "forged.jsonl"
    ledger = VerbaLedger(JsonlLedgerStore(path, fsync=False))
    ledger.write_action(identity_key="dataops-agent-governance", action_name="rerun_pipeline", decision_id="dec-x")
    assert enforcement_by_decision(ledger.store.all_entries()) == {"dec-x": "AFTER_ACTION"}
    code, report = audit_cli.run_audit(path, None)
    assert code == 1 and report["enforcement"]["after_action"] == ["dec-x"] and not report["enforcement"]["passed"]


def test_a_denying_gate_followed_by_an_action_is_after_action(tmp_path):
    ledger = VerbaLedger(JsonlLedgerStore(tmp_path / "l.jsonl", fsync=False))
    ledger.write_gate_decision(identity_key="dataops-agent-governance", primitive_name="action_within_allowlist",
                               allowed=False, decision_id="dec-y")
    ledger.write_action(identity_key="dataops-agent-governance", action_name="rerun_pipeline", decision_id="dec-y")
    assert enforcement_by_decision(ledger.store.all_entries())["dec-y"] == "AFTER_ACTION"


# --------------------------------------------------------------- old ledgers and old Core are handled
def test_a_ledger_without_action_records_is_never_reported_as_a_violation(tmp_path):
    """Everything written by the previous version (gate decisions, no action records) must read as not-a-violation."""
    ledger = VerbaLedger(JsonlLedgerStore(tmp_path / "old.jsonl", fsync=False))
    ledger.write_gate_decision(identity_key="dataops-agent-governance", primitive_name="action_within_allowlist",
                               allowed=True, decision_id="dec-old")
    ledger.write_monitor(identity_key="dataops-agent-governance", decision_id="dec-old", drift_detected=False,
                         extra_payload={"outcome": "recovery_succeeded"})
    assert enforcement_by_decision(ledger.store.all_entries()).get("dec-old") in (None, "NOT_OBSERVED")
    code, report = audit_cli.run_audit(tmp_path / "old.jsonl", None)
    assert report["enforcement"]["passed"] and report["enforcement"]["counts"]["AFTER_ACTION"] == 0


def test_the_recorder_refuses_a_core_without_action_records(tmp_path):
    class OldCore:  # what vsl-core 0.2.0 offers: gate decisions, no action records or enforcement
        def write_gate_decision(self, **_kw):
            raise AssertionError("must not be reached")

    with pytest.raises(GovernanceConfigError) as exc:
        GovernanceRecorder(OldCore())  # type: ignore[arg-type]
    assert "write_action" in str(exc.value) and "0.4.0" in str(exc.value)
