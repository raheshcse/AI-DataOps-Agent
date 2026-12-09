# Milestones 7.4 to 7.7 — Completion report

**Date:** 2026-12-07 · **Status:** Implemented and tested with test doubles. Real execution, real verification and
immudb remain **Blocked** on owner and infrastructure approvals (section 7). Architecture:
[GOVERNED-LIFECYCLE-ARCHITECTURE.md](GOVERNED-LIFECYCLE-ARCHITECTURE.md).

## 1. What was implemented

### 7.4 Governance Gateway
* **Contract.** `ProposedAction` (closed; any trusted field is refused, not stripped) and `GatewayDecision` (outcome,
  every reason code, the computed facts).
* **Catalogue.** `apply_database_update`, a separate catalogue (`app/operations/catalogue.py`):
  * a typed, keyed, single-table update with mandatory expected-before values;
  * no floats, no SQL text, at most 10 fields, uniform key types.
  * The recovery catalogue is unchanged.
* **Environment registry.**
  * Code-defined environments plus `WRITE_TARGET_ALLOWLIST`, which is empty by default (D12).
  * Production and unknown targets are recognised; protected databases are refused (simulator, Ecommerce, system databases).
  * A malformed allow-list fails closed.
* **Risk classifier v2.** Rules R2U1, R2C1 to R2C5, R2H1 and R2M1, exactly the Phase 5 matrix rows M-06 to M-11. LOW is
  never produced for an update.
* **Policy set PSET-000001.**
  * Code-defined (OD-02), with the D21 limits plus the OD-03 defaults.
  * Versioned and digested.
  * Deterministic: deny overrides, and every reason is reported.
  * Automatic authorisation of LOW is off.
* **Compiled VSL gates.** `GovernedActionService.evaluate` evaluates the same compiled gates without running anything and
  records each gate decision.
* **Approval integration.**
  * Digest-v2 requests for database updates; `recovery_admin` only (D17).
  * The binding must match the typed parameters.
  * v1 requests and the policy principal refuse updates.
  * Separation of duties is unchanged.
* **Operation record.** One record per proposal. A duplicate open proposal returns the existing record unchanged.

### 7.5 Governed execution
* **`GovernedExecutionService.run`.**
  * **G6:** the approval is checked.
  * **G7:** full revalidation at the time of use: ledger health, policy set, risk class, target, target barrier, writer
    and verifier readiness.
  * **Gates:** the same VSL gates, now with the approval.
  * **G8 to G12:** claim, intent committed and read back, `consume_v2` against the operation rebuilt from current state,
    the sealed single-use grant, delivery, result capture, verification and final state.
* **Grant.**
  * HMAC over every field with a key distinct from the approval key.
  * Bound to the plan digest, with a 60-second lifetime.
  * Atomic single redemption; one grant per operation. Triggers forbid changes and deletes.
* **Write adapter contract.** It verifies the seal, plan digest and live target, redeems the grant, and applies the plan
  in one transaction with the expected-before predicate and a row-count check.
* **Time budget.** The D21 30-second budget is enforced by the Gateway.
* **No retries.** Execution is never retried.
* **Production adapters.**
  * `DisabledWriteAdapter` is never ready: it reports every missing prerequisite, including `real_writer_not_implemented`.
  * `dq_reader`, `dataops_app` and administrator identities are reported as forbidden.
  * Nothing is spent before it refuses.
* **Worker pass.** `run_approved` drives approved operations, also available as the CLI `python -m app.gateway.cli run-approved`.

### 7.6 Independent verification
* **Interface and service.**
  * A verifier protocol with readiness, probe and check; the verifier's identity must differ from the writer's.
  * Bounded read-only retries (3). An unavailable verifier is never a pass.
* **What is checked.** The verifier checks every key's existence and uniqueness, each permitted field, and a digest of
  every other column against its own before-probe.
* **Outcomes.** Outcome table SC-1 to SC-8 is implemented in `settle`. An executor's success claim never makes success.
* **Production verifier.** `UnavailableVerifier` is never ready (F4).

### 7.7 VerbaLedger
* **Port.** `LedgerPort` and `RecorderLedgerPort` over the existing hash-chained recorder:
  * closed event codes, required identifiers, code-only values;
  * a verified write (read-back by event id), chain verification and health.
* **Commit points.**
  * Pre-effect events are written to the ledger first.
  * Post-effect events go through a transactional outbox: in the same SQLite transaction as the state change, drained in
    order, with duplicate-safe delivery and attempt counting.
  * SUCCEEDED requires EV-18 and EV-19 to be committed first.
* **Ledger-degraded mode.**
  * Persisted, and survives restarts.
  * Blocks new authorisations and claims.
  * Ends only by a `governance_authority` CLI act, after verification and a full drain (EV-33).
* **Evidence retrieval.** `GET /operations/{id}/evidence` returns the correlated trail with an honest audit status:
  complete, incomplete_pending_outbox, unverifiable or no_evidence.
* **Status.** `GET /ledger/governance-status` reports mode, chain, outbox and readiness.
* **immudb.** Unchanged: it is used only if `LEDGER_BACKEND=immudb` is already configured. Nothing enables it.

## 2. Files

**New (application):**
* `app/gateway/` with `__init__`, `contracts`, `environments`, `risk`, `policy_set`, `gateway`, `execution`, `verification`,
  `ledger_service`, `real`, `doubles`, `wiring` and `cli`
* `app/governance/ledger_port.py`
* `app/persistence/governance_store.py`
* `app/operations/catalogue.py`
* `app/api/v1/routes/gateway.py`

**Modified (application):**

| File | Change |
|---|---|
| `app/recovery/approvals.py` | Separate-catalogue lookup; v2 database updates; v1 and policy refusals; binding-parameter match |
| `app/recovery/auth.py` | `recovery:approve:apply_database_update` for `recovery_admin` only (D17) |
| `app/governance/workflow.py` | `GateEvaluation` and `evaluate`; the graph is untouched |
| `app/persistence/database.py` | Migration 5 |
| `app/persistence/operations.py` | Closed detail columns, transactional outbox in `transition`, `annotate` |
| `app/services/container.py` | Builds the Gateway with production adapters |
| `app/api/v1/app.py` | Router registration |
| `app/api/v1/permissions.py` | `operation:propose` defined, held by no role |
| `app/api/v1/idempotency.py` | Async variant |

**Tests:**
* **New:** `tests/gateway_support.py`, `test_p7_4_gateway.py` (63), `test_p7_5_governed_execution.py` (32),
  `test_p7_6_independent_verification.py` (20), `test_p7_7_verbaledger.py` (23), `test_p7_e2e_governed_lifecycle.py` (27).
* **Modified, with reasons:**
  * `test_governance_acceptance.py`: T-18 pins `POST /operations` and inventories the whole assembled API. This is the
    owner-accepted CI version plus the new route.
  * `test_p7_digest_v2.py`: the 7.1 "database_update not available yet" placeholder is superseded as planned. The same
    case is still refused, as `kind_action_mismatch`.
  * `test_p7_migration3_protective_triggers.py`: the exact check is now scoped to migration 3's three tables, because
    migration 5 adds its own, tested separately.

**Brought over from the publishing branch** (byte-identical to the owner-accepted CI fix, so this copy is green):
* `tests/data/sim_mcp_catalogue.json`
* `tests/data/README.md`
* `scripts/reconstruct_sim_mcp_catalogue.py`
* the docstring of `tests/test_simulation_catalogue_intact.py`

## 3. Test results (Linux, environments built exactly as CI builds them)

| Run | Python 3.10.20 | Python 3.12.3 |
|---|---|---|
| Baseline before this work (working copy unchanged, snapshot test excluded) | — | 2,567 passed, 53 skipped |
| Full suite after | **2,734 passed, 53 skipped, 0 failed** | **2,734 passed, 53 skipped, 0 failed** |
| VSL conformance | — | CONFORMANT |

* **Skips:** 44 are SQL Server integration tests and 1 is the real OpenAI call (approval required). The other 8 are
  Git-dependent checks that skip only because this copy is not a Git repository.
* **Warning:** a FastAPI telemetry deprecation notice (third party).
* **Lint:** pyflakes is clean on all new code.
* **Not run here:** Windows.

## 4. Defects found and fixed during the work

1. **Production heuristic matched a substring.** `"prod" in id` treated `sim-nonprod` as production. Production is now
   matched by whole name token only.
2. **False "succeeded" from a concurrent trigger.** A concurrent second trigger of the same operation reported
   "succeeded" by echoing the operation's state. It now reports `refused` (operation_state_changed or already_claimed).
3. **Target barrier checked too late.** The barrier was enforced only after the approval was consumed. It is now also
   checked in G7, before anything is spent.
4. **Errors during the time-of-use checks propagated.** An unexpected error now becomes a refusal with no state change.
5. **Reserved event field.** EV-05 used the reserved field name `outcome`; it is now `policy_outcome`.
6. **Overreaching design choices, reversed.** I had at first exposed an HTTP execution trigger and granted
   `operation:propose` to `operator`. Both would have invented owner decisions (Phase 6, OD6-03 and OD6-04), so both were
   reversed (see A4 and A5 in the architecture document).

## 5. Security and failure scenarios verified

* **Fail-closed matrix:** all of it (architecture document §4).
* **Bypass attempts covered:**
  * trusted fields in proposals, through the API too;
  * an agent, policy or service principal proposing; the requester or instructing person approving; `recovery_approver`
    approving an update;
  * v1 or policy authorisation of an update;
  * tampering with stored parameters or the stored approval;
  * a grant sealed with another key; grant re-redemption or a second grant;
  * the runner reached without gate authorisation; an execution service wired to another runner;
  * an injected error at each Gateway stage;
  * outbox and grant mutation or deletion at the database level;
  * a tampered ledger chain; a silently dropped ledger write.
* **Static guarantees:**
  * Test doubles are never imported by application code.
  * Only the wiring module chooses the production adapters.
  * Only the governed path calls a write adapter, and only inside delivery.
  * No Gateway exception handler can swallow a VSL denial.
  * No dynamic execution, shell or SQL text in `app/gateway`.
  * Agent, MCP and diagnostics code cannot reach the Gateway; the Gateway never imports the gate internals.

## 6. Built with test doubles, not real services

* simulated target table, writer and read-only verifier (`app/gateway/doubles.py`);
* a temporary JSONL ledger in tests.

The end-to-end lifecycle test runs through the real API, the real approval service, the real ledger and the real
operations database, with only these doubles behind the write and verify interfaces.

## 7. Outstanding dependencies (owner or infrastructure)

| Dependency | Blocks | What is ready |
|---|---|---|
| Writer identity and exact SQL grants (F1, F2), infrastructure approval (F3) | Real execution | Adapter contract, prerequisite check, fail-closed adapter |
| An approved non-production write target (D12) | Any real update | `WRITE_TARGET_ALLOWLIST` parser and registry |
| Read-only verifier identity (F4) | Real verification | Verifier contract and service |
| immudb (F9 to F16) | Authoritative ledger | Ledger port; existing `LEDGER_BACKEND=immudb` replica path unchanged |
| OD6-03 / OD6-04: who may hold `operation:propose` | Proposals over HTTP (403 for everyone today) | Route, permission, tests that simulate the grant |
| `dataops-writer` MCP server (D10) | Agent-initiated proposals | Gateway service API it would call |
| A scheduler for the Gateway worker | Automatic execution after approval | `run_approved` and the CLI |
| **Migration 5 acknowledgement** | Starting the app against the real `data/` | Additive (3 tables, triggers). Back up `data/` first |

## 8. Remaining risks and technical debt

* **Single process.** The Gateway is single-process: a threading lock and an asyncio lock serialise execution. Multi-replica deployment would need the database-level claim alone, which exists, plus a review.
* **Timeout cannot cancel.** A write that exceeds its budget is reported UNCERTAIN, but the in-process thread cannot be
  cancelled; a real writer would need server-side statement timeouts (F8).
* **Ephemeral grant key.** Without `EXECUTION_GRANT_KEY` the key is per-process; that is acceptable only while the writer
  is in-process.
* **Reconciliation.** There is no human reconciliation route for UNCERTAIN yet (OD6-10); the service method exists for
  recovery approvals only.
* **Before-image scope.** The probe covers the non-permitted columns of the keyed rows only. That no other row changed is
  guarded by the statement predicate and row count (stated, not verified: PC-12).
