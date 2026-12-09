"""Read-only view of existing v1 recoveries in the fourteen operation states (OD6-12, owner-approved: no shadow rows).

Nothing is written. The mapping follows Phase 6 document 4 §9 with one refinement: a ``governance_error`` that followed a
possible or verified effect is UNCERTAIN (never FAILED or SUCCEEDED), and an unrecognised stored status is UNCERTAIN, so
the view never reports a better outcome than the stored evidence supports (LIFE-007).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

BLOCKED_STATUSES = frozenset({"blocked", "recovery_blocked", "action_rejected", "refused_suspended", "terminal_suspended",
                              "approval_invalid", "approval_already_used"})


def operation_state_for_recovery(recovery: dict[str, Any], approval: dict[str, Any] | None,
                                 now: datetime | None = None) -> dict[str, str]:
    """``{state, reason, exactness}`` for one recovery row and its approval summary (``exactness``: direct, derived or
    approximate, as in app/recovery/lifecycle.py)."""
    status = str(recovery.get("status", ""))
    execution = str(recovery.get("execution_status", ""))
    verified = str(recovery.get("verified_outcome", ""))
    if status == "awaiting_approval":
        approval_status = (approval or {}).get("status")
        expires = (approval or {}).get("expires_at")
        if now is not None and expires and approval_status in ("pending", "approved") and \
                now.strftime("%Y-%m-%dT%H:%M:%S.%fZ") >= str(expires):
            return _r("EXPIRED", "approval_past_expiry", "derived")
        if approval_status == "approved":
            return _r("APPROVED", "approved_not_yet_used", "derived")
        return _r("PENDING_APPROVAL", "awaiting_approval", "direct")
    if status == "resuming":
        return _r("EXECUTING", "resuming", "direct")
    if status == "executed":
        return _r("SUCCEEDED", "postcondition_verified", "direct")
    if status == "recovery_uncertain":
        return _r("UNCERTAIN", "recovery_uncertain", "direct")
    if status == "governance_error":
        if execution in ("executed", "succeeded_unrecorded", "uncertain") or verified in ("verified", "unknown"):
            kind = "unrecorded_success" if execution == "succeeded_unrecorded" else "effect_possible"
            return _r("UNCERTAIN", f"governance_error_after_{kind}", "approximate")
        return _r("FAILED", "governance_error_before_effect", "approximate")
    if status == "recovery_failed":
        return _r("FAILED", "failed_before_effect", "direct")
    if status == "recovery_verification_failed":
        return _r("FAILED", "verification_failed", "approximate")
    if status in ("rejected", "denied_human_review"):
        return _r("REJECTED", status, "direct")
    if status in BLOCKED_STATUSES:
        return _r("BLOCKED", status, "approximate")
    if status == "cancelled":
        return _r("CANCELLED", status, "direct")
    if status == "expired":
        return _r("EXPIRED", status, "direct")
    return _r("UNCERTAIN", "unrecognised_stored_status", "approximate")


def _r(state: str, reason: str, exactness: str) -> dict[str, str]:
    return {"state": state, "reason": reason, "exactness": exactness}
