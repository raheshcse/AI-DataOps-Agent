# Phase 6 — Execution verification

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 6 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · **6. Execution verification** · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** Workstream 6.6. How an executed operation is checked independently, when an operation may become `SUCCEEDED`, and how partial, interrupted and uncertain executions are handled. An unverifiable or unrecorded effect is never reported as success and is never retried automatically.

---

## 1. Summary

The writer's own success response is never enough. After the write commits, a **separate read-only component on a separate path** reads the real state and compares it with the expected-after state bound in the approval. Only when execution, verification and their evidence are all recorded does the Gateway write `SUCCEEDED`. Anything unclear becomes `UNCERTAIN`, which stops further automated work on the target until a person reconciles.

## 2. Pre-execution checks

All run in the Gateway before the claim and again, where marked, inside the executor immediately before the statement.

| ID | Check | Where | On failure | Rule |
|---|---|---|---|---|
| PC-01 | Operation is in `AUTHORISED` or `APPROVED` and not past expiry | Gateway | `EXPIRED` or `BLOCKED` | EXEC-004 |
| PC-02 | Digest v2 recomputed, seal valid, independent rebuild equals the approved digest | Gateway | `BLOCKED` | EXEC-002, EXEC-003 |
| PC-03 | Approver still holds the permission and is not the requester | Gateway | `BLOCKED` | HUM-001 |
| PC-04 | Risk class recomputed equals the bound class | Gateway | `BLOCKED` | RISK-008 |
| PC-05 | Policy set version and digest equal the active set | Gateway | `BLOCKED` `policy_set_changed` | INV-010 |
| PC-06 | Environment is `non_production_approved`. Target database, table, columns and operation are on the allow-list entry | Gateway | `BLOCKED` | ENV-001 to ENV-004 |
| PC-07 | Governance is not suspended, the ledger is healthy and verifies | Gateway | `BLOCKED` | INV-013, FAIL-003 |
| PC-08 | No open or uncertain claim for the operation key or the target | Approval store, operations index | `BLOCKED` | EXEC-010, FAIL-006 |
| PC-09 | Evidence set digest unchanged | Gateway | `BLOCKED` | DQ-002 |
| PC-10 | Live target identity (server and database) equals the bound target | Executor, inside the transaction | `FAILED` (nothing ran) | ENV-005 |
| PC-11 | Keys exist, count within the cap (D21: 1 to 5 for MODERATE, hard cap 25), rows locked | Executor | `FAILED` | DATA-003 |
| PC-12 | Expected-before values equal the current values for every key and field | Executor | `FAILED` | DATA-004 |
| PC-13 | Writer identity is the dedicated identity (not `dq_reader`, `dataops_app`, an administrator) | Executor | `FAILED` | ENV-008 |
| PC-14 | Grant valid, unexpired, seal and plan digest match, redeemed once | Gateway + executor | `BLOCKED` or `FAILED` | EXEC-007 |

## 3. Transaction boundaries, concurrency and time limits

One operation is one transaction on one table (D23 defers insert, delete and batch). The design below is the **contract**; SQL Server behaviour has not been run against a real server and is Unverified (F6-06).

```text
BEGIN TRANSACTION
  SET LOCK_TIMEOUT 5000                      -- D21: 5 seconds
  verify live target identity                -- PC-10
  SELECT key, permitted columns, row-hash(other columns)
     FROM table WHERE key IN (...) WITH (UPDLOCK, ROWLOCK)   -- before-image
  compare to expected-before                 -- PC-12, else ROLLBACK -> FAILED
  UPDATE table SET col = @new
     WHERE key = @k AND col = @expected      -- expected-before predicate per key
  rows affected must equal key count         -- else ROLLBACK -> FAILED
  SELECT same rows again (after-image digest) -- inside the transaction
COMMIT                                       -- the one durable point
```

| Aspect | Design | Existing equivalent |
|---|---|---|
| Time budget | 30 seconds total for the operation (D21). The executor aborts and rolls back when exceeded | None for updates. The recovery path has pre-checks only |
| Lock timeout | 5 seconds (D21). A lock timeout or deadlock victim is a definite rollback | None |
| Statement scope | Parameterised, fixed template per action. No dynamic SQL (INV-006) | Allow-listed actions with strict parameter models (V-14) |
| Concurrency | Row locks held to commit. Expected-before predicate stops a lost update. Another change between before-image and update gives a rowcount mismatch and a rollback | Precondition check, claim (V-13) |
| Per-target limit | One in-flight operation per target (index `ux_operations_inflight_target`) | One active recovery per incident (V-20) |
| Idempotency | Operation key (document 3 §7). A repeated proposal cannot start a second run while one is open or uncertain | Existing claim table (V-10) |
| Commit ambiguity | If the connection is lost after COMMIT was sent, the result is unknown and is **UNCERTAIN**, never FAILED | Existing: exception during execution is UNCERTAIN (V-13) |

## 4. Before-image and after-image evidence

* **Before-image.** Bounded values of the permitted fields and a row hash of the other columns for each key, read inside the transaction. Stored in `operations.before_image_json` (operational, not the ledger). Its digest is bound in the approval (`expected_before_digest`). The approver sees the same values.
* **After-image (in transaction).** The digest of the same rows after the update and before commit. Stored as `after_image_digest`.
* **After-image (independent).** What the verifier reads after commit, on its own connection. Its digest is stored as `verification_digest`.
* **Ledger content.** The ledger carries **digests, counts, identifiers and codes only**, never row values (DATA-007, ASSUR-006).

## 5. The independent verifier

| Property | Requirement |
|---|---|
| Identity | A dedicated read-only SQL identity, different from the writer, `dataops_app` and `dq_reader` where policy requires (D13, F6-04) |
| Path | A separate process or component and a separate connection. It never receives the executor's connection or result as proof |
| Input | `operation_id`, the target, the keys, the permitted fields, the expected-after values and the row-hash of the other columns taken before. It receives the *expected* state from the Gateway, not from the executor |
| Checks | For every key: each permitted field equals the new value. The row-hash of non-permitted columns equals the before value. Each key exists exactly once. The count of key rows equals the count of keys |
| What it cannot show | That no row outside the key set changed. That is guarded by the statement predicate and the rowcount check (PC-12) and is stated, not claimed, as verification |
| Output | `passed`, `failed` or `inconclusive`, an after-image digest, a count, a timestamp and the verifier identity. No row values leave the verifier except bounded fields in the operation record |
| Failure | If the verifier cannot run or returns an error, the answer is `unavailable`, which means `UNCERTAIN`, never a pass |
| Retries | Verification is read-only, so it may be retried a bounded number of times (default 3) on error. Execution is never retried |

## 6. When an operation may become `SUCCEEDED`

All eight conditions must hold at once. If any fails, the operation cannot be `SUCCEEDED`.

| ID | Condition | Evidence |
|---|---|---|
| SC-1 | The grant was redeemed and the executor reported `committed` with a row count equal to the key count | `executor_result_json`, EV-17 |
| SC-2 | The verifier ran after the commit on its own identity and path | EV-18, verifier id |
| SC-3 | Every permitted field of every key equals the approved new value | `verification_digest` |
| SC-4 | Non-permitted columns are unchanged | Row-hash comparison |
| SC-5 | The verifier identity differs from the executor identity | EV-17 and EV-18 identities |
| SC-6 | EV-16 (intent), EV-17 (result) and EV-18 (verification) are committed and read back with receipts | Receipts in the record |
| SC-7 | The ledger was healthy for the whole operation (no `ledger_degraded` interval) | AUD-10 |
| SC-8 | The claim is settled `succeeded` and EV-19 (terminal) is committed | Claim table, EV-19 |

The same conditions justify the single existing success status `executed` of the recovery path only in part: it has an independent *check* but runs it on the same object (V-14), and it has a separate status `succeeded_unrecorded` when enforcement evidence is missing (V-13). Phase 6 keeps that honesty and does not strengthen the recovery path (D14).

## 7. Verification outcomes

| Executor said | Verifier said | State | Reason |
|---|---|---|---|
| `committed` | `passed`, evidence recorded | `SUCCEEDED` | All of SC-1 to SC-8 |
| `committed` | `passed`, ledger result commit failed | `UNCERTAIN` | `unrecorded_success`. Outbox. Ledger-degraded |
| `committed` | `failed`, values equal the before-image | `FAILED` or `UNCERTAIN` | If the executor's commit is unconfirmed, `UNCERTAIN`. If the executor confirmed commit but the effect is absent, a real inconsistency: `UNCERTAIN` and escalate |
| `committed` | `failed`, a third value | `UNCERTAIN` | Another writer or partial effect. Cannot be attributed |
| `committed` | `unavailable` or `inconclusive` | `UNCERTAIN` | `verification_unavailable` |
| `rolled_back` with a definite reason | Not needed (probe optional) | `FAILED` | The transaction did not commit. No effect |
| No result | Probe attached as evidence only | `UNCERTAIN` | `interrupted` |
| `committed` | `passed`, but verifier identity equals executor identity | `UNCERTAIN` | Independence broken (SC-5). An internal fault |

## 8. Failure, partial, interrupted and uncertain execution

| ID | Situation | Is an effect possible | State | Next |
|---|---|---|---|---|
| VF-01 | Pre-condition mismatch, row count mismatch, lock timeout, deadlock victim, permission denied | No (rolled back) | `FAILED` | New proposal if still wanted |
| VF-02 | Statement error before COMMIT | No | `FAILED` | As VF-01 |
| VF-03 | Executor time budget exceeded before COMMIT sent | No, after rollback is confirmed. Otherwise unknown | `FAILED` if rollback confirmed, else `UNCERTAIN` | Reconcile if uncertain |
| VF-04 | Connection lost after COMMIT was sent | Possibly | `UNCERTAIN` `interrupted` | Reconcile |
| VF-05 | Executor process terminated after redeeming the grant | Possibly | `UNCERTAIN` `interrupted` | Reconcile |
| VF-06 | Gateway restart with a redeemed grant and no stored result | Possibly | `UNCERTAIN` `interrupted` | Reconcile |
| VF-07 | Partial effect (multi-row or multi-statement) | Cannot occur by design (single transaction). If observed, treat as a defect | `UNCERTAIN` | Reconcile and raise a defect |
| VF-08 | Verifier mismatch with an unknown third value | Possibly | `UNCERTAIN` `verification_mismatch` | Reconcile |
| VF-09 | Verifier unavailable | Yes (the write committed) | `UNCERTAIN` `verification_unavailable` | Re-run verification, then reconcile |
| VF-10 | Result event cannot be committed | Yes | `UNCERTAIN` `unrecorded_success` or `unrecorded_failure` | Outbox drain, then reconcile |
| VF-11 | Late result arrives after `UNCERTAIN` was set | As reported | State unchanged. Result stored as evidence | Reconcile using it |
| VF-12 | Clock jump or skew near expiry | None | Expiry is decided only by the Gateway clock at the time of use | None |

## 9. Handling an uncertain outcome

1. The Gateway sets `UNCERTAIN`, the claim `uncertain`, and writes EV-20 and an escalation EV-22. If the ledger is down the outbox keeps them (document 7).
2. A **target barrier** blocks any new protected operation on that target (index `ux_operations_inflight_target`).
3. The Gateway may run read-only probes and attach the results as evidence. It does **not** change state from them.
4. A person with `recovery:reconcile` (not the requester, OD6-06) reads the evidence, decides *effect absent* or *effect present as expected*, and records the decision with a reason (EV-21).
5. To end in `SUCCEEDED` a fresh verification pass and recorded evidence are required. To end in `FAILED` the evidence must show the effect is absent. If the evidence shows a different state, the operation is `FAILED` with a note and the correction is a **new** proposal. Executable compensation is out of scope (OD-05).
6. There is **no automatic retry** at any layer: not in the agent, the Gateway, the executor or a sweeper (INV-016, LIFE-005).

## 10. Existing recovery verification (for accuracy)

The runner verifies after the effect with `executor.verify` and treats `not verified` as `verification_failed` and an exception as `uncertain` (V-13). The existing reconcile turns an interrupted run into `recovery_uncertain` and never retries (V-21). The service method that releases an uncertain claim exists with no HTTP route (V-11). These behaviours are kept.

## 11. Requirements and unresolved

Verifier component and identity (F6-04). Statement templates and the executor (F6-02, F6-06). Reconcile route and permission (OD6-03, OD6-06). Numeric limits beyond D21 are Phase 5 open decision OD-03.
