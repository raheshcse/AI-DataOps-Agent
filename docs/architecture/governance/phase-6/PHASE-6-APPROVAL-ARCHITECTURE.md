# Phase 6 — Approval architecture

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 1 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** **1. Approval architecture** · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** Workstream 6.1. The complete human approval architecture: who creates, stores, shows, decides, expires, cancels, consumes and audits an approval. It starts from what the repository does today (evidence V-nn), then states the proposed architecture and what must be built later. Related: identity (document 2), digest (document 3), operation record (document 4), execution (documents 5 and 6).

---

## 1. Summary

Today an approval is a row in a private SQLite file, created by `ApprovalService.create_request`, decided through one HTTP route that also runs the recovery in the same request, and spent by an atomic update just before the recovery runner acts (V-01, V-09, V-15, V-16). That design is sound for the two existing recovery actions and **stays in place under the D14 exception**.

Phase 6 adds, beside it and without editing it, the architecture needed for protected database updates and for the Phase 5 model:

* The **Governance Gateway** coordinates every protected operation. It is the only creator of approval requests.
* The **operation record** (document 4) holds the operational state of each proposed operation. The approval holds only the approval.
* **Approval digest v2** (document 3) binds risk class, policy set version, environment, requester, expiry and the operation id.
* **Requester-is-not-approver** is enforced inside `ApprovalService` (document 2). Today it is not enforced anywhere (V-06, CF6-01).
* An approval decision **never executes inline** for new operations. It records the decision and the Gateway proceeds asynchronously (document 5, CF6-02).
* An **approval queue**, **cancellation** and **reconciliation** are exposed through new, permission-gated routes (document 8). They exist as service methods only today (V-12, V-11, V-15).

## 2. Who does what

The table answers the assignment's central question for the approval path. *Existing* components are named with their evidence.

| Component | Responsibility (Proposed unless marked) | Must never | Existing or new |
|---|---|---|---|
| DataOps Agent | Proposes a typed operation with cited evidence and a reason. Reads status of its own proposals | Supply risk, policy, permission, approval, requester identity, environment class or expiry. Create, decide, cancel or consume an approval (AUTH-004, HUM-002) | Existing agent. New writer-registry tools (Phase 4) |
| Verba Agent | Reads operations, approvals, decisions, ledger evidence and audit findings through read-only tools. Reports violations and uncertainty | Hold any write tool or approval authority (INV-003, ASSUR-005) | Existing seven read-only tools. No new tool in Phase 6 |
| Governance Gateway | Validates, classifies, evaluates, requests approval, verifies and claims approval, delegates execution, captures results, persists state, commits evidence | Hold SQL write credentials. Accept trusted fields from the agent | **New** (document 5). Wraps the existing `GovernedActionService` (V-24) |
| VSL authorisation layer | Evaluates PreNode, mandatory invariants and configurable policies and returns ALLOW, REQUIRE_APPROVAL or BLOCK with reason codes | Execute anything. Grant SQL permission (ENV-009) | Existing compiled gates and recorder (V-24). Policy evaluator and registry are Proposed (Phase 5) |
| ApprovalService | Owns approval records, sealing, expiry, single-use consumption, the claim, the requester-is-not-approver check and approver re-validation | Run an operation. Decide without an authenticated human. Mutate a consumed or terminal approval | **Existing** (V-01 to V-12). Extended additively with v2 methods |
| Approval store (repository) | Persists approvals, evidence metadata and claims with atomic conditional updates | Hold keys. Be the ledger | **Existing** `SqliteApprovalStore`. Stays separate from `OperationsStore` in the first stage (OD6-01) |
| OperationsStore | Persists the operation record, its event history, execution grants and the evidence outbox (document 4) | Be the authoritative ledger (D24) | **Existing** store, new tables via a new migration (V-19) |
| Approval API | Authenticates the caller, checks the HTTP permission, validates input and relays to services. Returns the stored state | Accept an approver name in a body. Decide on behalf of anyone (V-15) | Existing two routes plus new routes (document 8) |
| Human Approval Interface | Shows the exact bound operation and collects a decision from an authenticated person | Be the only enforcement point. Keep tokens. Offer an approve button the server will refuse without saying why (V-26) | Existing decision panel in the Streamlit operations dashboard. Queue and detail views are Proposed |
| VerbaLedger service | Commits and reads governance evidence. The only immudb client | Hand credentials to any other component (D24, ASSUR-003) | Existing recorder over a JSONL ledger. Service interface is Proposed (document 7) |
| WriterExecutor / existing RecoveryRunner | Executes a granted operation. Never decides | Read approvals, write the ledger, hold a model-facing interface (EXEC-007) | WriterExecutor is Proposed (D10). `RecoveryRunner` is Existing (V-13) |

## 3. The twelve approval operations

Each row says what exists, what is proposed, and what can be reused. "Reuse" means the existing method is called unchanged.

| # | Operation | Existing (evidence) | Proposed architecture | Reuse or new |
|---|---|---|---|---|
| AP-01 | Request creation | `ApprovalService.create_request(...)` validates ids, evidence refs (at most 20), re-validates the action, computes the v1 digest, writes `approval_requested` to the ledger, then inserts the row and the evidence metadata (V-07). Called by the recovery workflow | `ApprovalService.create_request_v2(operation)` called **only** by the Gateway after an AUTHORISED-with-approval decision (REQUIRE_APPROVAL). Takes a Gateway-built operation snapshot, never agent input. Writes EV-09 before insert. Stores digest v2 fields (document 3) | Method is new. Same pattern as the existing one |
| AP-02 | Request storage | Table `approval_requests` plus `approval_evidence` and `execution_claims` in the approvals SQLite file (V-01, V-10) | Additive migration of the same file: `digest_version`, `operation_id`, `risk_class`, `policy_set_version`, `policy_set_digest`, `on_behalf_of`, `environment_id`, `evidence_set_digest`, `cancelled_by`, `cancelled_at`. Existing rows read as `digest_version` 1 | Extend. No existing column changes |
| AP-03 | Retrieval | `SqliteApprovalStore.get`, `list(status)`; HTTP `GET /approvals/{request_id}` (V-15) | Same `get`. Route response gains v2 fields. A bound-operation summary is read from the operation record | Reuse and extend |
| AP-04 | Approval queue | `SqliteApprovalStore.list(status)` exists. **No route** lists approvals (V-15) | `GET /approvals?status=pending` with paging (limit 1 to 100, offset up to 10000, as the existing recoveries route) and filters for class, environment and action. Who may see which entries is open (OD6-05) | New route, existing store method |
| AP-05 | Approval detail | `GET /approvals/{request_id}` returns the summary (V-15) | Detail shows the exact bound operation: action, environment, database, table, permitted fields, exact parameters, bounded before-values, expected effect, evidence references, report status, risk class and rule, policy set version, requester, on-behalf-of, expiry, remaining time and reasons (HUM-004) | Extend |
| AP-06 | Decision (approve) | `approve` and `reject` through `_decide`. Re-computes the digest, tests expiry, then a conditional update, seals, writes `approval_granted`, links the ledger entry (V-06, V-27). Permission `recovery:approve:<action>` | Adds, **before** the update: requester-is-not-approver (document 2), approver permission recheck, v2 digest and policy-set-version check, operation state check (`PENDING_APPROVAL`). After the update the Gateway, not the HTTP call, continues the operation | Extend `_decide` |
| AP-07 | Rejection | `reject` records `rejected`, `decided_by`, reason; writes `approval_rejected` (V-06) | Same. Operation moves `PENDING_APPROVAL → REJECTED` (HUM-005, final). A rejection reason of at most 300 characters is kept | Reuse |
| AP-08 | Expiry | Applied lazily at decision time. `check()` reports `expired` without writing (V-28) | Keep lazy checks. Add an **expiry sweeper** in the Gateway that moves `PENDING_APPROVAL` and unclaimed `APPROVED` operations past `expires_at` to `EXPIRED` and writes EV-12. A time-of-use check stays authoritative; the sweeper is for visibility | New sweeper. Existing check reused |
| AP-09 | Cancellation | `ApprovalService.cancel` for `pending` or `approved`, sealed by the caller's permission. No route (V-12) | `POST /approvals/{request_id}/cancel` and `POST /operations/{id}/cancel`. Allowed to the requester or a holder of the approval permission for the action. Moves the operation to `CANCELLED` and the approval to `cancelled`. Writes EV-23. **Not possible after the claim** (document 5 stage 8) | New routes, existing method |
| AP-10 | Consumption | `claim_execution` then `consume` (atomic conditional update) in `RecoveryRunner.execute` (V-10, V-13) | Gateway order: reserve claim, commit execution intent, consume, issue grant (document 5 §6). Same atomic predicates plus operation id, digest version and policy set version | Reuse the primitives. New sequence |
| AP-11 | Audit history | Ledger entries per V-25. `GET /recoveries/{id}/governance` returns a view for a recovery (V-15) | Per-operation history = operation events (local, non-authoritative) joined to ledger events by `operation_id` (document 7). `GET /operations/{id}/evidence` | New |
| AP-12 | Status retrieval | Approval summary plus derived logical state (V-22). Recovery status via `GET /recoveries/{id}` | `GET /operations/{id}` returns the stored state and reason code (LIFE-007). The approval status is a separate field, never a substitute | New |

## 4. Approval status and operation state

The approval has six statuses (V-02). The operation has fourteen states (Phase 5 document 7, preserved in document 4). They are separate on purpose: an approval can be `consumed` while the operation is still `EXECUTING`.

| Approval status | Meaning | Operation state at that time | Who or what moves it |
|---|---|---|---|
| `pending` | Created, awaiting a person | `PENDING_APPROVAL` | `create_request_v2` |
| `approved` | A person decided, sealed, ledger entry linked | `APPROVED` | `approve` (a person) |
| `rejected` | A person refused | `REJECTED` (terminal) | `reject` (a person) |
| `expired` | Past `expires_at` before use | `EXPIRED` (terminal) | Time-of-use check or sweeper |
| `cancelled` | Withdrawn before the claim | `CANCELLED` (terminal) | Requester or authorised person |
| `consumed` | Spent by the claim winner | `EXECUTING` and later states | `consume` (Gateway, atomic) |

An approval can also become **unusable without a status change**: `check()` returns `invalid` for a changed digest, an invalid seal, a missing ledger entry, a revoked approver, a changed policy or a TERMINAL ledger entry since the request (V-08). In the new design the Gateway turns each such result into a `BLOCKED` operation with the reason code and an EV-13 or EV-14 event.

## 5. Requirements

| ID | Requirement | Source |
|---|---|---|
| AP-R01 | Only the Gateway creates approval requests. No HTTP route, agent tool or MCP tool creates one | INV-007, AUTH-004 |
| AP-R02 | The request is built from a Gateway-computed operation snapshot. Agent input is never copied into a trusted field | RISK-001, EXEC-002 |
| AP-R03 | One open approval per operation. A new material version of the operation is a new operation and a new approval (document 3 §9) | EXEC-002, D16 |
| AP-R04 | An approval decision is accepted only while the operation is `PENDING_APPROVAL` and the approval is `pending` | LIFE-001 |
| AP-R05 | A decision never executes anything for a new operation. Execution is started by the Gateway after the decision is stored | CF6-02, D22 |
| AP-R06 | Rejection, expiry and cancellation are final for that approval | HUM-005, LIFE-002 |
| AP-R07 | A person cannot cancel another person's request unless they hold the action's approval permission | HUM-003 |
| AP-R08 | Every state change of an approval writes a ledger event before the change is reported to the caller | ASSUR-001, INV-015 |
| AP-R09 | An approval is evidence of permission to run exactly one bound operation. It is not a SQL permission | ENV-009, INV-022 |
| AP-R10 | If the ledger cannot record a decision, the decision does not stand (reverts to `pending`, or stays unusable as today) | V-27, FAIL-003 |

## 6. Human Approval Interface requirements (Proposed)

The existing decision panel (V-26) already passes the approver's own token and keeps nothing. The proposed interface adds:

1. **Queue.** Pending approvals with class, action, environment, target, requester, time remaining. Sorted by expiry.
2. **Detail.** Every bound field in §3 AP-05, with a visible *policy set version* and *digest version*, and the bounded before-values. Values are masked per policy and never include secrets (DATA-007).
3. **Decision.** Approve or reject with a required reason, a confirmation that the exact bound operation was reviewed, and the approver's own credential. A clear, server-sourced reason when refused (for example `requester_cannot_approve`).
4. **No client-side authority.** The interface may hide the approve button for the requester, but the server check is the only enforcement (document 2 §5).
5. **Stale warnings.** It shows when the operation, the policy set or the target changed after it loaded the page, and refuses to submit a decision for a changed digest.
6. **Verba view.** Read-only, through the existing ledger tools and the Explorer. No decision control.

These are requirements for a later UI phase. No UI code is designed or changed here.

## 7. Reuse and gaps

| Existing component | Verdict | Reason |
|---|---|---|
| `ApprovalService` seal, check, consume, claim, reconcile, cancel | Reuse | Correct atomic patterns (V-08 to V-12) |
| `ApprovalService._decide` and `create_request` | Extend additively | No requester check, v1 digest only (V-03, V-06) |
| `SqliteApprovalStore` and its separate file | Reuse, add columns | Atomic conditional updates already proven. Cross-file consistency protocol needed (document 4 §8, OD6-01) |
| `POST /approvals/{id}/decision` | Keep for the existing recovery path. New operations use the same route without inline execution | Existing behaviour is the D14 exception (V-16) |
| `RecoveryService`, `RecoveryWorkflow`, `RecoveryRunner` | Unchanged | D14. Their allow-list is not expanded (V-14) |
| `OperationsStore` | Extend with new tables | No operation, conversation or turn table exists (V-19) |
| Ops dashboard decision panel | Reuse the pattern, add queue and detail | V-26 |
| A list/queue route, cancel route, reconcile route, operation routes | New | V-15 |

## 8. Unresolved dependencies

* OD6-01: one database or two for approvals and operations.
* OD6-02: whether the person who instructed the agent counts as the requester.
* OD6-05: queue visibility and filtering rules.
* F6-01: Phase 4 questions F5 (secret store) and F6 (production authentication) gate production-grade approval security.

See document 11.
