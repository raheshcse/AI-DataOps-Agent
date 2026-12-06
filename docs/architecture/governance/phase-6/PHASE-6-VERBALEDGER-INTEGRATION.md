# Phase 6 — VerbaLedger integration

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 7 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · **7. VerbaLedger integration** · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** Workstream 6.7. How the Phase 6 approval and execution path produces governance evidence for VerbaLedger, where the commit points are, and what happens when evidence cannot be committed. It builds on Phase 5 document 8 (events EV-01 to EV-34, commit points, audit checks) and on decision D24. It does not replace the existing ledger implementation.

---

## 1. What exists and what is intended

Today every governance event is written through `GovernanceRecorder` to a hash-chained JSONL ledger, and the runner reads its own attempt record back before it acts (V-13, V-25). The intended authoritative backend is immudb behind a single VerbaLedger service (D24). **immudb is not installed, configured or verified.** Phase 6 therefore designs the *interface* that both the current recorder and a future immudb service satisfy, and does not assume the future one exists.

## 2. The ledger port

The Gateway, `ApprovalService` and the sweepers depend on a small interface, not on a file or on immudb. The existing recorder is adapted to it. A future VerbaLedger service on immudb satisfies the same interface.

| Operation | Purpose | Notes |
|---|---|---|
| `commit(event) -> Receipt` | Append one governance event. Returns the entry id and, for immudb, the transaction id | Verified write. Fails closed (ASSUR-004) |
| `read_back(receipt) -> Event` | Fetch what was committed | Used at CP-3. The existing runner already reads its attempt back (V-13) |
| `verify(scope) -> VerifyResult` | Chain check plus, for immudb, inclusion and consistency proofs | `incomplete` is never `verified` (document 8 of Phase 5) |
| `health() -> LedgerHealth` | `healthy`, `degraded`, `unavailable` | Drives ledger-degraded mode |
| `export(range) -> Export` | Optional JSONL export. Non-authoritative | Checked against the ledger |

**Credential boundary (D24).** Only the VerbaLedger service module holds ledger credentials. Agents, MCP tools, the frontend and the WriterExecutor hold none. The verifier and executor never call the port. The Gateway and `ApprovalService` call it in-process through the service. A static check proves that no other module reads the ledger settings (test A-LED-04).

## 3. Required events

The sixteen categories required by the assignment map onto the Phase 5 events as follows. Event content and field lists are defined in Phase 5 document 8 §2 and are not repeated. "Existing" is the name the repository writes today, where there is one.

| Category | Events | Producer | Commit point | Existing today |
|---|---|---|---|---|
| Proposal creation | EV-01 | Gateway | CP-1 | EV-01: `recovery_proposed` |
| Risk classification | EV-03 | Gateway classifier | CP-1 | EV-03: none (rule id only in the request) |
| Invariant evaluation | EV-06 | VSL layer via Gateway | CP-1 | EV-06: gate decision record (`write_gate_decision`) |
| Policy evaluation | EV-05 | Policy evaluator via Gateway | CP-1 | EV-05: `preconditions_failed` |
| VSL authorisation | EV-07, EV-08 | VSL layer via Gateway | CP-1 | EV-07: gate decision record; EV-08: `approval_granted_by_policy` for policy path |
| Approval request | EV-09 | ApprovalService | CP-1 (before the request is shown) | EV-09: `approval_requested` |
| Approval decision | EV-10 | ApprovalService | CP-2 | EV-10: `approval_granted`, rejection entry |
| Approval rejection | EV-10 (decision `rejected`), EV-11 for refused attempts | ApprovalService | CP-2 | EV-10: `approval_granted`, rejection entry; EV-11: `approval_attempt_refused` |
| Approval expiry | EV-12 | Gateway sweeper | CP-2 | EV-12: status `expired` |
| Approval consumption | EV-14, EV-15 | Gateway + ApprovalService | CP-2 then CP-3 | EV-14: none (done in code); EV-15: `idempotency_claim_acquired` |
| Execution start | EV-16 | Gateway | CP-3 (before the effect) | EV-16: `recovery_attempt` |
| Execution result | EV-17 | Gateway | CP-4 | EV-17: `write_action` evidence |
| Verification result | EV-18 | Gateway | CP-4 | EV-18: `recovery_succeeded` or `recovery_verification_failed` |
| Failure | EV-19 (terminal `FAILED` or `BLOCKED`), EV-23 | Gateway | CP-1 to CP-4 | EV-19: `recovery_succeeded`, `recovery_failed`, `recovery_blocked` |
| Uncertain outcome | EV-20, EV-22 | Gateway | CP-4 or the outbox | EV-20: `recovery_uncertain`; EV-22: `recovery_escalated` |
| Suspension and reconciliation | EV-24, EV-25, EV-21, EV-32 to EV-34 | Governance authority, reconciler, VerbaLedger service | CP-5 | EV-24: TERMINAL entry; EV-25: `HUMAN_AUTHORISED_TRANSITION`; EV-21: reconciliation in claim store (`idempotency_claim_reconciled`); EV-32: none (written to the OperationsStore outbox first) |

Every event carries `operation_id`, `caused_by`, the policy set version and the correlation ids (Phase 5 document 8 §3). A record that lacks a required identifier is refused by the service.

## 4. Commit points around protected execution

| Point | Events committed | Rule | If the commit fails |
|---|---|---|---|
| CP-1 | EV-01 to EV-09 | Before the request is shown or an authorisation is used | `BLOCKED` `ledger_commit_failed`. Ledger-degraded. Nothing executes |
| CP-2 | EV-10 to EV-15 as they occur | Each approval change is recorded before it is reported | Decision reverts to `pending` (V-27). `BLOCKED` if after approval |
| **CP-3** | **EV-16 execution intent, read back with its receipt** | **Before the claim is consumed and before any grant exists** (INV-015, EXEC-008) | **Release the claim. `BLOCKED`. The approval is unspent. Nothing ran** |
| CP-4 | EV-17, EV-18, EV-19 | After the effect and verification | `UNCERTAIN` `unrecorded_success` or `unrecorded_failure`. Outbox. Ledger-degraded |
| CP-5 | EV-20 to EV-25, EV-32 to EV-34 | Reconciliation, suspension, ledger recovery | The case stays open |

Phase 6 refines one detail of Phase 5 document 8 §4: EV-09 (approval requested) is committed at CP-1, so the request is not shown to anyone until it is recorded. Phase 5 listed it under CP-2. The fail-closed behaviour is the same (CF6-15).

**The rule in one line.** The intent is durable before the side effect. If the effect happens and its result cannot be recorded, the system never says `SUCCEEDED`.

## 5. Sequence and outcomes

| Step | Ledger action | Operation state after |
|---|---|---|
| Proposal accepted | commit EV-01 | `PROPOSED` |
| Validation, classification, VSL | commit EV-02 to EV-08 | `VALIDATING` then `AUTHORISED` or `PENDING_APPROVAL` or `BLOCKED` |
| Approval requested, decided | commit EV-09, EV-10 | `PENDING_APPROVAL` then `APPROVED` or `REJECTED` |
| Revalidated and claimed | commit EV-14, EV-15 | `APPROVED` (claim reserved) |
| Intent committed, read back | commit EV-16 **then** consume | `EXECUTING` after redemption |
| Executor result | commit EV-17 | `VERIFYING` |
| Verification | commit EV-18 | `VERIFYING` |
| Terminal | commit EV-19 | `SUCCEEDED`, `FAILED` |

## 6. Ledger-degraded mode and the outbox

| Aspect | Design |
|---|---|
| Entry | A required commit fails, `health()` is `degraded` or `unavailable`, or `verify` fails. The Gateway writes EV-32 to the **outbox** first, sets `ledger_degraded`, and stops starting protected operations (FAIL-003) |
| What continues | Reads, investigations, proposals that stay in `PROPOSED` or `BLOCKED`, verification, reconciliation work. Proposals cannot be authorised |
| Outbox | Table `ledger_outbox` in the operations database. Holds bounded, secret-free events that must reach the ledger. It is not evidence of record. It is ordered and drained exactly once, oldest first, only when the ledger is healthy and verifies |
| Operations in flight | Each is individually settled as in document 5 §6. Any result that cannot be committed is `UNCERTAIN` with the matching `uncertain_kind` |
| Exit | The ledger is reachable, `verify` passes, the outbox is drained in order, and a person with the governance permission records `ledger_recovered` (EV-33). No timer exits the mode |
| Reconciliation after exit | Every `UNCERTAIN` operation created during the interval needs a person's decision. `AUD-10` checks that no intent falls inside the interval |
| Existing behaviour | A ledger write failure raises `GovernanceLedgerError` and the protected action does not run. A failure after execution gives `succeeded_unrecorded` or `uncertain` (V-13). Kept |

## 7. Reads, assurance and the Explorer

* **Verba Agent.** Existing read-only ledger tools and the approval and recovery governance reads only (Phase 4 §11.13). Phase 6 adds no tool. The proposed `GET /operations/{id}/evidence` is an API route that these tools may later call after a separate tool decision.
* **VerbaLedger Explorer.** Reads through the backend ledger API (`ledger:read`, GET only). It does not connect to immudb.
* **Audit checks.** The ten Phase 5 checks AUD-01 to AUD-10 read events only. Phase 6 requires that each can be evaluated from the events and fields defined here.

## 8. Evidence content

Events hold identifiers, codes, digests, counts, versions and bounded reason codes. They hold no secrets, no tokens, no chat text and no business row values (DATA-007, ASSUR-006). The before-image stays in the operation record under retention class 2. Ledger evidence follows retention class 3 and is not deleted with a conversation.

## 9. Requirements and unresolved

* The ledger port, the adapter over `GovernanceRecorder`, the outbox, the commit-point logic and the degraded-mode controller.
* immudb itself (Phase 4 F9 to F16): not decided here. Until it exists, CP-3 read-back uses the existing recorder and its existing `verify_or_raise`, and `receipt` is the existing entry id.
* Trusted ledger state storage (OD-01).
