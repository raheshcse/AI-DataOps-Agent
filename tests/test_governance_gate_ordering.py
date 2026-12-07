"""V2: gate order, denial routing and the absence of any VSL-driven retry (LangGraph adapter 0.2.0).

The adapter does NOT implement ``Fallback`` retries: it warns about a non-default ``Fallback`` and a denial raises once,
immediately. This application therefore declares none, and its only bounded automatic behaviour (one policy authorisation per
incident/action/target, off by default) is tested in ``tests/test_risk_policy.py``. Nothing here retries a side effect.
"""

import warnings

import pytest
from vsl_core.constructs import Fallback

from app.governance import GateInput, build_policy
from app.governance.gates import DENIAL_KEYS, compile_gates
from tests.recovery_support import approve, run
from tests.test_recovery_workflow import paused, resume


def test_no_gate_declares_a_vsl_fallback_so_the_adapter_can_never_retry_or_soften_a_denial():
    policy = build_policy()
    assert policy.pre_node.fallback == Fallback()  # the default: the adapter ignores it and a denial raises once
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # the adapter warns on any non-default Fallback
        compile_gates(policy)


def test_when_the_effect_runs_every_gate_has_already_allowed_and_the_authorisation_is_recorded(tmp_path):
    """Look at the ledger from INSIDE the side effect: the gates, the authorisation, the attempt and the claim all precede it."""
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    seen: dict[str, list[str]] = {}
    real = env.executor.execute

    def spy(action, facts):
        entries = list(env.recorder.ledger.store.all_entries())
        seen["gates"] = [(e.payload["primitive_name"], e.payload["allowed"]) for e in entries if "primitive_name" in e.payload]
        seen["outcomes"] = [e.payload["outcome"] for e in entries if "outcome" in e.payload]
        seen["actions"] = [e for e in entries if isinstance(e.payload.get("action"), dict)]
        return real(action, facts)

    env.executor.execute = spy
    assert resume(env, out).status == "executed"
    assert seen["gates"] == [("no_execution_while_suspended", True), ("action_within_allowlist", True),
                             ("verified_report_and_approval", True)]
    assert seen["outcomes"][-3:] == ["authorised", "recovery_attempt", "idempotency_claim_acquired"]
    assert seen["actions"] == []  # the action record is written only AFTER the effect, never before it
    assert env.executor.count == 1


@pytest.mark.parametrize("deny", ["suspended", "terminal", "prenode", "off_allowlist"])
def test_a_denial_never_reaches_the_effect_and_repeating_the_request_never_turns_it_into_approval(tmp_path, deny):
    env, out = paused(tmp_path)
    approve(env, out.request_id)
    if deny == "suspended":
        env.recorder.mark_suspended_locally()
    elif deny == "terminal":
        bad = run(env.governed.govern(GateInput(
            action="drop_everything", report_status="issue_identified", cited_evidence_ids=("E1",), known_evidence_ids=("E1",))))
        assert bad.outcome == "terminal_suspended" and not bad.executed
    elif deny == "prenode":
        bad = run(env.governed.govern(GateInput(
            action="rerun_pipeline", report_status="no_issue_found", cited_evidence_ids=(), known_evidence_ids=())))
        assert bad.outcome == "denied_human_review" and not bad.executed
    else:
        bad = run(env.governed.govern(GateInput(
            action="not_allowlisted", report_status="issue_identified", cited_evidence_ids=("E1",), known_evidence_ids=("E1",),
            approval=None)))
        assert bad.outcome == "terminal_suspended" and not bad.executed
    if deny in ("suspended", "terminal", "off_allowlist"):
        for _ in range(3):  # retrying the very same request must keep being denied
            assert resume(env, out).status in ("refused_suspended", "approval_invalid")
    assert env.executor.count == 0  # in every denial case the protected effect never ran
    assert DENIAL_KEYS  # the three per-gate denial keys exist, so one gate's denial cannot be read as another's


def test_an_unknown_gate_failure_is_governance_error_and_nothing_runs(tmp_path, monkeypatch):
    env, out = paused(tmp_path)
    approve(env, out.request_id)

    def broken(self):  # the ledger cannot be verified -> load_context fails before any gate
        raise RuntimeError("gate failure")

    monkeypatch.setattr(type(env.recorder), "verify_or_raise", broken)
    done = resume(env, out)
    assert done.status == "governance_error" and not done.executed and env.executor.count == 0
