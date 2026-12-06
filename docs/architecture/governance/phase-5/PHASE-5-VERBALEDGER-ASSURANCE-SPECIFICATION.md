# Phase 5 — VerbaLedger assurance specification

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 8 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · **8. VerbaLedger assurance specification** · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The governance evidence model and assurance design (Workstream I), built around decision D24: **immudb is the approved authoritative persistence layer for VerbaLedger**. **Today the authoritative ledger is a hash-chained JSONL file, and immudb is an unverified optional replica. immudb is not installed, configured or operational.** Everything below that depends on immudb is Proposed. Detailed current-state findings, the verification design and the migration risks are in Phase 4 §11.13.

---

## 1. Principles (all from approved decisions)

1. **The VerbaLedger service is the only component that communicates with immudb.** Agents, MCP tools, MCP servers and the Streamlit frontend never connect to it (INV-019, ASSUR-003, D24 point 4).
2. **SQLite OperationsStore** keeps operational state, conversations, investigations, approval records and the evidence outbox. It is not the authoritative ledger.
3. **SQL Server** keeps business data only.
4. **JSONL** may remain as an optional export, backup or migration format. It is never authoritative.
5. **Required evidence that cannot be committed fails closed before protected execution.** If an action has already executed and its result evidence cannot be committed, the operation is recorded as UNCERTAIN (`unrecorded_success` or `unrecorded_failure`), the system enters ledger-degraded mode, and no unsafe subsequent execution is allowed until reconciliation.
6. Evidence holds identifiers, codes, digests and bounded text. No secrets, chat text or raw record values (DATA-007, ASSUR-006). Before-images stay in the OperationsStore.

## 2. Events that must be recorded

34 events. *Existing event or kind* names what the repository already writes today (from `docs/governance-catalogue.md`). "none" means the event is new.

| ID | Event | When | Required evidence fields | Existing event or kind | Rule |
|---|---|---|---|---|---|
| EV-01 | operation_proposed | Typed proposal accepted from the agent | operation_id, incident_id, investigation_id, action_type, target, parameters digest, evidence ids, proposer subject, turn id | `recovery_proposed` | ASSUR-001 |
| EV-02 | validation_result | Schema and parameter validation outcome | operation_id, action_type, result, failed fields (names only), schema version | `recovery_action_rejected` on failure | TOOL-004 |
| EV-03 | risk_classified | Deterministic classification | operation_id, risk class, rule id, risk_policy_version, input digest | none (rule id only in the request) | RISK-009 |
| EV-04 | target_validated | Environment class and allow-list check | operation_id, target, environment class, allow-list entry id and version, live-target result | `recovery_failed` on refusal | ENV-001 |
| EV-05 | policy_evaluated | Configurable policy evaluation | operation_id, policy_set_version, policy ids and versions used, outcome, reason codes | `preconditions_failed` | PADM-005 |
| EV-06 | invariant_evaluated | Evaluation of the mandatory invariants | operation_id, invariant ids checked, result per invariant, evaluator version | gate decision record (`write_gate_decision`) | INV-001 |
| EV-07 | prenode_result | VSL PreNode decision | operation_id, decision_id, primitive name, verdict, reason codes | gate decision record | EXEC-006 |
| EV-08 | vsl_authorisation | VSL authorisation decision (policy or pending a person) | operation_id, decision_id, path (autonomous or human), binding digest, policy set version | `approval_granted_by_policy` for policy path | INV-001 |
| EV-09 | approval_requested | Approval request created | request_id, operation_id, digest, risk class, expiry, requester | `approval_requested` | HUM-004 |
| EV-10 | approval_decided | A person approves or rejects | request_id, decision, approver subject, decided_at, seal verdict, reason code | `approval_granted`, rejection entry | HUM-001 |
| EV-11 | approval_attempt_refused | Decision refused | request_id, subject, reason code | `approval_attempt_refused` | AUTH-001 |
| EV-12 | approval_expired | Expiry reached or detected | request_id, expires_at, detected_at | status `expired` | EXEC-004 |
| EV-13 | approval_invalidated_by_policy | A policy set change invalidated it | request_id, old and new policy set version, impact class | none | PADM-007 |
| EV-14 | approval_revalidated | Pre-execution revalidation | request_id, checks list with result, policy set version, live target | none (done in code) | EXEC-006 |
| EV-15 | approval_claimed | Atomic claim | request_id, idempotency key, claim id | `idempotency_claim_acquired` | EXEC-005 |
| EV-16 | execution_intent | Attempt recorded before the effect | operation_id, claim id, grant id, executor identity name, ledger receipt | `recovery_attempt` | EXEC-008 |
| EV-17 | execution_result | Executor result | operation_id, outcome (applied, rolled_back, error class), rows expected and changed, duration | `write_action` evidence | DATA-004 |
| EV-18 | verification_result | Independent verification | operation_id, verifier name and identity, expected, observed (digests), result | `recovery_succeeded` or `recovery_verification_failed` | LIFE-004 |
| EV-19 | operation_terminal | Final state recorded | operation_id, final state, reason code, caused_by chain head | `recovery_succeeded`, `recovery_failed`, `recovery_blocked` | LIFE-006 |
| EV-20 | operation_uncertain | UNCERTAIN recorded | operation_id, reason code (`timeout`, `interrupted`, `unrecorded_success`, `unrecorded_failure`, `verification_unavailable`), last known step | `recovery_uncertain` | INV-016 |
| EV-21 | operation_reconciled | Human reconciliation | operation_id, reconciler subject, evidence examined, resulting state | reconciliation in claim store (`idempotency_claim_reconciled`) | HUM-006 |
| EV-22 | escalation | Hand-over to a person | operation_id, reason, escalated_to | `recovery_escalated` | FAIL-007 |
| EV-23 | operation_transition | Any state change | operation_id, from, to, reason code, actor | none | LIFE-006 |
| EV-24 | governance_suspended | Suspension | entry id, cause, actor | TERMINAL entry | FAIL-002 |
| EV-25 | governance_re_enabled | Human re-enablement | terminal entry id, authority, authorised_by | `HUMAN_AUTHORISED_TRANSITION` | FAIL-002 |
| EV-26 | policy_proposed | Policy change proposed | policy id, new version, content digest, proposer, rationale, evidence refs | none | PADM-001 |
| EV-27 | policy_validated | Validation and impact analysis | policy id, version, validation result, impact class, affected pending count | none | PADM-006 |
| EV-28 | policy_decided | Policy change approved or rejected | policy id, version, approver, decision | none | PADM-004 |
| EV-29 | policy_activated | Activation | policy set version, set digest, activated_by, previous set version | none | PADM-005 |
| EV-30 | policy_suspended_or_rolled_back | Suspension or rollback | policy id, resulting set version, actor, reason | none | PADM-008 |
| EV-31 | admin_action | Other administrative action (allow-list change, environment registry change, role mapping change, enablement gate change) | action, target object, actor, before and after digests | none | PADM-004 |
| EV-32 | ledger_degraded | Ledger could not commit required evidence | operation_id (if any), step, outbox record id | none (written to the OperationsStore outbox first) | FAIL-003 |
| EV-33 | ledger_recovered | Outbox reconciled and ledger verified | outbox range, verification result, actor | none | FAIL-003 |
| EV-34 | ledger_verification_failed | Integrity check failed | check, first failing sequence or transaction, actor | none | ASSUR-007 |

## 3. Correlation identifiers

| Identifier | Meaning | Where it first appears | Today |
|---|---|---|---|
| `operation_id` | One protected operation from proposal to terminal state | EV-01 | New (CF-13) |
| `incident_id`, `investigation_id` | The case and the evidence it rests on | EV-01 | Existing |
| `decision_id` | The VSL decision | EV-06, EV-07, EV-08 | Existing |
| `request_id` | The approval request | EV-09 | Existing |
| `claim_id`, `idempotency_key` | The execution claim | EV-15 | Existing |
| `grant_id` | The sealed single-use grant for the executor | EV-16 | New |
| `binding_digest` | Approval binding (v2) | EV-08, EV-09, EV-14 | Existing (v1) |
| `policy_set_version` and its digest | The rules in force | every decision event | New |
| `risk_policy_version`, `invariant_evaluator_version` | Versions of the classifier and the evaluator | EV-03, EV-06 | New |
| `turn_id`, agent id | The chat turn and the agent that proposed | EV-01 | Proposed |
| Actor subject | The authenticated subject, or the policy principal | decision events | Existing |
| `caused_by` | Entry id of the cause, building the chain | every event after the first | Existing |
| Ledger receipt (transaction id) | Proof of commit under D24 | every committed event | New (immudb) |

Every event carries `operation_id` and `caused_by` (ASSUR-002). An event missing a required identifier is refused by the service.

## 4. Commit points

| Point | Events committed | If the commit fails |
|---|---|---|
| CP-1 before the approval request or authorisation is used | EV-01 to EV-08 | BLOCKED `ledger_commit_failed`. Ledger-degraded. Nothing executes |
| CP-2 before the claim | EV-09, EV-10, EV-13, EV-14, EV-15 | BLOCKED. Approval unspent |
| CP-3 before the first statement of the effect | EV-16 `execution_intent` with the receipt read back | BLOCKED. Approval unspent (EXEC-008, INV-015) |
| CP-4 after the effect | EV-17, EV-18, EV-19 | State UNCERTAIN (`unrecorded_success` or `unrecorded_failure`). Outcome held in the OperationsStore outbox. Ledger-degraded (ASSUR-004) |
| CP-5 on reconciliation | EV-20 to EV-22, EV-23 | The operation stays UNCERTAIN |
| CP-P policy changes | EV-26 to EV-31 | The change does not take effect (PADM-005) |

The outbox holds only what is needed to finish the record and to tell a person what happened. It is not evidence of record. Draining it needs the ledger to be reachable and to verify (EV-33).

## 5. How immudb supports verification (target design, Proposed)

These points are detailed in Phase 4 §11.13.4 and are not repeated. They are **Unverified** against any immudb server, because none was available.

| Level | Support from immudb |
|---|---|
| V1 verified write | Inclusion proof and consistency proof against the client's trusted state. The transaction id is the receipt stored with the operation record |
| V2 verified read | Single events (`/ledger/events/{id}`, `/ledger/trace`) are verified reads |
| V3 full verification | Existing VSL chain check over every entry plus consistency from the trusted state to the current state. Any gap makes the result `incomplete`, never `verified` |
| V4 export check | Compares an export with immudb (section 9) |

The VSL entry (sequence, `prev_hash`, `entry_hash`, payload) is preserved byte for byte. immudb proofs add to it and do not replace it. Rollback detection depends on a trusted state held outside immudb (open decision OD-01, Phase 4 F11).

## 6. What exists today versus the target

| Item | Existing | Target (D24) |
|---|---|---|
| Authoritative store | JSONL file `data/governance_ledger.jsonl` | immudb behind the VerbaLedger service |
| Chain | vsl-core hash chain, verified by the recorder and `LedgerReader` | Same chain plus immudb proofs |
| immudb | Optional `LEDGER_BACKEND=immudb`: JSONL file plus verified replication. Not configured, never run | Authoritative |
| Writers | `GovernanceRecorder` | VerbaLedger service (the recorder becomes its append side) |
| Readers | Recorder, recovery service, `LedgerReader` (reads the file), `audit_cli` | Through the service only |
| Failure | Ledger write failure raises `GovernanceLedgerError`, no protected action | Same, plus outbox and ledger-degraded mode |

## 7. Independent assurance by Verba (Existing tools, read-only)

Verba retrieves and verifies evidence with its seven read-only tools (permission `ledger:read`; `get_approval` also needs `approval:read`, `get_recovery_governance` also `recovery:read`). It has no write path (INV-003, ASSUR-005). Phase 5 adds no Verba tool. A new tool is a new decision.

**Existing semantic audit** (`GET /ledger/audit`, five checks): `no_monitoring_gaps` (only with a gap limit), `drift_flagged_monitor_has_pre_node`, `pre_node_has_verification`, `insufficient_verification_has_specification_update`, `terminal_has_human_authorised_transition`.

**Phase 5 audit checks (Proposed).** They read events only and can be exposed through the same read-only audit route and the same Verba tool:

| ID | Check | Rules |
|---|---|---|
| AUD-01 | Every EXECUTING transition has an earlier `approval_claimed` and `execution_intent`, both with committed receipts | INV-015, EXEC-008 |
| AUD-02 | Every SUCCEEDED has a passing `verification_result` made by a verifier identity different from the executor identity | INV-017, LIFE-004 |
| AUD-03 | Every approving `approval_decided` has an approver different from the requester and the approver held the permission when deciding | INV-012, HUM-001, HUM-003 |
| AUD-04 | No `approval_claimed` occurs at or after the approval's `expires_at`, or after `approval_expired` | INV-009, EXEC-004 |
| AUD-05 | Each approval id has at most one `approval_claimed` | INV-009, EXEC-005 |
| AUD-06 | The `policy_set_version` at `approval_claimed` equals the version bound at `approval_requested` | INV-010 |
| AUD-07 | Every UNCERTAIN has an escalation, and no later EXECUTING exists for the same target or idempotency key before an `operation_reconciled` | INV-016, FAIL-006, FAIL-007 |
| AUD-08 | No `execution_intent` names a target outside the allow-list version in force or outside an approved non-production environment | INV-004, INV-005 |
| AUD-09 | Every `policy_activated` has a preceding `policy_validated` with an impact class and distinct author and approver subjects | PADM-004, PADM-006 |
| AUD-10 | No `execution_intent` falls inside a `ledger_degraded` interval | FAIL-003, EXEC-008 |

A failed check does not by itself stop a running operation. It is reported as an assurance finding. A failed *integrity* check (V3) blocks protected execution (ASSUR-007).

## 8. Failure and suspension evidence

Suspension (EV-24), re-enablement (EV-25), ledger degraded (EV-32), ledger recovered (EV-33) and ledger verification failed (EV-34) are events like any other. If the ledger itself is the problem, the event is written to the OperationsStore outbox first and committed later. During the gap the system shows `ledger_degraded` state and no protected operation starts.

## 9. JSONL export

* Retained as an optional export, backup or migration format. It is produced from immudb reads, labelled non-authoritative in its manifest and never written in the append path.
* Check against immudb (read-only): recompute the chain over the export, then compare each entry with the immudb record. Result is `match`, `prefix` (normal, the export is older), `mismatch` (alert) or `ahead` (alert: possible rollback or tampering).
* The existing JSONL files, the historical fixture and the export format remain valid inputs for a one-time migration that preserves entries verbatim (Phase 4 §11.13.7).

## 10. Retention

VerbaLedger evidence is retention class 3 (Phase 4 §11.11). It is not subject to conversation deletion. Phase 5 adds no delete, truncate, rewrite or expiry path. Any retention or archival decision is a governance decision with its own approval.

## 11. Tests required (Proposed)

| Test | Proves |
|---|---|
| A-LED-01 | Every event kind in section 2 is written and read back for each worked example in document 6 |
| A-LED-02 | An entry missing a required identifier is refused |
| A-LED-03 | Failing commit at CP-1, CP-2, CP-3 stops execution. Failing commit at CP-4 gives UNCERTAIN, never SUCCEEDED |
| A-LED-04 | Only the VerbaLedger service module holds immudb settings (static check) |
| A-LED-05 | Each audit check AUD-01 to AUD-10 detects a constructed violation and passes on a clean ledger |
| A-LED-06 | Export check returns `match`, `prefix`, `mismatch` and `ahead` for constructed cases |
| A-LED-07 | The outbox is drained exactly once and in order, and its entries are not evidence of record |
