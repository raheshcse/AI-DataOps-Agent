# Phase 7 — Milestone 7.1 report: approval security foundation

**Project:** VSL-Governed DataOps Platform · **Phase:** 7 of 10 · **Milestone:** 7.1 · **Date:** 2026-12-06

**Status: IMPLEMENTED AND TESTED. NOT DECLARED COMPLETE.** The code and its tests are done and the existing suite still
passes. Two acceptance criteria need an owner action before the milestone can be closed (§12): the state of the real
`data/operations.sqlite3` after a test run (§9), and three tests that must be run on Windows. Milestone 7.2 has not started.

Companion: [Implementation readiness report](PHASE-7-IMPLEMENTATION-READINESS.md).

## 1. Summary

| Part | Result |
|---|---|
| A. Requester-is-not-approver | Enforced in `ApprovalService` at decision, check and consumption. Covers the requester, the person who instructed the agent, agent and service principals, and unauthorised identities |
| B. Approval digest v2 | Closed 20-field binding, NFC canonical form, domain-separated SHA-256, HMAC seal with a key id, verification, invalidation, atomic single use. v1 untouched; existing recovery approvals stay v1 |
| C. Operation record | Migration 2 in `OperationsStore`: `operations`, `operation_events`, `operation_allowed_transitions`, indexes, seven triggers. Store with create, get, list, events, guarded transitions and approval association |
| Tests | 101 new tests, all pass. Existing suite unchanged and passing apart from one pre-existing failure |

## 2. Architecture followed

Phase 6 documents 2 (identity), 3 (digest v2) and 4 (operation record), with owner decisions OD6-01 (keep stores
separate), the migration-runner fix (CF7-01) and the D14 recovery stance (CF7-02). D10 to D26 are unchanged.

## 3. Existing components reused (not duplicated)

`ApprovalService` and `SqliteApprovalStore` (extended additively), `ApprovalSigner` (same key, new v2 method),
`canonical_json`, `evidence_digest`, `idempotency_key`, the existing `Authenticator` and permission tables,
`GovernanceRecorder` for the request event, `OperationsDatabase` and its migration runner, and the existing test helpers
in `tests/recovery_support.py`.

## 4. New modules

| Module | Purpose |
|---|---|
| `app/recovery/approval_integrity.py` | Pure functions: v2 schema, canonical form, digest, key id, seal body, separation rule, binding verification and change reasons |
| `app/operations/states.py` | The 14 states and 27 permitted transitions |
| `app/operations/model.py` | `NewOperation` input and its validation; server-generated `op-` ids |
| `app/operations/__init__.py` | Package exports |
| `app/persistence/operations.py` | `OperationRecordStore` |

## 5. Database changes

| Store | Change | When it applies |
|---|---|---|
| Approval store (`data/approvals.sqlite3` by default) | New additive table `approval_bindings_v2` (`CREATE TABLE IF NOT EXISTS`, the store's existing convention). No existing column or row changes | When the application next starts |
| `OperationsStore` (`data/operations.sqlite3` by default) | Migration 2: three new tables, eight indexes, seven triggers. No existing table changes. Migration 1 is unchanged | When the application next starts, **or when `tests/test_phase11_openapi.py` runs** (§9) |

A database at version 2 cannot be opened by the previous code (`database_newer_than_application`). Rolling back the
code after migration 2 has run therefore needs the database restored from a backup taken before.

Deviation from Phase 6 document 4 §7: there are no "no delete" triggers, because an existing static test forbids the word
DELETE in persistence SQL (CF7-04). Removing an operation is still refused through the foreign key from its history rows.

## 6. API changes

None. No route, schema or permission table was changed. The v2 service methods exist for the Governance Gateway; no route
calls them yet (Milestone 7.2).

## 7. Approval security improvements

| Control | Before | After |
|---|---|---|
| Requester approves own request | Allowed | Refused: `requester_cannot_approve` (also for reject) |
| Instructing person approves | Not recorded | Refused for v2 approvals: `instructing_person_cannot_approve` |
| Agent or service principal decides | Only `policy:` refused | `agent:`, `service:` and `policy:` refused (`not_permitted`). The dev authenticator cannot issue such subjects anyway |
| Rule re-checked at use | No | `check()` and therefore `consume()` and `consume_v2()` re-apply it from stored data |
| Comparison | — | NFC, trimmed, case-folded subjects |
| Refusal evidence | Existing `approval_attempt_refused` | Same event, new reason codes |

## 8. Digest v2 details

* **Binding fields (20):** `v`, `operation_id`, `kind`, `action_type`, `environment{id,class}`, `target{server_ref,database,schema,table}`, `scope{permitted_fields,key_columns,key_values}`, `parameters`, `expected_before_digest`, `evidence_refs`, `evidence_set_digest`, `report_status`, `risk_class`, `risk_rule`, `risk_policy_version`, `policy_set_version`, `policy_set_digest`, `requester{subject,kind,on_behalf_of}`, `expires_at`, `idempotency_key`.
* **Refused:** unknown or missing fields, floats, CRITICAL or UNKNOWN risk, any environment class other than `non_production_approved`, agent requesters without `agent:`, people with a reserved prefix, duplicate set entries, malformed identifiers.
* **Digest:** `sha256(b"vsl.approval.digest.v2\n" + canonical_json)`.
* **Seal:** HMAC-SHA256 with the existing approval signing key over `{v, kid, request_id, operation_id, binding_digest, risk_class, policy_set_version, approver, decided_at, expires_at, decision}`. `kid` is derived from the key, so no configuration changed. A seal with an unknown `kid` fails closed.
* **Creation:** `ApprovalService.create_request_v2` checks the binding against the validated catalogue action and the evidence digest, limits expiry to at most 24 hours, records `approval_requested` with `digest_version`, `binding_digest_v2`, `operation_id`, `risk_class` and `policy_set_version`, and stores the request and its binding in one transaction. It accepts `recovery_action` only; `database_update` returns `kind_not_available` until the Gateway milestones. Nothing in the existing workflow calls it.
* **Verification:** `check()` recomputes the v2 digest, checks that copied columns agree with the binding, and verifies the v2 seal. `consume_v2()` also checks the active policy set (version and digest), the expected digest and operation id, and, when given, the operation rebuilt from current state. Reasons: `binding_mismatch`, `seal_invalid`, `expired`, `policy_set_changed`, `target_changed`, `parameters_changed`, `risk_class_changed`, `evidence_changed`.
* **Single use:** one conditional `UPDATE` that also re-asserts the v2 predicates. The v1 `consume()` refuses a v2 approval (`digest_v2_requires_consume_v2`).
* **Known limit:** the policy-principal path (`authorise_by_policy`) does not write a v2 seal, so a v2 approval authorised by policy is unusable (fails closed). LOW autonomy for v2 belongs to Milestone 7.4.

## 9. Incident during testing: the real operations database

`tests/conftest.py` clears `DATABASE_URL`, so `tests/test_phase11_openapi.py` (existing) starts the application on the
repository's real `data/operations.sqlite3`. After migration 2 existed, running that test tried to apply migration 2 to
the real database. On the Linux-to-Windows folder mount used for testing, SQLite could not complete the write and left a
rollback journal, `data/operations.sqlite3-journal`.

What was verified:

* A copy of the database and its journal was taken before anything else opened them. SQLite's recovery on that copy gives
  a database that passes `integrity_check`, is at schema version 1 and keeps its data (1 incident, 2 investigations).
* The real files have not changed since that copy (checksums re-verified after every later run).
* Migration 2 applied cleanly to a copy of the recovered database on a normal filesystem, and the test passes there.
* `data/approvals.sqlite3` and `data/governance_ledger.jsonl` (0 bytes) were not touched.

**What to do (owner):** do **not** delete the journal file on its own. Copy `data/` as a backup first. The next time the
application or that test opens the database on Windows, SQLite rolls the journal back automatically and migration 2 is then
applied, as designed. If you do not want migration 2 applied yet, do not start the application or run that test until the
milestone is reviewed. Recommended: isolate that test so it uses a temporary database (a test change needing your approval).

## 10. Files

| File | Change |
|---|---|
| `app/recovery/approvals.py` | Modified (additive: imports, v2 seal, side table, store methods, `create_request` split into `_new_record` and `_register` with identical v1 behaviour, `create_request_v2`, separation checks, v2 checks, `consume_v2`) |
| `app/persistence/database.py` | Modified (migration 2 appended; `_split` keeps trigger bodies whole) |
| `app/recovery/approval_integrity.py`, `app/operations/__init__.py`, `app/operations/states.py`, `app/operations/model.py`, `app/persistence/operations.py` | New |
| `tests/test_p7_approval_separation.py` (17), `tests/test_p7_digest_v2.py` (42), `tests/test_p7_operation_record.py` (42) | New |
| This report and the readiness report | New |
| `data/operations.sqlite3`, `data/operations.sqlite3-journal` | Touched by a test run (§9) |
| `app/recovery/__pycache__/approval_integrity.cpython-310.pyc` | Bytecode cache written once by an import check |

No file was deleted. No existing test or fixture was edited. No dependency, `.env`, configuration, allow-list, SQL Server
identity, permission or immudb change was made.

## 11. Tests executed

| Run | Result |
|---|---|
| New tests (3 files) | 101 passed |
| Approval, recovery, governance idempotency, expiry and persistence suites | 409 passed together with the new tests |
| Full suite, in batches, after the change | 2,467 passed and 9 skipped on the repository; 1 more passed on a writable copy (§9) |
| Failures | 1 pre-existing (missing `tests/data/sim_mcp_catalogue.json`). `test_phase11_openapi.py::test_documenting_does_not_change_routing_or_auth` fails on the mount because the real database cannot be written there, and passes on a writable copy |
| Not run here | 3 tree-scanning tests in `test_db_setup.py` (time limit on the mount). Run on Windows |

Two defects found by the existing suite were fixed in the implementation, not in the tests: a broad exception handler
forbidden by `test_recovery_static.py`, and protective triggers containing a word forbidden by `test_api_persistence.py`.

## 12. Acceptance criteria

| # | Criterion | Status |
|---|---|---|
| 1 | Requester and instructing-person separation enforced server-side | Met |
| 2 | Digest v2 matches the Phase 6 specification | Met (side table instead of columns, CF7-07) |
| 3 | Modified or expired operations rejected | Met |
| 4 | Replay prevented | Met |
| 5 | Existing recovery compatibility preserved | Met (existing suites unchanged and passing) |
| 6 | Operation record per the approved persistence design | Met, with the CF7-04 deviation |
| 7 | Migrations tested | Met (fresh, upgrade from version 1 with data, idempotent, failure rolls back) |
| 8 | Focused tests pass | Met |
| 9 | Relevant regression tests pass | **Partly**: one test passes only off the mount; 3 tests must run on Windows |
| 10 | No tests or fixtures weakened | Met |
| 11 | No unauthorised database, identity, permission or runtime change | **Not cleanly met**: the real operations database was touched by a test run (§9). Data verified recoverable and unchanged |
| 12 | Changed files documented | Met |
| 13 | Blockers reported | Met |

## 13. Outstanding decisions and risks

* CF7-04: allow protective `BEFORE DELETE` triggers by amending a static test, or accept foreign-key protection.
* CF7-05: isolate `test_phase11_openapi.py` from the real data folder.
* CF7-02: the existing recovery path does not record the instructing operator.
* All open items in the readiness report §3.
* Risk: starting the application applies migration 2 and the new approval table to local stores; back up `data/` first.

## 14. Recommended next step

Review this report, resolve §9 on Windows, decide CF7-04 and CF7-05, and run the three `test_db_setup.py` tests on Windows.
Then close Milestone 7.1 and authorise Milestone 7.2 (approval service and API), which needs OD6-03 and OD6-05.

## 15. Roadmap

| Phase | Subject | Status |
|---|---|---|
| 0 | Transformation briefing | Complete |
| 1 | Existing system assessment | Complete |
| 2 | UI/UX design | Approved |
| 3 | Agent architecture | Approved |
| 4 | MCP tool architecture | Approved |
| 5 | VSL governance and policy framework | Design complete |
| 6 | Human approval and governed execution | Design complete |
| 7 | Platform implementation | In progress: Milestone 7.1 implemented and tested, awaiting owner review |
| 8 | End-to-end integration | Pending |
| 9 | Security and quality assurance | Pending |
| 10 | Documentation and delivery | Pending |
