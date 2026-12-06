# Phase 5 — Failure and suspension model

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 9 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · **9. Failure and suspension model** · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** What happens when governance, approval, execution, verification or ledger services fail (Workstream J). Every failure fails closed. **A temporary outage is never a governance decision.**

---

## 1. Principles

1. **Unavailability is not a decision** (FAIL-005). An outage never counts as an allow, never consumes an approval, never writes an approval or authorisation, and never uses a cached allow.
2. **Before the effect, fail to BLOCKED.** The approval stays unspent where possible (FAIL-001).
3. **After the effect, never claim more than is known.** Unknown or unrecorded results become UNCERTAIN (INV-016, LIFE-004).
4. **Read-only functions continue** where their own dependencies work and report `unavailable` otherwise (FAIL-004).
5. **No fallback to a more powerful or different identity.** The writer never falls back to `dataops_app` or `dq_reader` (FAIL-008).
6. **Reconcile before the next protected operation** where the previous result is unknown or unrecorded (FAIL-006).

## 2. Failure catalogue

Columns answer the five questions of the assignment: does it block the operation, does it suspend protected execution, does it need human investigation, do safe read-only functions continue, is reconciliation needed before another protected operation.

| # | Failure | Effect | Blocks the operation | Suspends protected execution | Human investigation | Read-only continues | Reconciliation before the next protected operation | Behaviour and rules |
|---|---|---|---|---|---|---|---|---|
| FM-01 | VSL service unavailable | Gate cannot decide | Yes | Yes, while it lasts | Yes if it persists | Yes | No (nothing ran) | `governance_error`; BLOCKED; approval unspent (FAIL-001, INV-014) |
| FM-02 | Policy registry unavailable | No policy set can be read | Yes | Yes, while it lasts | Yes if it persists | Yes | No | BLOCKED `policy_registry_unavailable`; no cached allow (PADM-009) |
| FM-03 | Invalid policy configuration | Active set fails validation or digest | Yes | Yes | Yes | Yes | No | BLOCKED; alarm; last good set is not silently used (PADM-009) |
| FM-04 | Approval service unavailable | Cannot create, check or consume | Yes | Yes, for protected execution | Yes if it persists | Yes | No | BLOCKED; nothing consumed (FAIL-005) |
| FM-05 | Approval expired | Time to live reached | That operation only | No | No | Yes | No | EXPIRED; new proposal needed (EXEC-004) |
| FM-06 | Permission revoked | Caller no longer holds the permission | That operation only | No | If unexpected | Yes | No | BLOCKED at revalidation; approval unspent (AUTH-002) |
| FM-07 | Database connection failure | Cannot reach the target | That operation | No (unless repeated) | If repeated | Yes | If a statement may have run, yes | Before the effect: FAILED/BLOCKED. During: UNCERTAIN (DATA-005) |
| FM-08 | Target not allow-listed | No entry or incomplete entry | That operation | No | No | Yes | No | BLOCKED CRITICAL (ENV-003, ENV-004) |
| FM-09 | Writer executor unavailable | Cannot execute | That operation | No | If it persists | Yes | No | BLOCKED `writer_unavailable`; no fallback identity (FAIL-008) |
| FM-10 | Execution timeout | Executor budget exceeded | That operation | Target only | Yes | Yes | Yes | Rolled back where possible; UNCERTAIN where unknown; no retry (DATA-005, INV-016) |
| FM-11 | Concurrency conflict | Another claim or changed rows | That operation | No | No | Yes | No | Claim refused or `precondition_changed`; FAILED (EXEC-010, DATA-004) |
| FM-12 | Verification failure | Postcondition not met | That operation | Target only | Yes | Yes | Yes | FAILED `verification_failed`; escalated; never SUCCEEDED (LIFE-004, FAIL-007) |
| FM-13 | immudb unavailable | VerbaLedger cannot commit or read | New protected operations | Yes (ledger-degraded) | Yes | Yes, reads report `unavailable` | Yes if an operation was mid-flight | Before the effect: BLOCKED. After the effect: UNCERTAIN (FAIL-003, ASSUR-004) |
| FM-14 | Ledger commit failure | A required entry did not commit | The operation and new ones | Yes | Yes | Yes | Yes after the effect | As above; outbox kept in the OperationsStore |
| FM-15 | Interrupted execution | Process or host stopped mid-operation | That operation | Target only | Yes | Yes | Yes | On restart the attempt has no result: UNCERTAIN; never retried (INV-016) |
| FM-16 | Uncertain execution outcome | Result cannot be established | That operation | Target only | Yes | Yes | Yes | UNCERTAIN; escalation; same-target operations refused until reconciled (FAIL-006) |
| FM-17 | Ledger integrity check fails | Chain or consistency proof fails | New protected operations | Yes | Yes | Reads show the failure | After human resolution | BLOCKED `ledger_verification_failed` (ASSUR-007, INV-019) |
| FM-18 | Governance suspension (TERMINAL entry) | Human or monitor suspends | All protected operations | Yes | Yes | Yes | No | Blocked until a human re-enables (FAIL-002, INV-013) |

## 3. Suspension, degraded mode and recovery

| Mode | Entered when | Effect | Exit |
|---|---|---|---|
| **Governance suspended** | A TERMINAL ledger entry is open, or a local suspension flag is set, or a monitor trips | No protected execution, including approved operations (INV-013) | A human authorises the transition. The re-enablement is recorded (EV-25) and the ledger verifies |
| **Ledger degraded** | A required entry could not be committed, or immudb is unreachable, or integrity failed | No new protected operation. Outbox keeps unrecorded outcomes. Reads report `unavailable` or the failure | The ledger is reachable, verifies (V3), the outbox is drained in order, and a person records `ledger_recovered` (EV-33) |
| **Policy unavailable** | The registry cannot be read or the active set fails validation | No protected execution | The registry is restored and the active set validates. The last good set is **not** used silently (PADM-009) |
| **Target barrier** | An UNCERTAIN operation or an open claim exists for the target | No protected operation on that target | A human reconciles (HUM-006, EV-21) |
| **Writer unavailable** | The WriterExecutor or its identity is not usable | The operation is BLOCKED. No fallback (FAIL-008) | The executor and its identity are restored by a separate approved change |

Suspension is by design a human decision to resume. No timer and no agent ends it.

## 4. What must not be confused

| Looks like | Is not | Because |
|---|---|---|
| A timeout while checking policy | A policy decision | Nothing was decided. The operation is BLOCKED and can be proposed again |
| A missing approval service | A rejection | The request does not exist. It is not rejected |
| A ledger that is slow | A ledger that committed | Only a read-back receipt counts (EXEC-008) |
| A verifier that is unreachable | A verification that passed | The state is UNCERTAIN (`verification_unavailable`) |
| An executor that returned no error | A confirmed effect | Verification is still required (INV-017) |
| A retry that "should be safe" | An allowed retry | UNCERTAIN is never retried (LIFE-005) |

## 5. Operator-visible behaviour (design)

The status shown for an operation is the stored state with its reason code (LIFE-007). For a failure the screen shows the state, the reason code, what is safe to do (propose again, wait, contact an administrator) and, for UNCERTAIN, that a person must reconcile before anything else touches the target. No message states success unless the state is SUCCEEDED.

## 6. Tests required (Proposed)

| Test | Proves |
|---|---|
| FS-01 | For each row FM-01 to FM-18 a fake that produces the failure results in the stated state and no effect where the failure is before the effect |
| FS-02 | Failing each governance dependency in turn never executes (INV-014) |
| FS-03 | After a simulated crash between intent and result the operation is UNCERTAIN and no retry occurs (INV-016) |
| FS-04 | Same-target operations are refused while UNCERTAIN exists (FAIL-006) |
| FS-05 | Ledger-degraded mode blocks new protected operations and still serves reads |
| FS-06 | An outage never consumes an approval or creates an approval or authorisation record |
| FS-07 | The writer never connects with another identity when its own is unavailable |
