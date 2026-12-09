"""Two-store reconciliation and sweeping for operation records (Phase 6 document 4 §8, document 5 §6; milestone 7.3).

Approvals and claims live in the approval store; operations live in the OperationsStore. They cannot be written in one
transaction, so writers always change the approval first. This reconciler brings each open operation in line with what
the approval store proves, and settles operations left behind by an interrupted process. Rules:

* It applies only transitions that are PROVABLE from stored facts, and only permitted ones (the store and its triggers
  refuse anything else).
* It never resolves UNCERTAIN: only a person may (HUM-006). It never retries or executes anything (INV-016).
* Every change is a conditional transition on the expected state and version, so running it twice, or two reconcilers at
  once, changes each operation at most once. A lost race is skipped, not retried.
* Before each change it records its intent in the governance ledger. If the ledger cannot record, the run stops and
  nothing further changes (fail closed).
* "Stale" means unchanged for ``stale_after`` (default 5 minutes, ten times the D21 30-second execution budget): only then
  is an operation in an in-flight state treated as interrupted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from app.governance.ledger import GovernanceLedgerError
from app.operations.states import (APPROVED, AUTHORISED, BLOCKED, CANCELLED, EXECUTING, EXPIRED, PENDING_APPROVAL, REJECTED,
                                   UNCERTAIN, VALIDATING, VERIFYING, InvalidTransition)
from app.persistence.database import StoreError
from app.persistence.operations import OperationRecordStore, StaleOperation
from app.recovery.approvals import ApprovalService

log = logging.getLogger(__name__)

ACTOR = "service:reconciler"
STALE_AFTER = timedelta(minutes=5)


@dataclass
class ReconcileReport:
    changed: list[tuple[str, str, str, str]] = field(default_factory=list)   # (operation_id, from, to, reason)
    skipped_concurrent: list[str] = field(default_factory=list)
    stopped: str | None = None                                             # set when the run stopped (fail closed)


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


class OperationReconciler:
    def __init__(self, approvals: ApprovalService, operations: OperationRecordStore, *, stale_after: timedelta = STALE_AFTER) -> None:
        self.approvals, self.operations, self.stale_after = approvals, operations, stale_after

    def run_once(self, limit: int = 500) -> ReconcileReport:
        report = ReconcileReport()
        for op in self.operations.open_operations(limit):
            try:
                plan = self._plan(op)
            except GovernanceLedgerError:
                report.stopped = "ledger_unavailable"
                return report
            if plan is None:
                continue
            try:
                self._apply(op, plan, report)
            except GovernanceLedgerError:
                report.stopped = "ledger_unavailable"
                return report
        return report

    # ------------------------------------------------------------------------------------------ decide
    def _plan(self, op: dict) -> list[tuple[str, str, dict[str, str] | None]] | None:
        """The transitions (to_state, reason, details) the stored facts prove for this operation, or None."""
        state = op["state"]
        if state == UNCERTAIN:
            return None  # a person decides (HUM-006)
        now = self.approvals.clock()
        stale = now - _parse(op["updated_at"]) >= self.stale_after
        if state in (EXECUTING, VERIFYING):
            return [(UNCERTAIN, "interrupted", {"uncertain_kind": "interrupted"})] if stale else None
        if state == VALIDATING:
            return [(BLOCKED, "interrupted_during_validation", None)] if stale else None
        rid = op["approval_request_id"]
        if state == AUTHORISED and not rid:
            if op["expires_at"] and now >= _parse(op["expires_at"]):
                return [(EXPIRED, "authorisation_past_expiry", None)]
            return None
        if not rid or state not in (PENDING_APPROVAL, APPROVED, AUTHORISED):
            return None
        approval = self.approvals.store.get(rid)
        if approval is None:
            return [(BLOCKED, "approval_record_missing", None)]
        if approval.status in ("pending", "approved") and self.approvals.expire_if_due(rid):
            approval = self.approvals.store.get(rid)
        status = approval.status if approval else "missing"
        if status == "rejected" and state == PENDING_APPROVAL:
            return [(REJECTED, "reconciled_approval_rejected", None)]
        if status == "cancelled":
            return [(CANCELLED, "reconciled_approval_cancelled", None)]
        if status == "expired":
            return [(EXPIRED, "reconciled_approval_expired", None)]
        if status == "approved" and state == PENDING_APPROVAL:
            verdict = self.approvals.check(rid)
            if verdict.state == "approved_valid":
                return [(APPROVED, "reconciled_approval_granted", None)]
            return [(BLOCKED, f"approval_{verdict.reason}"[:64], None)]
        if status == "consumed" and state in (APPROVED, AUTHORISED) and stale:
            if op["grant_id"]:  # an execution grant existed: the effect may have started
                return [(EXECUTING, "reconciled_execution_may_have_started", None),
                        (UNCERTAIN, "interrupted", {"uncertain_kind": "interrupted"})]
            return [(BLOCKED, "interrupted_before_grant", None)]
        if status == "approved" and state == APPROVED and stale and self.approvals.store.claim_state(rid) == "claimed":
            return [(BLOCKED, "interrupted_before_consume", None)]  # claimed, never spent: nothing ran
        return None

    # ------------------------------------------------------------------------------------------ apply
    def _apply(self, op: dict, plan: list[tuple[str, str, dict[str, str] | None]], report: ReconcileReport) -> None:
        current = op
        for to_state, reason, details in plan:
            self.approvals.recorder.monitor(decision_id=op["operation_id"], drift=False, outcome="operation_reconciliation",
                                            operation_id=op["operation_id"], from_state=current["state"],
                                            intended_to_state=to_state, reason=reason)
            previous = current["state"]
            try:
                current = self.operations.transition(op["operation_id"], to_state=to_state, reason=reason, actor=ACTOR,
                                                     expected_state=current["state"], expected_version=current["version"],
                                                     details=details)
            except (StaleOperation, InvalidTransition, StoreError) as exc:
                log.info("reconciliation_skipped", extra={"operation_id": op["operation_id"], "error": type(exc).__name__})
                report.skipped_concurrent.append(op["operation_id"])
                return
            report.changed.append((op["operation_id"], previous, to_state, reason))
            if reason == "interrupted_before_consume" and op["approval_request_id"]:
                self.approvals.store.finish_claim(op["approval_request_id"], "released", datetime.now(timezone.utc).isoformat())
            if to_state == UNCERTAIN and op["approval_request_id"]:
                self.approvals.store.mark_claim_uncertain(op["approval_request_id"], datetime.now(timezone.utc).isoformat())
