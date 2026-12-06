# Phase 5 — Terminal state model

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 7 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · **7. Terminal state model** · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The formal operation state model (Workstream G): meaning, entry conditions, permitted and prohibited transitions, evidence and execution permission for each of the 14 states, plus the mapping to what the repository stores today.

---

## 1. Principles

* There are exactly 14 states. **Terminal states are final** except that UNCERTAIN can be resolved only by human reconciliation (LIFE-001, LIFE-002).
* Terminal states: REJECTED, BLOCKED, SUCCEEDED, FAILED, EXPIRED, CANCELLED. UNCERTAIN is an **absorbing state for automation**: nothing automatic leaves it.
* Every transition records previous state, new state, reason code, actor and `caused_by` (LIFE-006, event EV-23).
* Escalation is an event (EV-22), not a state. Compensation is not part of Phase 5 (OD-05).
* Reports always show the stored state and reason code (LIFE-007).

## 2. State table

| State | Meaning | Entry conditions | Permitted transitions | Prohibited transitions | Required evidence | Execution permitted? |
|---|---|---|---|---|---|---|
| **PROPOSED** | A typed proposal was accepted from the agent and no checks have run. | Gateway accepts a proposal with a valid delegation token (EV-01). | VALIDATING, CANCELLED | EXECUTING, SUCCEEDED, APPROVED, AUTHORISED | operation_proposed | No |
| **VALIDATING** | Backend validation, classification, target, policy, invariant and VSL evaluation are running. | From PROPOSED. | AUTHORISED, PENDING_APPROVAL, BLOCKED, CANCELLED | EXECUTING, APPROVED | validation_result, risk_classified, target_validated, policy_evaluated, invariant_evaluated, prenode_result | No |
| **AUTHORISED** | A policy authorisation (policy principal) was granted for the exact operation. No person decided. | LOW or auto-permitted MODERATE operation passed every check (RISK-007, RISK-006). | EXECUTING, EXPIRED, BLOCKED, CANCELLED | APPROVED, SUCCEEDED, PENDING_APPROVAL | vsl_authorisation, approval_requested, approval_decided by the policy principal | Only after revalidation and claim |
| **PENDING_APPROVAL** | Human approval is required and no decision has been made. | MODERATE (default), HIGH or LOW beyond the autonomy conditions. | APPROVED, REJECTED, EXPIRED, CANCELLED, BLOCKED | EXECUTING, AUTHORISED | vsl_authorisation (pending), approval_requested | No |
| **APPROVED** | A person with the permission approved the exact bound operation. | Decision by an approver who is not the requester (HUM-001). | EXECUTING, EXPIRED, BLOCKED, CANCELLED | REJECTED, PENDING_APPROVAL, SUCCEEDED | approval_decided | Only after revalidation and claim |
| **REJECTED** | A person rejected the request. | Decision `reject`. | none (final) | every other state | approval_decided | No |
| **BLOCKED** | A rule, invariant, policy, dependency failure or suspension stopped the operation before any effect. | Any refusal before EXECUTING; CRITICAL or UNKNOWN classification; policy set changed; suspension. | none (final) | EXECUTING, SUCCEEDED | the refusing event with rule id and reason code | No |
| **EXECUTING** | The claim is held and the executor is acting. | Atomic claim succeeded after revalidation and `execution_intent` is committed. | VERIFYING, FAILED, UNCERTAIN | APPROVED, AUTHORISED, SUCCEEDED (directly) | approval_claimed, execution_intent | The executor only |
| **VERIFYING** | The executor returned and the independent verifier is checking the effect. | Executor reported applied. | SUCCEEDED, FAILED, UNCERTAIN | EXECUTING | execution_result | No (verification is read-only) |
| **SUCCEEDED** | The effect was applied and independently verified and the evidence is committed. | Verification passed AND result and verification entries committed. | none (final) | FAILED, UNCERTAIN | execution_result, verification_result, operation_terminal | No |
| **FAILED** | The operation did not achieve its effect. Sub-reasons: `precondition_changed`, `database_denied`, `executor_error_rolled_back`, `verification_failed` (effect ran, postcondition unmet). | Rollback confirmed, or verification found the effect unmet. | none (final). A new proposal may be made | SUCCEEDED, EXECUTING | execution_result and verification_result (when run), operation_terminal, escalation for `verification_failed` | No |
| **UNCERTAIN** | The system cannot establish what happened, or could not record it. | Timeout, interruption, executor lost, verifier unavailable, or result committed to nobody (`unrecorded_success`, `unrecorded_failure`). | FAILED or SUCCEEDED only through human reconciliation (HUM-006) | any automatic transition, EXECUTING, retry | operation_uncertain, escalation, outbox record | No. Blocks the target |
| **EXPIRED** | The approval or authorisation passed its expiry unused. | Expiry reached before the claim. | none (final) | EXECUTING | approval_expired | No |
| **CANCELLED** | The requester or an authorised person withdrew the operation before it started executing. | Cancellation before EXECUTING. | none (final) | EXECUTING | operation_transition with actor | No |

## 3. Permitted transitions

| From | To | Condition | Rule |
|---|---|---|---|
| PROPOSED | VALIDATING | Proposal accepted | EXEC-001 |
| PROPOSED | CANCELLED | Withdrawn | LIFE-006 |
| VALIDATING | AUTHORISED | Every check passed and the path is autonomous (LOW or auto-permitted MODERATE) | RISK-007 |
| VALIDATING | PENDING_APPROVAL | Every check passed and a person must decide | RISK-005 |
| VALIDATING | BLOCKED | Any check failed, CRITICAL, UNKNOWN, dependency error, suspension | FAIL-001 |
| VALIDATING | CANCELLED | Withdrawn | LIFE-006 |
| AUTHORISED | EXECUTING | Revalidation passed, atomic claim won, intent committed | EXEC-006 |
| AUTHORISED | EXPIRED | Authorisation time to live reached | EXEC-004 |
| AUTHORISED | BLOCKED | Revalidation failed or policy set changed | INV-010 |
| AUTHORISED | CANCELLED | Withdrawn | LIFE-006 |
| PENDING_APPROVAL | APPROVED | Approver holds permission and is not the requester | HUM-001 |
| PENDING_APPROVAL | REJECTED | Approver rejects | HUM-005 |
| PENDING_APPROVAL | EXPIRED | Time to live reached | EXEC-004 |
| PENDING_APPROVAL | BLOCKED | Policy set changed, suspension, dependency failure | PADM-007 |
| PENDING_APPROVAL | CANCELLED | Withdrawn | LIFE-006 |
| APPROVED | EXECUTING | Revalidation passed, atomic claim won, intent committed | EXEC-006 |
| APPROVED | EXPIRED | Time to live reached before the claim | EXEC-004 |
| APPROVED | BLOCKED | Revalidation failed, policy set changed, suspension | INV-010 |
| APPROVED | CANCELLED | Withdrawn before the claim | LIFE-006 |
| EXECUTING | VERIFYING | Executor returned applied | INV-017 |
| EXECUTING | FAILED | Executor confirmed no effect (rolled back) | DATA-004 |
| EXECUTING | UNCERTAIN | Timeout, interruption or unknown result | INV-016 |
| VERIFYING | SUCCEEDED | Verification passed and evidence committed | LIFE-004 |
| VERIFYING | FAILED | Verification shows the effect is unmet | LIFE-004 |
| VERIFYING | UNCERTAIN | Verifier unavailable or evidence not committed | ASSUR-004 |
| UNCERTAIN | FAILED | Human reconciliation establishes there was no effect or the effect is not as intended | HUM-006 |
| UNCERTAIN | SUCCEEDED | Human reconciliation with a passing independent read-only verification that matches the expected effect | HUM-006 |

## 4. Transition matrix

`Y` = permitted. Blank = prohibited. Rows are the current state, columns the next state.

| from \ to | PROPOSED | VALIDATING | AUTHORISED | PENDING_APPROVAL | APPROVED | REJECTED | BLOCKED | EXECUTING | VERIFYING | SUCCEEDED | FAILED | UNCERTAIN | EXPIRED | CANCELLED |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **PROPOSED** |  | Y |  |  |  |  |  |  |  |  |  |  |  | Y |
| **VALIDATING** |  |  | Y | Y |  |  | Y |  |  |  |  |  |  | Y |
| **AUTHORISED** |  |  |  |  |  |  | Y | Y |  |  |  |  | Y | Y |
| **PENDING_APPROVAL** |  |  |  |  | Y | Y | Y |  |  |  |  |  | Y | Y |
| **APPROVED** |  |  |  |  |  |  | Y | Y |  |  |  |  | Y | Y |
| **REJECTED** |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| **BLOCKED** |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| **EXECUTING** |  |  |  |  |  |  |  |  | Y |  | Y | Y |  |  |
| **VERIFYING** |  |  |  |  |  |  |  |  |  | Y | Y | Y |  |  |
| **SUCCEEDED** |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| **FAILED** |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| **UNCERTAIN** |  |  |  |  |  |  |  |  |  | Y | Y |  |  |  |
| **EXPIRED** |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
| **CANCELLED** |  |  |  |  |  |  |  |  |  |  |  |  |  |  |

27 of 196 pairs are permitted. Every other pair is rejected (LIFE-001, INV-023) and the rejected attempt is recorded.

## 5. How the five prohibited behaviours are prevented

| Behaviour that must never happen | Prevention |
|---|---|
| A rejected operation executes | REJECTED has no outgoing transition and claims check the state (LIFE-003) |
| An expired approval is used | The claim refuses when `now` is not before the expiry. EXPIRED is final (EXEC-004, INV-009) |
| A consumed approval is reused | The claim is a conditional update. Only the first wins (EXEC-005) |
| An uncertain operation is treated as successful | UNCERTAIN → SUCCEEDED exists only through human reconciliation with passing independent verification (HUM-006). No automatic path (LIFE-005) |
| Failed verification yields success | VERIFYING → SUCCEEDED requires a pass and committed evidence. A fail goes to FAILED (LIFE-004, INV-017) |

## 6. FAILED and UNCERTAIN reason codes

| State | Reason code | Meaning |
|---|---|---|
| FAILED | `precondition_changed` | Expected-before or rowcount check failed and the transaction rolled back |
| FAILED | `database_denied` | The database refused the statement |
| FAILED | `executor_error_rolled_back` | An error with confirmed rollback |
| FAILED | `verification_failed` | The effect ran and the postcondition is not met. Escalated |
| UNCERTAIN | `timeout` | The budget ended with an unknown result |
| UNCERTAIN | `interrupted` | The process or host stopped mid-execution |
| UNCERTAIN | `unrecorded_success` | The effect and verification succeeded but the evidence could not be committed |
| UNCERTAIN | `unrecorded_failure` | A failure could not be committed to the ledger |
| UNCERTAIN | `verification_unavailable` | The verifier could not run |
| BLOCKED | `governance_error`, `policy_restricted`, `policy_changed`, `ledger_commit_failed`, `writer_unavailable`, `terminal_suspended`, `critical`, `unknown`, `invariant:<id>` | A refusal before any effect |

## 7. Mapping to what the repository stores today (Existing)

`app/recovery/lifecycle.py` already maps stored statuses to 14 *logical* states (Investigating, Proposed, PendingReview, Authorized, ReadyToExecute, Executing, Succeeded, Failed, OutcomeUnknown, Rejected, Expired, Compensating, Compensated, Escalated). Some are `not_stored`, some `approximate`. Phase 5 does not edit it (conflict CF-05). Mapping:

| Stored today | Phase 5 state | Exactness |
|---|---|---|
| (not stored) | PROPOSED, VALIDATING | Transient inside the workflow |
| `awaiting_approval`, approval pending | PENDING_APPROVAL | Direct |
| `awaiting_approval`, approval approved by a person, unspent | APPROVED | Derived |
| `awaiting_approval`, approval granted by the policy principal | AUTHORISED | Derived |
| `resuming` | EXECUTING | Direct |
| (not stored) | VERIFYING | Transient inside the runner |
| `executed` | SUCCEEDED | Direct (verified before this status) |
| `recovery_failed` | FAILED | Approximate (before any effect) |
| `recovery_verification_failed` | FAILED with `verification_failed` | Approximate |
| `recovery_uncertain` | UNCERTAIN | Direct |
| `governance_error` with unknown verification | UNCERTAIN | Approximate |
| `governance_error` otherwise | BLOCKED | Approximate |
| `succeeded_unrecorded` (runner status) | UNCERTAIN with `unrecorded_success` | Approximate. Never SUCCEEDED |
| `rejected`, `denied_human_review` | REJECTED | Approximate |
| `expired` | EXPIRED | Direct |
| `cancelled` | CANCELLED | Direct |
| `blocked`, `recovery_blocked`, `action_rejected`, `approval_invalid`, `approval_already_used`, `refused_suspended`, `terminal_suspended` | BLOCKED | Approximate, reason preserved |

Where the repository has no state, Phase 5 does not pretend it does: the central state machine is Proposed (INV-023 is partial today).
