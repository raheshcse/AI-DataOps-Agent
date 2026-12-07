"""V2: the lifecycle keeps the outcomes the brief requires apart, and never presents a non-success as success.

The logical vocabulary (``LOGICAL_STATES``) is part of the API/UI contract and is deliberately unchanged; what distinguishes the
finer outcomes is the stored status that ``logical_state`` always returns next to it. Only a verified execution is ``Succeeded``.
"""

import pytest

from app.recovery.lifecycle import logical_state

CASES = {  # name -> (recovery row, approval row, expected logical state, stored status shown beside it)
    "pending": ({"status": "awaiting_approval"}, {"status": "pending"}, "PendingReview", "awaiting_approval"),
    "approved": ({"status": "awaiting_approval"}, {"status": "approved"}, "Authorized", "awaiting_approval"),
    "denied_by_a_person": ({"status": "rejected"}, None, "Rejected", "rejected"),
    "denied_by_the_gates": ({"status": "denied_human_review"}, None, "Rejected", "denied_human_review"),
    "suspended": ({"status": "refused_suspended"}, None, "Rejected", "refused_suspended"),
    "suspended_by_violation": ({"status": "terminal_suspended"}, None, "Rejected", "terminal_suspended"),
    "executing": ({"status": "resuming"}, None, "Executing", "resuming"),
    "executed_and_verified": ({"status": "executed"}, None, "Succeeded", "executed"),
    "verification_failed": ({"status": "recovery_verification_failed"}, None, "Failed", "recovery_verification_failed"),
    "failed_before_any_effect": ({"status": "recovery_failed"}, None, "Failed", "recovery_failed"),
    "uncertain": ({"status": "recovery_uncertain"}, None, "OutcomeUnknown", "recovery_uncertain"),
    "unknown_after_governance_error": ({"status": "governance_error", "verified_outcome": "unknown"}, None, "OutcomeUnknown",
                                       "governance_error"),
    "governance_error": ({"status": "governance_error"}, None, "Failed", "governance_error"),
}


@pytest.mark.parametrize("name", list(CASES))
def test_each_outcome_maps_to_its_state_and_keeps_its_own_stored_status(name):
    recovery, approval, state, stored = CASES[name]
    result = logical_state(recovery, approval)
    assert result["state"] == state and result["stored_status"] == stored


def test_only_a_verified_execution_is_ever_succeeded_and_every_other_outcome_stays_distinguishable():
    succeeded = [n for n, (r, a, _s, _t) in CASES.items() if logical_state(r, a)["state"] == "Succeeded"]
    assert succeeded == ["executed_and_verified"]
    pairs = [(logical_state(r, a)["state"], logical_state(r, a)["stored_status"], logical_state(r, a)["note"])
             for r, a, _s, _t in CASES.values()]
    assert len(set(pairs)) == len(pairs)  # no two different outcomes are rendered identically
    for name in ("verification_failed", "uncertain", "unknown_after_governance_error", "governance_error", "suspended"):
        assert logical_state(*CASES[name][:2])["state"] not in ("Succeeded", "Authorized")


def test_an_unrecognised_stored_status_is_never_shown_as_success():
    assert logical_state({"status": "something_new"}, None)["state"] == "Failed"
