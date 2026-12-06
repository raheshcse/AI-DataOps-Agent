# Phase 6 — Governed execution architecture

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 5 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · **5. Governed execution architecture** · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** Workstream 6.5. The Governance Gateway and the backend-controlled execution architecture. It states exactly which component proposes, authorises, approves, executes, verifies and records each operation, and keeps five things apart that are easy to confuse: existing recovery execution, future database update execution, the dedicated writer MCP server, the privileged WriterExecutor and the independent verifier.

---

## 1. Summary

The model-facing side can only **propose**. A trusted Gateway checks, classifies, asks VSL, obtains a human decision where required, proves the approval is intact, spends it exactly once, commits the intent to the ledger, and only then hands a sealed single-use grant to a separate privileged executor. A different component verifies the result through a read-only path. The Gateway records the outcome. No component both decides and executes, and no component that touches the model holds a database write credential.

## 2. Components, processes and credentials

| Component | Process | Credentials | Interfaces |
|---|---|---|---|
| Gateway | Backend FastAPI process (single instance) | Application credentials only. No SQL write credential. Holds the approval signing key and the grant key (server-side secrets, D18) | HTTP from the API. Calls ApprovalService, OperationsStore, VerbaLedger service, Verifier, WriterExecutor |
| DataOps writer MCP server `dataops-writer` | Separate MCP server process | A Gateway service credential with `operation:propose` and `operation:read` only. **No SQL credential. No ledger credential. No approval key** | MCP tools: `propose_database_update`, `get_operation_status`, `cancel_operation` (own proposals) |
| WriterExecutor | Separate privileged process under a dedicated Windows service identity (D10, D11) | The writer SQL login and nothing else. No approval key, no ledger credential, no model interface | A local authenticated channel from the Gateway only. Accepts a sealed single-use grant |
| Independent verifier | Separate read-only component and read-only SQL identity (D13) | Read-only SQL. No write path, no ledger credential | Called by the Gateway with an operation id and expected-after digest |
| VerbaLedger service | Backend module, the only immudb client (D24) | immudb append and read principals | Called by the Gateway, approval service and read API |
| Existing RecoveryRunner and RecoveryExecutor | Inside the backend process | `dataops_app` connection, on the existing allow-list (V-14). **Unchanged (D14)** | Called by `RecoveryWorkflow` after an approval |

## 3. Who does what

| Operation | Proposes | Classifies | Authorises | Approves | Executes | Verifies | Records state | Records evidence |
|---|---|---|---|---|---|---|---|---|
| **Existing recovery** (`rerun_pipeline`, `remove_injected_condition`). Unchanged (D14) | Recovery request by an operator, or the existing agent flow | `risk-policy-v1` in `RecoveryWorkflow` | Compiled VSL gates via `GovernedActionService` | A person with `recovery:approve:<action>`. Policy principal for one LOW automatic case if enabled | `RecoveryRunner` and `RecoveryExecutor` in the backend (`dataops_app`) | `RecoveryExecutor.verify` (same object, V-14) | `recoveries` row (V-20) | `GovernanceRecorder` to the JSONL ledger (V-25) |
| **LOW database update** (non-production, policy-permitted) | DataOps Agent through `dataops-writer` | Gateway classifier | Gateway with VSL: policy principal authorises | None (policy principal) | WriterExecutor | Independent verifier | Operation record, Gateway | VerbaLedger service |
| **MODERATE database update** | DataOps Agent | Gateway classifier | VSL says REQUIRE_APPROVAL | A person with `recovery:approve:apply_database_update` (`recovery_admin`, D17), not the requester | WriterExecutor | Independent verifier | Operation record, Gateway | VerbaLedger service |
| **HIGH database update** | DataOps Agent | Gateway classifier | VSL says REQUIRE_APPROVAL | As MODERATE. A second approver is open (OD-10) | WriterExecutor | Independent verifier | Operation record, Gateway | VerbaLedger service |
| **CRITICAL or UNKNOWN** | DataOps Agent | Gateway classifier | Blocked or refused. No approval request is created | None | Nothing runs | None | Operation record `BLOCKED` | VerbaLedger service |
| **Production target** | DataOps Agent | Environment registry says `production` | Blocked (INV-004) | None | Nothing runs | None | `BLOCKED` | VerbaLedger service |

## 4. The Gateway pipeline

Twelve stages, matching the assignment. Each has one authority, one failure state and one evidence event. The Phase 5 lifecycle steps (1 to 19) are in the last column.

| Stage | What it does | Authority | On failure | Event | P5 step |
|---|---|---|---|---|---|
| G1 Proposal validation | Closed-schema validation, bounded sizes, evidence reference format. Rejects any trusted field in agent input (§5) | Gateway | `BLOCKED` `invalid_proposal` | EV-01, EV-02 | 2, 3 |
| G2 Risk classification | Computes the class with trusted code from the validated operation. UNKNOWN for anything unrecognised | Classifier | CRITICAL or UNKNOWN: `BLOCKED` | EV-03 | 4 |
| G3 Target validation | Looks up the environment registry, the allow-list entry for database, table, columns and operation, the live target identity, and permissions | Gateway | `BLOCKED` `target_not_approved` | EV-04 | 5 |
| G4 VSL authorisation | PreNode, invariants, policy evaluation. Deny overrides. Returns an outcome and reason codes | VSL layer | `BLOCKED` | EV-05, EV-06, EV-07, EV-08 | 6 to 9 |
| G5 Approval requirement | If the outcome is REQUIRE_APPROVAL, creates the approval request with digest v2. Otherwise records the policy authorisation (LOW only) | Gateway + ApprovalService | `BLOCKED` if the request cannot be created or recorded | EV-09 | 10 |
| G6 Approval verification | `check_v2` and the independent rebuild (document 3 §4) | ApprovalService + Gateway | `BLOCKED` with the check's reason code | EV-14 | 12 |
| G7 Policy revalidation | Re-evaluates invariants, risk class, policy set version and digest, environment, suspension and ledger health at use time | Gateway + VSL | `BLOCKED`. EV-13 if the set changed | EV-13 or EV-14 | 13 |
| G8 Claim | Reserves the idempotency claim. Fails if an open or uncertain claim exists for the key or target | Approval store | `BLOCKED` `duplicate_or_unreconciled_operation` | EV-15 | 14 |
| G9 Delegation | Commits the intent and reads back the receipt, consumes the approval, issues the grant, delivers it to the executor | Gateway | Before intent: release claim, `BLOCKED`. After consume: see §6 | EV-16 | 14, 15 |
| G10 Result capture | Receives the executor result, stores it in the operation record, moves to `VERIFYING` or `FAILED` or `UNCERTAIN` | Gateway | `UNCERTAIN` | EV-17 | 15, 16 |
| G11 Verification | Calls the independent verifier and applies the success conditions (document 6) | Verifier + Gateway | `FAILED` or `UNCERTAIN` | EV-18 | 17 |
| G12 Final state | Commits the result events and the terminal event, then stores the final state. If commit fails after an effect: `UNCERTAIN` with ledger-degraded mode | Gateway + VerbaLedger | `UNCERTAIN` `unrecorded_success` or `unrecorded_failure` | EV-19, EV-20, EV-23 | 18, 19 |

Stages G1 to G7 are **idempotent and side-effect free** apart from records. G8 onwards is the protected path.

## 5. The agent cannot supply trusted decisions

`ProposalIn` has a closed field set and the server rejects extras (the existing action parameter models already reject unknown fields, per the `actions.py` module docstring). The table shows what the agent may supply and what the Gateway always computes itself.

| Field | Agent may supply | Source of truth |
|---|---|---|
| `action_type` | Yes, from the closed catalogue | Catalogue |
| Typed parameters (`new_values`, keys, fields) | Yes, validated to the typed schema | Schema validation, scope check |
| `evidence_refs`, `reason` | Yes, references only | Evidence resolver (must exist, be fresh and cited) |
| Target (database, table) | Yes, as registry names | Environment registry |
| `risk_class`, `risk_rule` | **No** | Trusted classifier |
| `environment_class` | **No** | Environment registry |
| `policy_set_version`, policy outcome | **No** | Policy registry and evaluator |
| Approval id or any approval field, permission, role, approver | **No** | ApprovalService and authenticator |
| `requested_by`, `on_behalf_of` | **No** | Authenticated credential and chat session |
| `expires_at`, `idempotency_key`, `operation_id` | **No** | Gateway |
| SQL text, statement, connection or credential | **No** | Does not exist in the interface (INV-006) |

A request containing a forbidden field is refused with `422 invalid_proposal`, not silently stripped, so an attempted injection is visible in the audit record (TS-04, TS-08).

## 6. Consumption order and crash safety

Order of the protected path (the existing runner claims, then consumes, V-13; Phase 6 inserts the ledger intent between them so that INV-015 holds and an unspent approval stays unspent when the ledger fails):

1. **Revalidate** (G6, G7).
2. **Reserve claim.**
3. **Commit execution intent** to VerbaLedger and read back the receipt (CP-3). If this fails: release claim, `BLOCKED` `ledger_commit_failed`, ledger-degraded. *Nothing was spent.*
4. **Consume** the approval (atomic).
5. **Issue grant**, deliver to the executor.
6. Executor **redeems** the grant (atomic `issued → redeemed`) and runs.

A grant is issued only after step 4. A redeemed grant is the point after which an effect may have happened. Everything before it is provably effect-free.

| ID | Crash or failure at | Facts left | Result |
|---|---|---|---|
| X1 | Before the claim | Operation `APPROVED`, approval unspent | Re-driven by the Gateway worker until expiry, else `EXPIRED` |
| X2 | After claim, before intent committed | Claim `claimed`, no intent, no grant | `BLOCKED` `interrupted_before_intent`, claim released |
| X3 | After intent, before consume | Intent committed, approval unspent, no grant | `BLOCKED` `interrupted_before_consume`, claim released. The intent is annotated as aborted |
| X4 | After consume, before grant delivered | Approval `consumed`, grant `issued` or none | `BLOCKED` `interrupted_before_grant`. A new approval is required |
| X5 | Grant issued, not redeemed within its lifetime | Grant `expired` | `BLOCKED` `grant_expired` |
| X6 | Executor crashed after redeeming | Grant `redeemed`, no result | `UNCERTAIN` `interrupted` |
| X7 | Executor committed, response lost | Effect probably present | `UNCERTAIN` `interrupted`. The verifier attaches a read-only probe as evidence. State changes only by reconciliation |
| X8 | Result received, Gateway crashed before storing | Grant `redeemed`, no stored result | `UNCERTAIN` `interrupted`. A late result is stored as evidence only |
| X9 | Verification done, result event cannot be committed | Effect verified, evidence missing | `UNCERTAIN` `unrecorded_success` or `unrecorded_failure`, outbox, ledger-degraded (ASSUR-004) |
| X10 | Gateway restarts during `VERIFYING` | Result stored | Verification is read-only. It may be re-run (bounded). Exhausted: `UNCERTAIN` |

## 7. The execution grant

| Field | Content |
|---|---|
| `grant_id` | `grt-` plus 32 hex, server-generated |
| `operation_id`, `approval_request_id`, `claim_id` | The operation it belongs to |
| `binding_digest` | The approved digest v2 |
| `plan_digest` | Digest of the *statement plan* the Gateway built from the validated operation (action template id, table, columns, keys, expected-before values, new values). The executor receives the plan, never SQL from the model |
| `issued_at`, `expires_at` | Short lifetime, default 60 seconds (Open, OD6-09) |
| `nonce` | Random, unique |
| Seal | HMAC over all fields with the **grant key**, a different key from the approval signing key, held by the Gateway and the executor only (F6-05) |

Redemption is an atomic update on `execution_grants` performed by the Gateway on the executor's request (`issued → redeemed`). A second redemption fails. The grant is not an approval: it proves only that the Gateway has already completed the protected path for exactly this plan.

## 8. WriterExecutor contract

* Runs under its own Windows service identity and SQL login (D11). The identity differs from `dq_reader`, `dataops_app` and administrators (ENV-008). Feasibility is open (F6-02).
* Accepts only a sealed grant on the local channel. Verifies the seal and the plan digest. Redeems the grant. Refuses any other input.
* Holds a fixed set of **statement templates**, one per catalogue action. It fills parameters. It never concatenates SQL text from input (INV-006).
* Opens one transaction. Sets the lock timeout and the overall time budget (D21: 5 seconds, 30 seconds). Checks the live target identity (ENV-005). Reads and locks the keyed rows. Compares expected-before. Applies the update with an expected-before predicate. Checks the row count. Commits or rolls back (DATA-004, DATA-005).
* Returns a typed result: counts, timings, `committed` or `rolled_back` with a closed reason code. No row contents.
* Has no approval key, no ledger credential and no model-facing interface. It cannot decide anything.
* SQL Server permissions are its own and independent. A denied statement is a definite failure that proves nothing ran (ENV-009, document 6).

## 9. The five execution things, kept apart

| Item | What it is | Status | Identity | Boundary |
|---|---|---|---|---|
| Existing recovery execution | `RecoveryRunner` and `RecoveryExecutor`, two actions, inside the backend | **Existing. Unchanged (D14)** | `dataops_app` | Allow-list not expanded. No database updates through it. Inline today (V-16) |
| Future database update execution | Typed single-table update through the Gateway | Proposed | Writer identity | Non-production only, empty allow-list until target approval |
| Dedicated writer MCP server | Model-facing proposal tools only | Proposed (D10) | Gateway service credential | No SQL, ledger or approval access |
| Privileged WriterExecutor | Performs the approved write | Proposed (D10, D11) | Writer Windows service identity | No decision authority |
| Independent read-only verifier | Reads the result on a separate path | Proposed (D13) | Read-only identity | No write path |

**D14 exception, stated plainly.** The existing recovery path executes in the backend process on the `dataops_app` identity and `RecoveryExecutor.verify` runs on the same object (V-14). That is accepted temporarily by decision D14. Phase 6 does not move it, wrap it, expand `RECOVERY_TARGET_ALLOWLIST`, add an action to it or route a database update through it. The exception ends only by a separate decision (OD6-07 covers its approval format, not its execution).

## 10. Failure and suspension behaviour

| Condition | Behaviour |
|---|---|
| Governance suspended | Gateway refuses to claim. In-flight operations are not interrupted. Verification and reconciliation continue (INV-013) |
| Ledger degraded | No new claim. Read-only functions and verification continue (FAIL-003, FAIL-004) |
| Policy registry invalid or unavailable | Fail closed. No fallback to the last good set (PADM-009) |
| Writer or its identity unavailable | `BLOCKED`. No fallback identity (FAIL-008) |
| Verifier unavailable | `UNCERTAIN` `verification_unavailable` after an executed write |
| Approval service unavailable | No decision and no consumption. The operation waits and then expires |
| Backend restart | Sweepers drive stuck operations by the rules in §6 |

## 11. Requirements for later phases

Gateway module, `dataops-writer` MCP server, WriterExecutor service, grant protocol, statement templates, environment registry, sweepers and reconciler. Feasibility: F6-02 (writer identity), F6-04 (verifier identity), F6-05 (grant channel and key), F6-06 (SQL Server lock and transaction behaviour on the real server).
