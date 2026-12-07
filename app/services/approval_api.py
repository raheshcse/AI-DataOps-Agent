"""Approval queue, v2 decisions and cancellation for the API (Phase 7 milestone 7.2; Phase 6 documents 1 and 8).

Coordinates ``ApprovalService`` (the only owner of approval state, sealing and separation of duties) with the operation
record store. It never executes anything: a v2 decision moves the operation to APPROVED or REJECTED and stops there; the
Governance Gateway (milestone 7.4) starts execution later. The existing v1 recovery path is not handled here (D14).

Write order across the two stores is always: approval first (the authoritative single-use fact), then the operation
transition. If the second write fails, the approval stands and the operation is left for the reconciler (milestone 7.3);
the response shows the operation as actually stored.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Iterable

from app.api.v1.permissions import api_permissions
from app.operations.states import APPROVED, AUTHORISED, CANCELLED, PENDING_APPROVAL, PROPOSED, REJECTED, VALIDATING
from app.persistence.database import StoreError
from app.persistence.operations import OperationNotFound, OperationRecordStore, StaleOperation
from app.operations.states import InvalidTransition
from app.recovery.approval_integrity import has_reserved_prefix
from app.recovery.approvals import STATUSES, ApprovalDenied, ApprovalRecord, ApprovalService, BindingV2

log = logging.getLogger(__name__)

MASK = "***"
DECIDE_PERMISSION = "approval:decide"
CANCELLABLE_STATES = frozenset({PROPOSED, VALIDATING, AUTHORISED, PENDING_APPROVAL, APPROVED})
QUEUE_RISK_CLASSES = frozenset({"LOW", "MODERATE", "HIGH"})


class OperationCannotBeCancelled(Exception):
    def __init__(self, state: str) -> None:
        super().__init__(state)
        self.state = state


def may_see_values(roles: Iterable[str]) -> bool:
    """OD6-05: only callers who may decide approvals see parameter values and before-images."""
    return DECIDE_PERMISSION in api_permissions(roles)


def mask(value: Any) -> Any:
    """Keep the shape (keys, list lengths), hide every value."""
    if isinstance(value, dict):
        return {k: mask(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask(v) for v in value]
    return MASK


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


class ApprovalApiService:
    def __init__(self, approvals: ApprovalService, operations: OperationRecordStore | None) -> None:
        self.approvals, self.operations = approvals, operations

    # ------------------------------------------------------------------------------------------ views
    def approval_item(self, record: ApprovalRecord, *, full: bool) -> dict[str, Any]:
        now = self.approvals.clock()
        bound = self.approvals.store.get_binding_v2(record.request_id)
        expires = _parse(record.expires_at)
        expired = record.status in ("pending", "approved") and now >= expires
        b = bound.binding if bound else None
        return {
            "request_id": record.request_id, "digest_version": 2 if bound else 1, "operation_id": bound.operation_id if bound else None,
            "incident_id": record.incident_id, "action_type": record.action_type, "status": record.status,
            "effective_status": "expired" if expired else record.status,
            "risk_class": bound.risk_class if bound else None, "risk_label": record.risk,
            "policy_set_version": bound.policy_set_version if bound else None,
            "environment": dict(b["environment"]) if b else None, "target": dict(b["target"]) if b else record.target,
            "requested_by": record.requested_by, "on_behalf_of": bound.on_behalf_of if bound else None,
            "reason": record.reason, "expected_effect": record.expected_effect, "evidence_refs": list(record.evidence_refs),
            "report_status": record.report_status,
            "parameters": dict(record.parameters) if full else mask(dict(record.parameters)), "parameters_masked": not full,
            "created_at": record.created_at, "expires_at": record.expires_at,
            "seconds_remaining": max(0, int((expires - now).total_seconds())) if not expired else 0,
            "decided_by": record.decided_by, "decision_reason": record.decision_reason,
        }

    def operation_item(self, op: dict[str, Any], *, full: bool) -> dict[str, Any]:
        approval_status = None
        if op.get("approval_request_id"):
            rec = self.approvals.store.get(op["approval_request_id"])
            approval_status = rec.status if rec else None
        return {
            "operation_id": op["operation_id"], "kind": op["kind"], "action_type": op["action_type"], "state": op["state"],
            "state_reason": op["state_reason"], "version": op["version"], "risk_class": op["risk_class"],
            "risk_rule": op["risk_rule"], "policy_set_version": op["policy_set_version"],
            "environment": {"id": op["environment_id"], "class": op["environment_class"]}, "target": op["target"] or {},
            "parameters": (op["parameters"] or {}) if full else mask(op["parameters"] or {}), "parameters_masked": not full,
            "evidence_refs": op["evidence_refs"] or [], "requested_by": op["requested_by"], "on_behalf_of": op["on_behalf_of"],
            "incident_id": op["incident_id"], "approval_request_id": op["approval_request_id"], "approval_status": approval_status,
            "execution_status": op["execution_status"], "verification_status": op["verification_status"],
            "uncertain_kind": op["uncertain_kind"], "ledger_commit_state": op["ledger_commit_state"],
            "created_at": op["created_at"], "updated_at": op["updated_at"], "completed_at": op["completed_at"],
            "expires_at": op["expires_at"],
        }

    def queue(self, *, full: bool, status: str = "pending", risk_class: str | None = None, environment_id: str | None = None,
              action_type: str | None = None, limit: int = 25, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        if status not in STATUSES or (risk_class is not None and risk_class not in QUEUE_RISK_CLASSES):
            raise ApprovalDenied("invalid_filter")
        selected: list[tuple[ApprovalRecord, BindingV2 | None]] = []
        for record in self.approvals.store.list(status):
            if action_type is not None and record.action_type != action_type:
                continue
            bound = self.approvals.store.get_binding_v2(record.request_id)
            if risk_class is not None and (bound is None or bound.risk_class != risk_class):
                continue
            if environment_id is not None and (bound is None or bound.binding["environment"]["id"] != environment_id):
                continue
            selected.append((record, bound))
        selected.sort(key=lambda pair: (pair[0].expires_at, pair[0].request_id))
        page = selected[offset:offset + limit]
        return [self.approval_item(rec, full=full) for rec, _ in page], len(selected)

    # ------------------------------------------------------------------------------------------ actions
    def decide(self, request_id: str, decision: str, credential: object, reason: str) -> tuple[ApprovalRecord, dict[str, Any] | None]:
        """Decide a v2 approval. Records the decision (ApprovalService checks permission, separation, digest and expiry) and
        moves the linked operation out of PENDING_APPROVAL. Never executes."""
        if not self.approvals.is_v2(request_id):
            raise ApprovalDenied("not_a_v2_approval")
        record = (self.approvals.approve if decision == "approve" else self.approvals.reject)(request_id, credential, reason)
        target = APPROVED if record.status == "approved" else REJECTED
        return record, self._move_linked_operation(record, {PENDING_APPROVAL}, target, f"approval_{record.status}")

    def cancel_approval(self, request_id: str, credential: object, reason: str) -> tuple[ApprovalRecord, dict[str, Any] | None]:
        record = self.approvals.cancel_v2(request_id, credential, reason)
        return record, self._move_linked_operation(record, set(CANCELLABLE_STATES), CANCELLED, "approval_cancelled")

    def cancel_operation(self, operation_id: str, *, subject: str, credential: object,
                         reason: str) -> tuple[ApprovalRecord | None, dict[str, Any]]:
        """Cancel an operation before any execution claim. If it has an open approval, that approval is cancelled first
        (with ApprovalService's own permission rules); otherwise the cancellation is recorded in the ledger first."""
        ops = self._ops()
        op = ops.get(operation_id)
        if op is None:
            raise OperationNotFound(operation_id)
        if op["state"] not in CANCELLABLE_STATES or op["claim_id"] or op["grant_id"]:
            raise OperationCannotBeCancelled(op["state"])
        if op["approval_request_id"]:
            approval = self.approvals.store.get(op["approval_request_id"])
            if approval is not None and approval.status in ("pending", "approved"):
                record, moved = self.cancel_approval(op["approval_request_id"], credential, reason)
                return record, moved or ops.get(operation_id)  # type: ignore[return-value]
        if has_reserved_prefix(subject):
            raise ApprovalDenied("not_permitted")
        self.approvals.recorder.monitor(decision_id=operation_id, drift=False, outcome="operation_cancelled",
                                        operation_id=operation_id, actor=subject, previous_state=op["state"])
        moved = ops.transition(operation_id, to_state=CANCELLED, reason="operation_cancelled", actor=subject,
                               expected_state=op["state"], expected_version=op["version"])
        return None, moved

    # ------------------------------------------------------------------------------------------ helpers
    def _ops(self) -> OperationRecordStore:
        if self.operations is None:
            raise StoreError("operations_unavailable")
        return self.operations

    def _move_linked_operation(self, record: ApprovalRecord, allowed_from: set[str], to_state: str,
                               reason: str) -> dict[str, Any] | None:
        if self.operations is None:
            return None
        bound = self.approvals.store.get_binding_v2(record.request_id)
        op = self.operations.get_by_approval(record.request_id) or (self.operations.get(bound.operation_id) if bound else None)
        if op is None or op["state"] not in allowed_from:
            return op
        actor = record.decided_by or "service:approvals"
        try:
            return self.operations.transition(op["operation_id"], to_state=to_state, reason=reason, actor=actor,
                                              expected_state=op["state"], expected_version=op["version"])
        except (StaleOperation, InvalidTransition, StoreError) as exc:  # approval stands; the reconciler (7.3) settles it
            log.warning("operation_sync_pending", extra={"operation_id": op["operation_id"], "request_id": record.request_id,
                                                        "error": type(exc).__name__})
            return self.operations.get(op["operation_id"])


__all__ = ["ApprovalApiService", "OperationCannotBeCancelled", "mask", "may_see_values"]
