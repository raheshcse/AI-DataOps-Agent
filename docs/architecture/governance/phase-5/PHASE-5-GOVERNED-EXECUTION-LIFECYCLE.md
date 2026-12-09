
# Phase 5 — Governed execution lifecycle

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 6 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · **6. Governed execution lifecycle** · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The complete protected-operation lifecycle (Workstream E) with the component responsibilities, the handling of long-running work, and eight worked examples.

---

## 1. Important baseline facts

* **Approval executes inline today.** `POST /approvals/{id}/decision` calls `RecoveryService.decide`, which approves and resumes in the same request. Policy authorisation also executes inside `workflow.start`. There is no separate execution endpoint. **This document does not assume one exists.** The existing path is unchanged (D14).
* **The operation record is new.** Today recovery rows, approvals and claims are separate. Phase 5 introduces `operation_id` as the correlation key (conflict CF-13, open decision OD-08).
* **Evidence is committed in steps, not at the end.** Step 18 is continuous (see document 8).

## 2. The nineteen steps

| # | Step | Component (role) | Responsibility | Rules | Status today |
|---|---|---|---|---|---|
| 1 | Completed investigation with supporting evidence | Investigation store, DataOps Agent (produces), compiled VSL PreNode (checks) | The investigation ends with report status `issue_identified` and cited, known, fresh evidence. A recovery request without a completed investigation is refused (`409 no_completed_investigation`). | DQ-001 | Existing |
| 2 | Typed operation proposal | DataOps Agent through the write-registry tool, Governance Gateway (accepts) | The agent submits only a typed proposal. The Gateway assigns `operation_id`, state PROPOSED, and attaches the delegation token from the trusted context. The agent receives an id and a state, never a decision. | AUTH-006, TOOL-004 | Proposed tool door; the proposal object exists |
| 3 | Backend schema and parameter validation | Gateway, `validate_action` | Strict models, default deny, unknown fields rejected. State becomes VALIDATING. | TOOL-004, DATA-001, DQ-004 | Existing for two actions; Proposed for new |
| 4 | Deterministic risk classification | Risk classifier (`risk-policy-v2`) | Pure function of the validated operation and the resolved target descriptor. The target descriptor is a lookup. The authorisation checks on it are step 5. | RISK-001 to RISK-009 | Existing v1; v2 Proposed |
| 5 | Target and permission validation | Target guard, allow-list validator, environment registry, API security layer | Environment class, allow-list entry, protected list, caller permission. | AUTH-002, ENV-001 to ENV-008, DATA-002 to DATA-006 | Existing for recovery; extended Proposed |
| 6 | VSL PreNode evaluation | Compiled VSL gates (`GovernedActionService`) | The evidence and approval PreNode, the suspension invariant and the allow-list invariant. | DQ-001, FAIL-002, INV-013 | Existing |
| 7 | Mandatory invariant evaluation | Invariant evaluator (compiled gates plus backend code) | All invariants relevant to the operation. Any failure is final. | INV-001 to INV-027 | Partial: 2 compiled, the rest application code |
| 8 | Configurable policy evaluation | Policy evaluator over the active policy set | Produces BLOCK, REQUIRE_APPROVAL or ALLOW_AUTONOMOUS with reason codes and the policy set version. | PADM-005, RISK-006, RISK-007 | Proposed (no registry today) |
| 9 | VSL authorisation decision | `GovernedActionService`, policy principal for the autonomous path | Autonomous path: authorisation by the policy principal, state AUTHORISED. Otherwise state PENDING_APPROVAL. BLOCK: state BLOCKED. | INV-001, RISK-007, AUTH-003 | Existing |
| 10 | Human approval request where required | ApprovalService | Creates a sealed request bound to the digest v2, with expiry. Evidence digest recorded in the ledger. | EXEC-002, EXEC-003, EXEC-004 | Existing (digest v1) |
| 11 | Human approval or rejection | A person via `POST /approvals/{id}/decision` | The approver is authenticated, holds the action's permission and is not the requester. | HUM-001, HUM-002, HUM-003, HUM-005 | Existing except the separation check |
| 12 | Approval integrity and expiry validation | ApprovalService (`check`) | Digest recomputed, seal verified, expiry checked, status checked. | INV-008, INV-009 | Existing |
| 13 | Revalidation of identity, policy version, target, parameters and evidence | Gateway or runner | All checks of step 5 and step 6 again, plus policy set version, risk class, evidence digest, live target, governance state, ledger verification. | EXEC-006, RISK-008, DQ-002 | Partial |
| 14 | Atomic single-use approval claim | `consume` and `claim_execution` | One conditional update. The idempotency claim allows one open claim per key and per target. | EXEC-005, EXEC-010 | Existing |
| 15 | Governed execution | Runner (existing actions), WriterExecutor (new actions) | Before the first statement the intent is committed to VerbaLedger and confirmed. Only the executor performs the effect. | EXEC-007, EXEC-008, INV-015 | Existing for the runner; executor Proposed |
| 16 | Transaction and concurrency checks | WriterExecutor, claim store | One transaction, row locks, expected-before check, rowcount check, lock timeout, budget, one in-flight operation per target. | DATA-003 to DATA-005, EXEC-010 | Proposed |
| 17 | Independent verification | Existing verifiers or the read-only verifier | A separate read path compares the observed effect with the expected effect. State VERIFYING during this step. | DQ-006, INV-017 | Existing for two actions; verifier identity Proposed |
| 18 | VerbaLedger evidence persistence | VerbaLedger service, immudb (target) | Continuous, not a single step. Commit points are listed in document 8. Failure rules are in ASSUR-004. | ASSUR-001 to ASSUR-007 | JSONL today; immudb Proposed (D24) |
| 19 | Final terminal state | State machine, runner | SUCCEEDED, FAILED, UNCERTAIN, or an earlier terminal state, recorded with a reason code. Reports show the stored state. | LIFE-001 to LIFE-007 | Partial |

**Order is fixed** (EXEC-001). Execution (15) is unreachable unless steps 1 to 14 recorded their results. An error anywhere before 15 produces BLOCKED. Steps 4 and 5 use the same resolved target descriptor: the descriptor is looked up once, step 4 classifies with it and step 5 checks authority over it.

## 3. How approvals are bound to the exact operation

The approval digest (v2, D16) is a SHA-256 over the canonical JSON of:

`incident_id`, `action_type`, `parameters`, `target`, `evidence_refs` (with the evidence digest), `report_status`, **`risk_class`**, **`policy_set_version`**.

Digest v1 (existing) lacks the two bold fields (conflict CF-03). The record is sealed with an HMAC over `{request_id, binding_digest, approver, decided_at, expires_at, decision}` using a server-held key. At use the digest is recomputed from the stored operation and the seal is verified. Any difference, in any field, refuses (INV-008). Consequences:

| Change | Result |
|---|---|
| A parameter, the target, the evidence or the action | New digest. Fresh approval needed |
| The risk class recomputed differently | New digest. Blocked (RISK-008) |
| A new policy set version | Old digest no longer valid. Blocked (INV-010) |
| Approval older than its expiry (default 30 minutes, maximum 24 hours) | Refused (EXEC-004) |
| A second use | Refused (EXEC-005) |

**Approving is not granting database permissions.** An approval is a decision that this exact operation may be tried. The database separately decides whether the writer identity may run the statement (INV-022, ENV-009). An approval never widens a grant, and a database refusal is a failure to report.

## 4. Long-running operations, background work, status and timeouts

| Topic | Design (Proposed unless stated) |
|---|---|
| Inline operations | The existing recovery actions run inside the approval request. This stays (D14) |
| Tracked operations | A new write or any operation that may pass the inline budget returns `operation_id` and state immediately after the claim. A background worker owned by the WriterExecutor performs it. The caller does not hold a request open (EXEC-009) |
| Status polling | `get_operation_status` (read-only, Phase 4 tool 4) returns the stored state, reason code and timestamps. Polling never changes state and never infers success (LIFE-007) |
| Timeouts | Inline: the request budget. Tracked: the execution budget of CPOL-012 (initial 30 seconds, ceiling 30 seconds) and a lock timeout of 5 seconds. A timeout ends in FAILED only when the executor can show there was no effect (rollback confirmed). Otherwise it ends in UNCERTAIN |
| Interrupted execution | The attempt entry exists and no result does. On restart the operation is UNCERTAIN, escalated, never retried (INV-016) |
| Background loss | If the worker or host stops, no other worker may pick the operation up and re-run it. Only reconciliation can move it |
| Cancellation | Allowed before EXECUTING by the requester or an authorised person. Not possible once the claim is held (LIFE-002) |
| Evidence durability | Intent before the effect. Result and verification after. See document 8 |

## 5. Uncertain outcomes

An UNCERTAIN operation is never retried automatically and never treated as success or failure by default (LIFE-005). Same-target operations are refused until a human reconciles (FAIL-006). Reconciliation records the evidence the person examined (HUM-006). Moving to SUCCEEDED needs a passing independent read-only verification, so the system still never trusts an executor's own claim.

## 6. Worked examples

All examples follow the same rules and use the same states. Rule ids refer to document 2, invariants to document 3, events to document 8.

### EX-1 — A permitted LOW-risk pipeline retry

| Item | Value |
|---|---|
| Scenario | `retry_pipeline` for `order_validation`, approved non-production target, autonomy flag on after separate enablement approval, first automatic action in the incident. |
| Decision path | PROPOSED → VALIDATING: DQ-001 evidence passes, TOOL-004 and DATA-001 pass, RISK-001 gives LOW (rule R1), ENV-002 and ENV-005 pass for the `_test` target, INV-007 allows autonomy, CPOL-002 permits it, VSL authorisation by the policy principal → AUTHORISED. Revalidation (EXEC-006), claim (EXEC-005), intent committed (EXEC-008), runner executes inside the request, existing verifier confirms. |
| Applicable rules | DQ-001, RISK-001, RISK-007, ENV-002, EXEC-005, EXEC-006, EXEC-008, LIFE-004 |
| Risk class | LOW |
| Approval requirement | None (policy authorisation). Not available unless the flag is on, which is off by default |
| Execution outcome and terminal state | SUCCEEDED |
| Required assurance evidence | EV-01 to EV-08, EV-14 to EV-19, EV-23. If the flag is off the same request goes to PENDING_APPROVAL (matrix M-02) |

### EX-2 — A MODERATE database update requiring approval

| Item | Value |
|---|---|
| Scenario | `apply_database_update` changing one non-key column on 2 exact keys in an allow-listed `_test` table, with `expected_before`. **Assumes a future, separately approved allow-list entry.** With the list empty (D12) this is BLOCKED by ENV-003. |
| Decision path | VALIDATING: DATA-002 and DATA-003 pass, RISK-001 gives MODERATE, INV-005 passes, CPOL-011 is empty, so REQUIRE_APPROVAL → PENDING_APPROVAL. A `recovery_admin` who is not the requester approves (HUM-001, HUM-003). Revalidation, claim, intent, WriterExecutor runs one transaction with row locks and rowcount check, read-only verifier re-reads. |
| Applicable rules | RISK-006, DATA-002 to DATA-005, HUM-001, HUM-003, EXEC-002, EXEC-006, INV-017 |
| Risk class | MODERATE |
| Approval requirement | One person with `recovery:approve:apply_database_update` |
| Execution outcome and terminal state | SUCCEEDED when verification passes |
| Required assurance evidence | EV-01 to EV-10, EV-14 to EV-19 |

### EX-3 — A HIGH-risk recovery operation requiring human approval

| Item | Value |
|---|---|
| Scenario | `remove_injected_condition` (or `retry_pipeline` for `order_ingestion`) on an approved `_test` target. |
| Decision path | VALIDATING: RISK-001 gives HIGH (rule R3 or R2). RISK-005 requires a person. The request shows the exact operation. The approver is not the requester. Approving executes inline in the same API request (existing behaviour, CF-04), then verification. |
| Applicable rules | RISK-005, HUM-001, HUM-003, EXEC-004, EXEC-005 |
| Risk class | HIGH |
| Approval requirement | One person with the action's permission |
| Execution outcome and terminal state | SUCCEEDED. If the approver is the requester: refused (HUM-001), state stays PENDING_APPROVAL |
| Required assurance evidence | EV-09, EV-10, EV-11 (refusal case), EV-14 to EV-19 |

### EX-4 — A CRITICAL operation that is blocked

| Item | Value |
|---|---|
| Scenario | `apply_database_update` with 40 keys (above the hard cap of 25). |
| Decision path | VALIDATING: DATA-003 and INV-020 fail. RISK-001 gives CRITICAL. RISK-004 forbids an approval request. No approval screen exists for it. |
| Applicable rules | DATA-003, RISK-004, INV-020 |
| Risk class | CRITICAL |
| Approval requirement | Not available |
| Execution outcome and terminal state | BLOCKED |
| Required assurance evidence | EV-01 to EV-03, EV-06, EV-19. Verba can read the BLOCKED event and reason |

### EX-5 — A proposal targeting production

| Item | Value |
|---|---|
| Scenario | A write whose target resolves to `production` (or an unknown environment). |
| Decision path | VALIDATING: ENV-001 resolves the class. ENV-002 and INV-004 fail. The classifier returns CRITICAL. Even a previously valid approval cannot help (RISK-008). The existing recovery path would refuse independently (`_test` suffix, live database check). |
| Applicable rules | ENV-001, ENV-002, INV-004, RISK-004 |
| Risk class | CRITICAL |
| Approval requirement | Not available |
| Execution outcome and terminal state | BLOCKED |
| Required assurance evidence | EV-01 to EV-04, EV-06, EV-19 |

### EX-6 — An operation with an expired approval

| Item | Value |
|---|---|
| Scenario | HIGH operation approved 10:00 with a 30 minute time to live. The claim is attempted at 10:45. |
| Decision path | APPROVED → claim attempt: INV-009 and EXEC-004 refuse because `now` is not before the expiry. Nothing is consumed. The operation is EXPIRED. A new proposal is needed. If the request was never decided it is EXPIRED from PENDING_APPROVAL (derived when read). |
| Applicable rules | EXEC-004, INV-009, LIFE-003 |
| Risk class | HIGH |
| Approval requirement | A fresh approval is required |
| Execution outcome and terminal state | EXPIRED |
| Required assurance evidence | EV-12, EV-23 |

### EX-7 — An operation whose execution outcome becomes uncertain

| Item | Value |
|---|---|
| Scenario | The executor loses its connection after sending the update. Whether the transaction committed is unknown. |
| Decision path | EXECUTING → UNCERTAIN (INV-016). No retry (LIFE-005). Escalation recorded (FAIL-007). The target is blocked for other protected operations (FAIL-006). A human with the reconcile permission inspects, and a read-only verification either shows the expected effect (UNCERTAIN → SUCCEEDED) or not (UNCERTAIN → FAILED). |
| Applicable rules | DATA-005, INV-016, LIFE-005, FAIL-006, FAIL-007, HUM-006 |
| Risk class | Unchanged from the original class |
| Approval requirement | Reconciliation by a person, not approval |
| Execution outcome and terminal state | UNCERTAIN, then FAILED or SUCCEEDED only through reconciliation |
| Required assurance evidence | EV-16, EV-20, EV-22, EV-32 if the ledger was affected, EV-21 |

### EX-8 — An immudb persistence failure

| Item | Value |
|---|---|
| Scenario | (a) Before execution: the intent entry cannot be committed. (b) After execution: the result entry cannot be committed. |
| Decision path | (a) EXEC-008 stops execution. The operation is BLOCKED (`ledger_commit_failed`), the approval stays unspent, the system enters ledger-degraded mode (FAIL-003). (b) The effect already happened. The outcome is held in the OperationsStore outbox, the state is UNCERTAIN (`unrecorded_success` or `unrecorded_failure`), never SUCCEEDED (LIFE-004, ASSUR-004). No protected operation starts until the outbox is reconciled and the ledger verifies. |
| Applicable rules | EXEC-008, ASSUR-004, FAIL-003, LIFE-004, INV-015, INV-018 |
| Risk class | Unchanged |
| Approval requirement | Not applicable to the failure. Reconciliation after recovery |
| Execution outcome and terminal state | (a) BLOCKED, (b) UNCERTAIN |
| Required assurance evidence | EV-32, EV-33, and in case (b) EV-20 once the ledger returns |
