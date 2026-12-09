# Milestone 7.3 — Operation lifecycle and reconciliation: completion report

**Project:** VSL-Governed DataOps Platform · **Phase:** 7 · **Date:** 2026-12-07 · **Status: Testing** (implemented and
verified on Linux; Windows full suite pending, together with Milestones 7.1 and 7.2).

## 1. Objective and initial state

Complete the operation lifecycle: the state model, guarded transitions, event history and triggers already existed from
Milestone 7.1. Missing were reconciliation between the two stores, sweeping of interrupted and expired operations, and a
view of the existing recovery path (OD6-12).

## 2. Owner decisions applied

| Decision | Applied as |
|---|---|
| OD6-12 | Read-only mapping of v1 recoveries to the operation states; **no shadow rows** |
| (7.2) write order | Approval first, operation second; the reconciler settles any gap |

## 3. Architecture

* **`OperationReconciler`** (`app/services/operation_reconciler.py`). For every open operation it applies only transitions
  that the stored facts prove, through the guarded store:

| Stored facts | Transition | Reason code |
|---|---|---|
| Approval approved and still valid; operation `PENDING_APPROVAL` | → `APPROVED` | `reconciled_approval_granted` |
| Approval approved but no longer valid | → `BLOCKED` | `approval_<check reason>` |
| Approval rejected | → `REJECTED` | `reconciled_approval_rejected` |
| Approval cancelled | → `CANCELLED` | `reconciled_approval_cancelled` |
| Approval past expiry (marked `expired` and recorded) | → `EXPIRED` | `reconciled_approval_expired` |
| Approval record missing | → `BLOCKED` | `approval_record_missing` |
| Approval consumed, no grant, stale | → `BLOCKED` | `interrupted_before_grant` |
| Approval consumed, grant issued, stale | → `EXECUTING` → `UNCERTAIN` | `interrupted` |
| Claim held, approval not spent, stale | → `BLOCKED`, claim released | `interrupted_before_consume` |
| `EXECUTING` or `VERIFYING`, stale | → `UNCERTAIN` (claim marked uncertain) | `interrupted` |
| `VALIDATING`, stale | → `BLOCKED` | `interrupted_during_validation` |
| `AUTHORISED` without approval, past expiry | → `EXPIRED` | `authorisation_past_expiry` |
| `UNCERTAIN` | **never changed** (only a person, HUM-006) | — |

  "Stale" = unchanged for 5 minutes (ten times the D21 30-second budget). Every change records its intent in the ledger
  first (`operation_reconciliation`); if the ledger is unavailable the run stops and nothing further changes. Transitions
  are conditional on state and version, so re-runs and concurrent reconcilers change each operation once. No retry, no
  execution.
* **`ApprovalService.expire_if_due`**: marks a v2 request `expired` once past expiry and records `approval_expired`; never
  for v1 approvals (D14) or a request with an execution claim; reverted if the ledger cannot record it.
* **Store**: `open_operations`; `transition(..., details=...)` may also set only `uncertain_kind`, `execution_status`,
  `verification_status` or `failure_code`, each from a closed set.
* **Start-up pass**: `build_services` runs one reconciliation after approvals are configured; a storage or ledger failure
  leaves records unchanged and is recorded in `Services.notes` (it never disables approvals or recovery).
* **Recovery view (OD6-12)**: `app/operations/recovery_mapping.py` and `GET /operations/recoveries/{recovery_id}`
  (`operation:read`). Refinement of Phase 6 document 4 §9: any `governance_error` after a possible or verified effect, and
  any unrecognised status, maps to `UNCERTAIN`, never `FAILED` or `SUCCEEDED`. Nothing is written.

## 4. Files

Created: `app/services/operation_reconciler.py`, `app/operations/recovery_mapping.py`,
`tests/test_p7_3_operation_lifecycle.py`, this report. Modified: `app/persistence/operations.py`,
`app/recovery/approvals.py` (`expire_if_due` only), `app/services/container.py` (start-up pass),
`app/api/v1/routes/operations.py` (recovery view), `app/api/v1/schemas.py` (`RecoveryOperationViewOut`). No migration.
Backups: `_milestone73_backups/source-before-7.3/`.

## 5. Security implications

No new state-changing route (T-18 unchanged). The reconciler cannot approve, execute or resolve uncertainty; it applies
only permitted transitions through the triggers' guard; it fails closed on ledger loss. The view is read-only.

## 6. Tests

| Command (`PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`) | Result |
|---|---|
| `python -m pytest -q tests/test_p7_3_operation_lifecycle.py` | 37 passed |
| Full suite, 6 batches of 99 files (excluding `test_db_setup.py`) plus `test_db_setup.py` without the 3 tree scans | **2,564 passed, 9 skipped, 1 failed** (the classified pre-existing snapshot failure) |

Covered: each reconciliation rule; re-run is a no-op; two concurrent reconcilers change each operation once; staleness
thresholds; UNCERTAIN and terminal states untouched; ledger failure stops the run with no change; start-up pass notes a
ledger failure; closed transition details; v1 approvals never expired by the sweeper; the recovery view for 15 stored
statuses; the view route, its permission and that nothing is written. Real `data/` unchanged across every batch.

## 7. Acceptance

| Criterion | Status |
|---|---|
| Operations cannot enter invalid states | Met (code check, conditional update, database triggers) |
| Reconciliation repeatable and safe | Met |
| Interrupted workflows recover per approved policy (uncertain never retried or auto-resolved) | Met |
| Audit trail | Met (ledger intent + local events) |
| Windows verification | Pending (T5b) |

## 8. Next milestone

7.4 Governance Gateway. Decisions available: OD-02 (code-defined policy set), OD-03 (D21 and existing defaults). No
further decision needed to start.
