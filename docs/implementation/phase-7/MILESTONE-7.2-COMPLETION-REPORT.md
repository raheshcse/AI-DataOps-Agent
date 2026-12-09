# Milestone 7.2 — Approval service and API: completion report

**Project:** VSL-Governed DataOps Platform · **Phase:** 7 · **Date:** 2026-12-07

**Status: IMPLEMENTED AND TESTED ON LINUX. Awaiting owner review and the Windows full-suite run.** Milestone 7.3 has not
started. Milestone 7.1 is also still open on one item: the Windows full suite (its first run stopped at 56%).

## 1. Owner decisions applied (2026-12-07)

| Decision | Applied as |
|---|---|
| OD6-03 role assignment | `approval:list`: recovery_approver, recovery_admin, viewer, api_reader. `approval:cancel`: recovery_approver, recovery_admin (and a requester on their own v2 request, enforced in the service). `operation:read`: api_reader, viewer, investigator, operator, recovery_approver, recovery_admin. `operation:propose` and `recovery:reconcile`: not assigned |
| OD6-05 masking | Every queue entry visible to `approval:list` holders; parameter values masked (keys kept, values `***`) unless the caller holds `approval:decide` |
| Migration 4 | Table `api_idempotency_keys` in the OperationsStore database, 48-hour retention |
| 7.2 ahead of the Gateway | Accepted: routes are exercised by tests until Milestone 7.4 produces real v2 approvals |
| T-18 route pin | Updated exactly: the two cancel routes added to the pinned set and the operations route module added to the modules scanned |

## 2. What was built

| Route (Phase 6 id) | Permission | Behaviour |
|---|---|---|
| `GET /approvals` (E05) | `approval:list` | Queue: v1 and v2 approvals, oldest expiry first; filters `status`, `risk_class`, `environment_id`, `action_type`; paging 1 to 100; derived `effective_status` = expired past expiry; masking per OD6-05 |
| `GET /approvals/{request_id}` (E06) | `approval:read` | **Unchanged** (existing response model kept; v2 detail is served by E04) |
| `POST /approvals/{request_id}/decision` (E07) | `approval:decide` + action permission | v2 request: records the decision, moves the operation `PENDING_APPROVAL → APPROVED/REJECTED`, returns `executed: false`; needs `Idempotency-Key`. **v1 request: exactly the existing behaviour (D14)**, no key needed |
| `POST /approvals/{request_id}/cancel` (E08) | `approval:cancel` | v2 only (v1 → 409 `not_available_for_v1`); never after an execution claim; operation → `CANCELLED`; ledger event before the change stands; `Idempotency-Key` |
| `GET /operations` (E03), `GET /operations/{id}` (E02) | `operation:read` | Stored state and reason only; masking per OD6-05 |
| `GET /operations/{id}/approval` (E04) | `approval:read` | v2 approval detail for the operation |
| `POST /operations/{id}/cancel` (E09) | `approval:cancel` | Before any claim or grant; with an open approval it cancels through E08's rules, otherwise records `operation_cancelled` in the ledger first (503 and no change if that fails); `Idempotency-Key` |

**Not built in 7.2 (by scope):** proposal creation (7.4), reconciliation route (7.6), execution, verification and evidence views (7.5 to 7.7), frontend (7.8).

## 3. Approval security

* **Approval is separate from execution.** No 7.2 code path calls the recovery service, runner or executor (verified by
  search and by T-18's `.execute(` check). Tests assert the executor count stays 0 after a v2 approval.
* **Separation of duties** remains inside `ApprovalService` (7.1). The API returns 403 with `requester_cannot_approve`,
  `instructing_person_cannot_approve` or `agent_cannot_approve` (these three codes were added to `denial_status`; every
  existing code keeps its status).
* **Crash consistency fixed.** A v2 approval's status and its seal are now written in one transaction
  (`decide_v2_atomic`); a ledger failure reverts both together (`revert_v2_decision`). The 7.1 two-step helpers were
  removed. Tests inject a failure in the second write and a ledger failure, and prove nothing partial remains.
* **Idempotency.** Same key, same body: the stored response with `Idempotent-Replay: true`. Same key, different body:
  `409 idempotency_conflict`. Only successful responses are stored; a refused request changed nothing and re-evaluates.
  Rows are never deleted (the persistence static rule); a row past 48 hours is replaced on reuse.
* **Two-store order.** Approval first, then the operation transition. If the second write fails the approval stands and
  the response shows the operation as stored; the reconciler (Milestone 7.3) settles it.

## 4. Database changes

Migration 4 (additive): `api_idempotency_keys` (caller, route, idempotency_key, request_digest, status_code,
response_json, created_at; primary key on the first three; index on created_at). Migrations 1 to 3 unchanged. Starting the
application will apply migrations 2, 3 and 4 to `data/operations.sqlite3` (after the Windows recovery already done) and
add `approval_bindings_v2` to the approval store. Keep the `data/` backup.

## 5. Files

| File | Change |
|---|---|
| `app/recovery/approvals.py` | Atomic v2 decide and revert; `is_v2`; `cancel_v2`; two-step seal helpers removed |
| `app/persistence/database.py` | Migration 4 |
| `app/persistence/operations.py` | `get_by_approval`, `count` |
| `app/persistence/idempotency.py` | New |
| `app/services/approval_api.py` | New: queue, masking, v2 decide, cancel, operation sync |
| `app/services/container.py` | `operations` and `idempotency` on `Services`, built from the same database |
| `app/services/recoveries.py` | `denial_status`: three separation codes map to 403 |
| `app/api/v1/idempotency.py` | New |
| `app/api/v1/routes/approvals.py` | E05, E08, v2 branch of E07 |
| `app/api/v1/routes/operations.py` | New: E02, E03, E04, E09 |
| `app/api/v1/schemas.py` | New models (additive): `ApprovalItemOut`, `OperationOut`, `V2DecisionOut`, `CancelIn`, `CancelOut` |
| `app/api/v1/permissions.py`, `app/api/v1/app.py` | OD6-03 permissions; operations router registered |
| `tests/test_p7_2_approval_api.py` | New (30 tests) |
| `tests/test_governance_acceptance.py` | T-18 pin updated as approved |
| `tests/test_p7_operation_record.py`, `tests/test_p7_migration3_protective_triggers.py` | Hard-coded latest version replaced by `LATEST_VERSION`; migration-3 assertions unchanged |

Unchanged: `app/recovery/auth.py`, the recovery workflow, runner and action catalogue, `.env`, allow-lists, SQL Server,
identities, immudb, dependencies. Backups: `_milestone72_backups/source-before-7.2/` (outer folder, SHA256SUMS.txt).

## 6. Tests (Linux, Python 3.10.12, `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`)

| Run | Result |
|---|---|
| `tests/test_p7_2_approval_api.py` | 30 passed |
| Focused and related suites (Milestone 7.1 and 7.2 files, persistence, API v1, API governance, recovery approvals and static, openapi, database explorer, ledger API) | 456 passed |
| Full suite, 6 batches of 98 files (excluding `test_db_setup.py`) plus `test_db_setup.py` without the 3 tree scans | **2,527 passed, 9 skipped, 1 failed** |
| Failure | Pre-existing: `test_simulation_catalogue_intact.py::test_the_eleven_simulation_tools_are_unchanged` (missing snapshot) |
| Real `data/` | Combined SHA-256 identical before and after every batch |

The 30 new tests cover: the exact OD6-03 assignment; queue contents, masking, permissions, filters, paging and derived
expiry; detail; v2 approve and reject without execution; requester and instructing-person refusal through the API; the
decide-permission gate; expiry; Idempotency-Key required, replay and conflict; idempotency retention; v1 route unchanged;
cancel rules (permission, v1 refused, after consumption refused); operation cancel with ledger-first and ledger failure;
operation routes; atomic decision under an injected write failure, ledger-failure revert and a pre-sealed request; and
migration 4.

## 7. Acceptance criteria (plan §5)

| # | Criterion | Status |
|---|---|---|
| 1 | Routes enforce OD6-03; masking per OD6-05 | Met |
| 2 | v2 decision never executes; v1 decision unchanged | Met |
| 3 | Self-approval refused through the API with reason codes | Met |
| 4 | v2 seal and status atomic | Met |
| 5 | Idempotency per key; conflict on a different body | Met |
| 6 | Existing tests unchanged and passing; real `data/` untouched | Met on Linux (T-18 changed only as approved); **Windows full suite pending** |
| 7 | No SQL Server, identity, permission, `.env`, dependency, immudb or allow-list change | Met |

## 8. Open items

1. **Windows full suite** (covers Milestones 7.1 and 7.2): run the T5b command given in chat; it writes
   `_milestone71_windows_checks/results/T5b_full_suite_verbose.log` and `T5b_exit.txt`.
2. Milestone 7.3 needs OD6-12 (recovery shadow records) before that part is built.
3. Directive received truncated after its governance boundaries; any further constraints in the missing part are not
   reflected here.
