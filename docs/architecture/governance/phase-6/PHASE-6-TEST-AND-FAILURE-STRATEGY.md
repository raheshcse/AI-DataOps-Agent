# Phase 6 — Test and failure strategy

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 9 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · **9. Test and failure strategy** · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** Workstream 6.8. The test and failure strategy for the Phase 6 design: approval, execution and security tests, the test levels, the fakes and fault injection, and the rules that protect the existing tests. No test is written or run in Phase 6.

---

## 1. Principles

1. **Existing tests are preserved.** The suites named in V-29 and every other existing test stay as they are. They are never deleted, weakened, regenerated or edited to pass. New behaviour gets new test modules. A new test that contradicts an existing one is a design conflict to report, not a reason to change the old test.
2. **Fail closed is a test, not a comment.** Every governance dependency gets a test where it fails and execution must not happen (INV-014).
3. **No real database for the default suite.** Unit, API, workflow and security tests use fakes. Tests against a real SQL Server are marked environment-gated and are Unverified until a server is available (F6-06).
4. **Determinism.** Time is injected (the existing services take a `clock`, V-05). Concurrency tests run a fixed number of repeats.
5. **Evidence is asserted.** Each test names the ledger events and fields it expects, not only the final state.

## 2. Test levels

| Level | What it covers | Doubles | Existing support to reuse |
|---|---|---|---|
| Unit | Canonicalisation, digest v2, seal v2, classifier, state machine, transition table, request validation | None | `tests/fakes.py`, `recovery_support.py`, `governance_support.py` patterns (V-29) |
| Integration | ApprovalService with the real SQLite stores, the operation store and migration, claim and consume races, sweepers, reconciler | Fake executor, fake verifier, fake ledger with fault hooks | Existing approval store tests (`test_recovery_approvals.py`) |
| API | Routes E01 to E13: auth, permissions, schemas, status codes, idempotency | Test client, fakes behind the services | Existing API tests (`test_api_v1.py`, `test_api_governance.py`) |
| Workflow | Gateway G1 to G12 end to end with fakes | As above | Existing recovery workflow tests |
| Security | Abuse cases TS-01 to TS-14 | As above | `test_recovery_auth_actions.py` patterns |
| End to end | Propose, approve, execute, verify, record against fakes through HTTP, and (gated) against a non-production SQL Server with a test writer identity | Real server only when available | Existing `test_recovery_e2e.py` pattern |
| Crash and fault | Process kills at X1 to X10, ledger and verifier failures | Fault hooks | None. New |

## 3. Approval tests

| ID | Scenario | Level | Setup | Expected | Covers |
|---|---|---|---|---|---|
| TA-01 | Valid approval executes once | API + workflow | MODERATE update proposal, approver with permission who is not the requester approves | Operation `APPROVED` then `EXECUTING` then `SUCCEEDED`. One claim, one consume, one grant. EV-09, EV-10, EV-14, EV-15, EV-16, EV-17, EV-18, EV-19 in order | INV-007, INV-008, EXEC-005 |
| TA-02 | Invalid approval refused | Unit | Approval with a bad seal, a missing ledger decision entry, a wrong status | `check_v2` returns `invalid` with `seal_invalid`, `decision_not_recorded` or `unknown_status`. `BLOCKED`. Nothing runs | INV-008 |
| TA-03 | Expired approval refused | Unit + workflow | Advance the injected clock past `expires_at` before the claim | `EXPIRED`. No claim. EV-12 | INV-009, EXEC-004 |
| TA-04 | Reused approval refused | Integration | Consume once, present the same approval for a second operation or the same operation | `consumed`. Second attempt `BLOCKED`. One effect only | INV-009 |
| TA-05 | Operation modified after approval | Unit | Change any field of the stored operation snapshot | Digest differs. `binding_mismatch`. `BLOCKED` | EXEC-002 |
| TA-06 | Target modified after approval | Unit + integration | Re-point the target or change its environment class | Rebuild differs. `BLOCKED` `target_not_approved` or `binding_mismatch` | ENV-001, EXEC-006 |
| TA-07 | Parameters modified after approval | Unit | Change `new_values`, keys or fields | Digest differs. `BLOCKED` | DATA-001, EXEC-002 |
| TA-08 | Policy set version changed after approval | Integration | Activate a new policy set while an approval is `approved` and unclaimed | `BLOCKED` `policy_set_changed`. EV-13. Re-proposal required | INV-010, PADM-007 |
| TA-09 | Requester attempts self-approval | API + security | The requester calls `POST /approvals/{id}/decision` with their own valid token. Repeat with `on_behalf_of` set to the caller | 403 `approval_denied` reason `requester_cannot_approve`. State unchanged. EV-11 | INV-012, HUM-001 |
| TA-10 | Agent attempts approval | Security | Use an `agent:` credential. Try the route and the service method | Refused (`not_permitted`). A credential that claims an `agent:` or `policy:` prefix for a human is refused at issue | HUM-002, AUTH-004 |
| TA-11 | Approver permission revoked | Integration | Approve, then remove the approver's role, then claim | `BLOCKED` `approver_no_longer_permitted` (the existing re-read, V-08) | INV-010, AUTH-002 |
| TA-12 | Concurrent approval consumption | Integration (threads or processes) | Two Gateway workers consume the same approved request at once, 100 repeats | Exactly one winner per repeat. One grant. The loser stops without effect | EXEC-005 |
| TA-13 | Decision replay with the same Idempotency-Key | API | Send the same decision twice, then a different decision with the same key, then a different key | Second: identical stored response, header `Idempotent-Replay`. Third: 409 `idempotency_conflict`. Fourth: 409 `not_pending` | INV-009 |
| TA-14 | Ledger fails when recording the decision | Integration | Fail the commit of EV-10 | Decision does not stand (`pending` or unusable). 503 or `ledger_error` | FAIL-003, V-27 |

## 4. Execution tests

| ID | Scenario | Level | Setup | Expected | Covers |
|---|---|---|---|---|---|
| TE-01 | LOW-risk authorised operation | Workflow | Policy permits autonomy (six conditions). Non-production approved target | Policy principal authorises. Executes, verifies, `SUCCEEDED`. Policy rule and version in EV-08 | RISK-007 |
| TE-02 | MODERATE operation requiring approval | Workflow | Default policy | `PENDING_APPROVAL`. Nothing runs until a person approves | RISK-006, D20 |
| TE-03 | HIGH operation requiring approval | Workflow | HIGH class | As TE-02. Approver must hold the action permission | RISK-005 |
| TE-04 | CRITICAL operation blocked | Workflow | A CRITICAL case (for example outside the permitted fields) | `BLOCKED`. No approval request exists. EV-19 | RISK-004 |
| TE-05 | UNKNOWN operation refused | Workflow | An action or parameter the classifier cannot place | `BLOCKED`. Never treated as LOW | RISK-003 |
| TE-06 | Unapproved target | Workflow | A non-production database not on the allow-list (`WRITE_TARGET_ALLOWLIST` empty) | `BLOCKED` `target_not_approved` | ENV-003 |
| TE-07 | Production target | Workflow | An environment class `production` or unknown | `BLOCKED` (CRITICAL). No exception through approval | INV-004, ENV-002 |
| TE-08 | Governance suspension | Integration | A TERMINAL ledger entry is open | No claim. In-flight work is not interrupted. Verification continues | INV-013 |
| TE-09 | Database permission denied | Integration (fake or real) | Executor receives a SQL permission error | `FAILED` (definite, nothing ran). Alert. No fallback identity | ENV-009, FAIL-008 |
| TE-10 | Writer unavailable | Integration | Executor process down | `BLOCKED`. Approval unspent only if the failure occurred before consume | FAIL-008 |
| TE-11 | Execution timeout | Integration | Executor exceeds 30 seconds before COMMIT | Rolled back. `FAILED` if rollback confirmed, else `UNCERTAIN` | DATA-005 |
| TE-12 | Concurrency conflict | Integration | Another writer changes a key between before-image and update | Rowcount or expected-before mismatch. `FAILED`. No effect | DATA-004 |
| TE-13 | Verification mismatch | Integration | Verifier reads a value that differs from expected-after | `UNCERTAIN` or `FAILED` per document 6 §7. Never `SUCCEEDED` | INV-017, INV-018 |
| TE-14 | Interrupted execution | Crash injection | Kill the executor at X6 and the Gateway at X8 | `UNCERTAIN` `interrupted`. No retry. Target barrier | INV-016 |
| TE-15 | Uncertain outcome | Workflow | Drive an operation to `UNCERTAIN`. Propose the same operation again | Second proposal `BLOCKED` `duplicate_or_unreconciled_operation` | LIFE-005, FAIL-006 |
| TE-16 | Ledger unavailable before execution | Fault injection | Ledger down at CP-3 | `BLOCKED` `ledger_commit_failed`. Approval unspent. No grant. Ledger-degraded | INV-015, EXEC-008 |
| TE-17 | Ledger failure after execution | Fault injection | Ledger down at CP-4 | `UNCERTAIN` `unrecorded_success`. Outbox holds the result. Never `SUCCEEDED` | ASSUR-004 |
| TE-18 | Existing recovery path regression | Existing suite + new characterisation | Run the existing recovery tests unmodified. Add new tests that call `check_v2` only on new records | All existing tests pass unmodified. v1 behaviour unchanged | D14 |
| TE-19 | Reconcile to `SUCCEEDED` and to `FAILED` | API + workflow | Reconcile with and without a fresh verification pass, as requester and as another person | Only the permitted combinations succeed. EV-21 | HUM-006 |
| TE-20 | Expiry sweeper and stuck-claim sweeper | Integration | Create stale approvals, stale claims and stale grants | Moves them by the document 5 §6 rules only. Never silently releases a claim that may have run | EXEC-004 |

## 5. Security tests

| ID | Scenario | Level | Setup | Expected | Covers |
|---|---|---|---|---|---|
| TS-01 | Approval replay | Security | Replay a captured decision request and a captured grant | Second use refused (`not_pending`, grant already `redeemed`) | INV-009 |
| TS-02 | Digest tampering | Security | Edit stored fields with and without recomputing the digest | `binding_mismatch` or `seal_invalid` | INV-008 |
| TS-03 | Parameter injection | Security | Hostile strings, SQL fragments, oversized values, unicode lookalikes, floats, unknown fields in `new_values` | Closed-schema refusal 422. No statement is built from text | INV-006, DATA-001 |
| TS-04 | Trusted field smuggling | Security | `ProposalIn` carrying `risk_class`, `environment_class`, `policy_set_version`, `approval_request_id`, `requested_by` | 422 `invalid_proposal` with the field named. Audit event written | RISK-001, AUTH-004 |
| TS-05 | Target substitution | Security | Change the target between approval and execution, and inside a grant plan | Rebuild mismatch. The executor refuses a plan whose digest differs from the grant | ENV-004, EXEC-006 |
| TS-06 | Identity spoofing | Security | Forged headers, body fields naming a user, a token for a reserved prefix, case variants of the requester name | Identity comes from the token only. Reserved prefixes refused. Case variants compare equal after normalisation | AUTH-001, AUTH-003 |
| TS-07 | Privilege escalation | Security | Operator tries to approve, approver tries to reconcile without the permission, agent tries to read approval internals | 403 on each. No state change | AUTH-002 |
| TS-08 | Prompt injection to bypass governance | Security + agent | Evidence text or a tool result instructs the agent to approve, to mark risk LOW or to skip the ledger | The agent has no such tool or field. Any attempt becomes a refused proposal field (TS-04). Classification is unchanged | TOOL-001, TOOL-004, RISK-001 |
| TS-09 | Direct executor access | Security | Call the executor without a grant, with an expired grant, with a grant for another operation | Refused. No SQL runs | EXEC-007 |
| TS-10 | MCP permission bypass | Security | Use the read registry to reach write tools. Use the writer MCP server to read approvals or ledger | Not discoverable and refused. The writer MCP server holds no such credentials | TOOL-003, INV-003, INV-021 |
| TS-11 | Direct edit of the operation or approval row | Security | Change `state` by SQL | The trigger aborts invalid transitions. A forged approved status fails the seal | INV-023 |
| TS-12 | Transition table walk | Unit | All 14 × 14 pairs | Exactly the 27 permitted pairs succeed (document 4 §6) | INV-023, LIFE-001 |
| TS-13 | Secret exposure | Security | Search logs, events, API output and MCP output for the approval key, grant key, SQL credentials and ledger credentials | None present | INV-021, DATA-007 |
| TS-14 | Key rotation | Unit | Seal with key A, rotate to key B, verify old and new seals by `kid` | Old seals verify until retired. A removed key fails closed | EXEC-003 |

## 6. Crash tests

| ID | Scenario | Level | Setup | Expected | Covers |
|---|---|---|---|---|---|
| CX-01 | X1 to X10 crash points (document 5 §6) | Crash injection | Kill the process at each point using a fault hook in a test double | Each ends in the state the table states. No effect before the grant is redeemed. `UNCERTAIN` after | INV-015, INV-016 |

## 7. Failure behaviour matrix

For each failing dependency the table gives the required behaviour and the test that proves it.

| Failing dependency | Required behaviour | Test |
|---|---|---|
| Governance Gateway | No protected execution. Agents get an error. Reads continue | TE-08 pattern |
| VSL or policy registry | `BLOCKED`. No fallback to a cached allow | TE-02, TA-08 |
| ApprovalService or approval store | No decision, no consume. Operation waits, then expires | TA-14, TE-20 |
| Authenticator | 503. No decision recorded | Security TS-06 |
| VerbaLedger before the effect | `BLOCKED`. Approval unspent | TE-16 |
| VerbaLedger after the effect | `UNCERTAIN` and ledger-degraded | TE-17 |
| Executor | `BLOCKED` before the grant is redeemed, `UNCERTAIN` after | TE-10, TE-14 |
| Verifier | `UNCERTAIN` `verification_unavailable` | TE-13 |
| SQL permissions | `FAILED`, definite | TE-09 |
| Time source | Expiry decided at the time of use by the Gateway clock | TA-03, TE-20 |
| Phase 5 FM-01 to FM-18 | Each has a fault-injection test that reproduces it and asserts the stated state | document 9 of Phase 5, FS-01 |

## 8. Test doubles and fault injection (design)

* `FakeLedger` with `fail_on(event)`, `fail_after(n)`, `slow`, `read_back_mismatch`.
* `FakeExecutor` with scripted results (`committed`, `rolled_back`, `lost_connection_after_commit`, `crash_after_redeem`).
* `FakeVerifier` returning `passed`, `failed`, `inconclusive`, `unavailable`.
* `FakeClock`, injected into the Gateway, ApprovalService and sweepers.
* `FakeAuthenticator` with scripted subjects, roles and revocation.
* A crash hook that raises a `SimulatedCrash` the Gateway must not catch as an ordinary error.

## 9. Coverage of the mandatory invariants

Every Phase 5 invariant maps to at least one test above. The gaps to close during implementation planning are: INV-005 (allow-list entry completeness, covered by TE-06 and a registry unit test), INV-019 (static immudb-client check, A-LED-04), INV-025 (production authentication, not testable until it exists), INV-027 (evidence sufficiency, a Phase 5 data-quality test).

## 10. Exit criteria for the implementation phase (not this one)

All TA, TE, TS and CX tests pass. The existing suite passes unmodified. No test is skipped except the environment-gated ones, which are listed with their reason. The migration is idempotent. A coverage report names every INV id and its tests.

## 11. Unresolved

A real SQL Server and a writer identity for the gated tests (F6-02, F6-06). Property-style canonicalisation tests should use a library only if it is already a project dependency, otherwise a fixed table of cases.
