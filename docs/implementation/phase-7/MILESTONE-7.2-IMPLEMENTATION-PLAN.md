# Milestone 7.2 — Approval service and API: implementation plan

**Project:** VSL-Governed DataOps Platform · **Phase:** 7 · **Date:** 2026-12-07 · **Status:** PLAN ONLY. Not started.
Milestone 7.2 starts only after Milestone 7.1 is closed and the decisions in §2 are made.

Design references: Phase 6 documents 1 (approval architecture), 2 (identity), 3 (digest v2) and 8 (API contracts E01 to E13).

## 1. Scope

| In scope | Out of scope (later milestone) |
|---|---|
| E05 approval queue `GET /approvals` with paging, filters and masking | E01 proposal creation (Gateway, 7.4) |
| E04 / E06 approval detail with v2 fields (additive response) | E13 reconciliation route (7.6, needs OD6-06, OD6-10) |
| E07 decision route: v2 approvals decided without any execution; v1 recovery behaviour unchanged (D14) | E10 to E12 execution, verification and evidence views (7.5 to 7.7) |
| E08 cancel approval, E09 cancel operation (before any claim) | Database-update action and its permission (7.4 / 7.5) |
| E02 / E03 operation retrieval and listing | Policy-principal v2 sealing (7.4) |
| `Idempotency-Key` on the mutating routes (E07 to E09) | Any SQL Server, identity, immudb or allow-list change |
| Atomic v2 decision (fixes the 7.1 seal-before-status crash gap) | Frontend (7.8) |

## 2. Owner decisions required before coding

| ID | Decision | Blocks | Recommendation |
|---|---|---|---|
| OD6-03 | Role assignment for `approval:list`, `approval:cancel`, `operation:read` (and later `operation:propose`, `recovery:reconcile`) | Route permissions | `approval:list`: `recovery_approver`, `recovery_admin`, `viewer`, `api_reader`. `approval:cancel`: `recovery_approver`, `recovery_admin`, plus the requester for their own request (service rule). `operation:read`: all current read roles. `operation:propose` and `recovery:reconcile`: not assigned in 7.2 |
| OD6-05 | Queue visibility and masking | E05 response | Everyone with `approval:list` sees every entry. Approver roles see full parameters; read-only roles see action, class, environment, target names, requester, expiry and status, with parameter values and before-images masked |
| OD6-04 | May human roles propose database updates directly? | Not 7.2 (E01 is 7.4); recorded so 7.4 is not blocked later | Agent service principal only in the first release |
| D7.2-A | Storage of `Idempotency-Key` records: a new table `api_idempotency_keys` in the OperationsStore database (migration 4, additive) | E07 to E09 replay protection | Approve migration 4 (key, caller subject, route, request digest, stored response, created_at; unique on caller, route and key; 48-hour retention) |
| D7.2-B | Until the Gateway exists (7.4), nothing in the application creates v2 approvals or operation records, so the new routes return data created by tests only | Usefulness of 7.2 on its own | Accept: 7.2 delivers the tested API foundation; real traffic arrives with 7.4 |

## 3. Technical design notes (no owner decision needed)

* **Atomic v2 decision.** The approval row and its v2 binding live in the same SQLite file, so the v2 seal and the status
  change are written in one `BEGIN IMMEDIATE` transaction (new store method). This removes the 7.1 crash window in which a
  seal could exist on a still-pending request. The v1 path is untouched.
* **No inline execution.** For a request with a v2 binding, `POST /approvals/{id}/decision` records the decision, moves the
  linked operation `PENDING_APPROVAL → APPROVED` (or `REJECTED`) and returns. `RecoveryService.decide` is only used for
  requests linked to a recovery, exactly as today.
* **Two-store order.** Approval first (authoritative single-use fact), then the operation transition; a failure between them
  is left for the 7.3 reconciler, which can prove it from stored facts (Phase 6 document 4 §8).
* **Separation of duties** stays in `ApprovalService` (7.1); the API never decides it.
* **Errors** use the existing `ErrorOut` shape and reason codes (`requester_cannot_approve`, `instructing_person_cannot_approve`,
  `not_permitted`, `expired`, `not_pending`, `binding_mismatch`, `invalid_state`, `idempotency_conflict`).

## 4. Affected files (expected)

| File | Change |
|---|---|
| `app/recovery/approvals.py` | Atomic v2 decide; cancel rules for v2 (no claim, requester may cancel own) |
| `app/api/v1/routes/approvals.py` | E05, E08; E07 v2 branch; E06 additive fields |
| `app/api/v1/routes/operations.py` | New: E02, E03, E09 |
| `app/api/v1/schemas.py`, `app/api/v1/mappers.py` | New response models (additive) |
| `app/api/v1/permissions.py` | New permission names per OD6-03 |
| `app/services/container.py` | Wire `OperationRecordStore` |
| `app/persistence/database.py` | Migration 4 if D7.2-A is approved |
| `tests/test_p7_2_*.py` | New tests: Phase 6 TA-01 to TA-14 as applicable to 7.2, masking, permissions, idempotency, crash consistency, v1 route unchanged |

## 5. Acceptance criteria

1. Queue, detail, decision and cancel routes enforce the OD6-03 permissions; masking follows OD6-05.
2. A v2 approval decision never executes anything; the existing v1 recovery decision behaves exactly as before.
3. Requester, instructing person and agent self-approval are refused through the API (403 with reason codes).
4. The v2 seal and status are written atomically (crash-injection test).
5. Mutating routes are idempotent per `Idempotency-Key`; a different body under the same key is `409`.
6. Existing tests unchanged and passing; the real `data/` files are never opened by tests.
7. No SQL Server, identity, permission, `.env`, dependency, immudb or allow-list change.
