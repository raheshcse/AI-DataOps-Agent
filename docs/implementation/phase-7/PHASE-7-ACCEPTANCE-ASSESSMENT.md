# Phase 7 — Final acceptance assessment (offline reference implementation)

**Date:** 2026-12-10 · **Baseline:** branch `phase-7-implementation-sync` at `805c521`, content-identical to `origin/main` (merge `1658c3d`, PR #3).
**Scope of this document:** what the repository demonstrably does, what the tests prove, and what remains blocked. It separates
**offline reference-implementation acceptance** (test doubles, no database writes) from **production readiness** (not claimed).

Result labels: **PASS** (verified by implementation and executed evidence) · **PARTIAL** · **BLOCKED** (external dependency, owner decision or
infrastructure approval) · **NOT RUN**.

## 1. Executed evidence

Linux, Python 3.10 and 3.12, VSL Core `super-semantics-vsl==0.4.0`, `vsl-langgraph==0.2.0`, `langgraph==1.2.16`
(`python -m pytest -q -p no:cacheprovider tests -rs`):

| Run | Result |
|---|---|
| Full offline regression, Python 3.12 | 2,952 passed, 53 skipped, 1 warning |
| Full offline regression, Python 3.10 | 2,952 passed, 53 skipped, 1 warning |
| VSL conformance (`run_conformance_suite(LangGraphAdapter())`), 3.10 and 3.12 | CONFORMANT |
| Staged groups (3.10 and 3.12 identical) | VSL contract + adapter fail-closed 12 · gate ordering/workflow/static/acceptance 103 (1 skipped: live OpenAI) · 7.5 execution + timeout 37 · 7.6 verification 22 · 7.7 ledger 112 · 7.8 platform and investigation token 187 · end-to-end 27 |

The 53 skips: 44 SQL Server integration tests (`RUN_SQLSERVER_TESTS` not set; no disposable database authorised), 8 checks that need a Git work
tree (the archive used for this run is not one), and 1 live OpenAI request that needs explicit approval. **None was run, and none is counted as passed.**
Windows results are user-reported and were not reproduced here: full regression `2935 passed, 46 skipped` (44 SQL Server, 1 symlink, 1 OpenAI);
the ledger concurrency tests on Windows Python 3.10.11 (3 passed; 26 with `test_p7_7_verbaledger.py`).

## 2. Acceptance matrix

| Acceptance area | Evidence | Result | Remaining limitation |
|---|---|---|---|
| VSL Core integration | `vsl_compat` pins and feature check; `test_governance_vsl_contract.py` (frozen hash vector, historical ledger, tamper detection); conformance CONFORMANT | PASS (offline) | Private `vsl_core.ledger._compute_entry_hash` import is isolated to one module and pinned by test; an upgrade must re-run the contract tests |
| VSL-LangGraph integration | `gated_node` / `route_on_denial` graph in `workflow.py`; `test_governance_static.py` asserts `execute_action` has one incoming conditional edge from the PreNode gate; `test_p7_9_adapter_fail_closed.py` | PASS (offline) | Only the pinned adapter 0.2.0 is covered |
| Governance gate ordering | `test_governance_gate_ordering.py`, `test_governance_workflow.py` (ledger inspected from inside the side effect) | PASS | — |
| Denial and fail-closed behaviour | Denial never runs the effect and repeating it never approves; a compiled gate that errors, an unreadable or tampered ledger and a failed pre-effect record end as `governance_error` (or block everything) with nothing executed, and an unavailable or broken adapter yields no governed service at all | PASS | — |
| Gateway lifecycle | `test_p7_4_gateway.py`, `test_p7_3_operation_lifecycle.py` | PASS (offline) | Worker deployment and scheduling are not configured (blocker) |
| Governed execution | `test_p7_5_governed_execution.py` (approval, expiry, tamper, policy change, grant single-use, no retry, concurrent triggers) | PASS (test doubles) | No real writer exists (blocked) |
| Writer timeout and reconciliation | Implementation read; `test_p7_9_writer_timeout_reconciliation.py` | PARTIAL | A timed-out writer thread is **not cancelled** and can commit after the operation is UNCERTAIN; the late commit is **not recorded**; see section 3 |
| Independent verification | `test_p7_6_independent_verification.py`, `test_p7_9_verification_acceptance.py` | PASS (test doubles) | No wall-clock limit on `verifier.check`; real verifier unavailable (blocked) |
| VerbaLedger integrity | `test_p7_7_verbaledger.py`, `test_ledger_concurrent_access.py` (serialised reads and appends), Explorer tests (GET-only, no write route) | PASS (local hash chain) | Local hash-chain integrity only. This is not independent external immutability; immudb is not integrated |
| Outbox and recovery | `test_p7_7_verbaledger.py` (ordered, duplicate-safe drain; degraded mode survives restart; only the governance authority ends it) | PASS (offline) | Migration 5 not applied to real data |
| Platform permissions | `investigation_runner` holds exactly `investigation:run`; `test_p7_8_investigation_token.py` | PASS | — |
| Assistant security boundaries | `test_p7_8_chat.py`, `test_p7_9_ui_boundaries.py` (no POST for approve/execute/SQL/shell; no internal VSL vocabulary on normal pages) | PASS | Intent routing is deterministic; no LLM is used |
| End-to-end lifecycle | `test_p7_e2e_governed_lifecycle.py` through the API with test doubles, plus negative scenarios | PASS (test doubles) | **Not** evidence of a real database write |
| Production infrastructure readiness | Configuration and owner evidence | BLOCKED | See section 5 |

**Offline reference-implementation acceptance: achieved** for everything marked PASS, with the PARTIAL item above documented rather than hidden.
**Production readiness: not achieved and not claimed.**

## 3. Writer timeout and late completion (finding)

`GovernedExecutionService._deliver` runs the writer on a one-thread `ThreadPoolExecutor` and waits `execution_budget_seconds` on its future.
A future timeout does **not** cancel the running thread, and `pool.shutdown(wait=False)` abandons it. Demonstrated with a deterministic gated writer
(`test_p7_9_writer_timeout_reconciliation.py`):

* After the timeout the operation is `UNCERTAIN` (`execution_budget_exceeded`), the claim is `uncertain`, and success is never reported.
* The writer thread is still alive and later **commits**; the target changes after the operation was declared UNCERTAIN.
* The read-only probe attached at timeout said `absent`; the row changed afterwards. The probe is evidence only and can be stale.
* The target barrier (INV-016) holds **during and after** the late commit: a second operation on the same target is blocked `target_busy`, because
  `_target_busy` treats UNCERTAIN as open and the reconciler never resolves UNCERTAIN (only a person may, HUM-006). Nothing retries the execution.
* The late commit is **not written to the ledger or to the operation record**. The state stays `UNCERTAIN` for a person to resolve.
* There is no HTTP route or UI for a person to resolve an UNCERTAIN operation; `ApprovalService.reconcile_uncertain` only releases the idempotency
  claim and has no route (service access only). An UNCERTAIN operation therefore holds its target until a person acts outside the application.

**Why this is safe today:** the real writer is disabled (`DisabledWriteAdapter`), and the in-memory double cannot corrupt anything. **Mandatory
before any real writer is enabled:** (1) server-side cancellation or fencing of the in-flight statement (statement and lock timeouts, session kill on
timeout) so the application can establish the writer has stopped; (2) recording late completion and reconciling the true outcome against the target
before the barrier is released; (3) an auditable, authorised human workflow to resolve UNCERTAIN operations; (4) a wall-clock limit on the verifier.

## 4. Other limitations preserved honestly

* `LEDGER_BACKEND=immudb` returns the library's `ImmuDBLedgerStore` directly: it is not covered by the serialised-store fix or by any test here.
* The application imposes no wall-clock timeout on a verifier call; retries are counted, not timed.
* Pre-existing static findings unrelated to Phase 7 (unused imports and one placeholder-less f-string in `app/`) were left unchanged.
* `pip check` could not be run (the verification environments have no pip).

## 5. Production-readiness blockers (not completed; no approval is invented)

F1–F3 production writer identity, exact SQL grants and infrastructure approval · F4 independent verifier identity · D12 approved non-production
target and `WRITE_TARGET_ALLOWLIST` (empty by design) · F9–F16 / D24 immudb integration and external ledger assurance · OD6-03 / OD6-04 owner decisions on
proposal authority (`operation:propose` is held by no role) · Migration 5 owner acknowledgement and backup · Gateway worker deployment and scheduling ·
authentication and deployment security (the development token mode is development-only) · server-side cancellation and reconciliation for real
writer operations (section 3).
