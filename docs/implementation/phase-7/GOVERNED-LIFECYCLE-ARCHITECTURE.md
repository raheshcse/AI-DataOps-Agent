# Phase 7 — The governed lifecycle as implemented (milestones 7.4 to 7.7)

**Date:** 2026-12-07 · Describes the code in the repository, not the design. Where the design (Phase 6) and the code
differ, this document says so.

## 1. One lifecycle

```
Proposed action (closed contract)                                   app/gateway/contracts.py
  -> G1 validation against the database-update catalogue           app/operations/catalogue.py
  -> G3 environment resolution (registry + WRITE_TARGET_ALLOWLIST)  app/gateway/environments.py
  -> G2 risk classification (risk-policy-v2)                        app/gateway/risk.py
  -> G4 compiled VSL gates, evaluated without running anything      GovernedActionService.evaluate (app/governance/workflow.py)
  -> policy decision (PSET-000001, deny overrides)                  app/gateway/policy_set.py
  -> BLOCK, or G5 REQUIRE_APPROVAL: a digest-v2 approval request    ApprovalService.create_request_v2
  -> human approval by recovery_admin (existing v2 decision route)  POST /approvals/{id}/decision (milestone 7.2)
  -> Gateway worker: G6 approval check, G7 revalidation at use      GovernedExecutionService.run / run_approved
  -> the SAME compiled VSL gates, now with the approval             GovernedActionService.govern
  -> G8 claim -> G9 intent committed and read back -> consume_v2 -> sealed single-use grant
  -> G10 write adapter redeems the grant, applies the plan          WriteAdapter.apply (doubles only; real writer disabled)
  -> G11 independent read-only verification                         app/gateway/verification.py
  -> G12 final state; evidence committed before SUCCEEDED           app/gateway/execution.py, ledger_service.py
  -> VerbaLedger evidence, correlated by operation and decision id  GET /operations/{id}/evidence
```

Every stage receives its inputs from the stage before, never from the proposer: the risk class, environment class, policy
set, requester, expiry, idempotency key and operation id are computed by the Gateway; the approval id and grant come from
their services; the verifier receives the EXPECTED state from the approved plan, not the writer's result.

## 2. Components and boundaries

| Component | Module | Decides | Holds | Cannot |
|---|---|---|---|---|
| Governance Gateway | `app/gateway/gateway.py` | Outcome of a proposal (ALLOW_AUTONOMOUS, REQUIRE_APPROVAL, BLOCK) | Nothing secret | Execute anything |
| Compiled VSL gates | `app/governance/workflow.py` (`evaluate`, `govern`) | Suspension, allow-list, evidence + approval PreNode | — | Be bypassed: the write path is reachable only from the gated node |
| Policy set PSET-000001 | `app/gateway/policy_set.py` | Limits (D21), which classes need approval | Its digest | Relax an invariant |
| Environment registry | `app/gateway/environments.py` | Environment class, approved target | The allow-list (empty, D12) | Approve a protected database or production |
| Approval service | `app/recovery/approvals.py` | Whether a person approved exactly this binding | Approval signing key | Accept a database update through v1 or policy authorisation |
| Governed execution | `app/gateway/execution.py` | Whether the approved operation may run NOW | Grant key (separate from the approval key) | Retry an execution |
| Write adapter | `app/gateway/real.py` (production), `doubles.py` (tests) | Nothing | (Real: the writer identity, not yet approved) | Run without a sealed, unexpired, unredeemed grant |
| Verifier | `app/gateway/real.py` (production), `doubles.py` (tests) | Whether the effect is exactly the approved one | (Real: a read-only identity, not yet approved) | Write; pass when it cannot read |
| Ledger service | `app/gateway/ledger_service.py`, `app/governance/ledger_port.py` | Ledger mode | Nothing secret | Report evidence as complete when it is pending or unverifiable |

## 3. Decisions taken in this milestone

| # | Decision | Why |
|---|---|---|
| A1 | One governance system: the Gateway evaluates the existing compiled gates through a new side-effect-free `GovernedActionService.evaluate`, and execution runs through `GovernedActionService.govern` with the governed executor as its runner | The brief forbids a competing system; the static rule that only `workflow.py` imports the gates still holds |
| A2 | `apply_database_update` lives in its own catalogue (`app/operations/catalogue.py`); the recovery catalogue is unchanged | Do not broaden the recovery operation catalogue (D14) |
| A3 | Database updates are approvable only through digest v2, only by `recovery_admin` (D17); v1 requests and the policy principal refuse them | No autonomous rule exists (D15); LOW never occurs for an update |
| A4 | No HTTP route starts execution. Approved operations are driven by the Gateway worker (`run_approved`, CLI `python -m app.gateway.cli run-approved`) | Phase 6 document 5 §6 X1; inventing a trigger permission would be an owner decision |
| A5 | `operation:propose` is defined but held by no role | Phase 6 assigns it to the `agent:dataops` service principal and to humans only under OD6-04; OD6-03/OD6-04 are open |
| A6 | Pre-effect evidence (CP-1 to CP-3) is committed to the ledger first; post-effect evidence (CP-4) uses a transactional outbox written in the same SQLite transaction as the state change; SUCCEEDED needs EV-18 and EV-19 committed and read back first | Phase 6 document 7 §4; "never SUCCEEDED if the result is unrecorded" |
| A7 | The operation moves to EXECUTING when the grant is issued, just before delivery (the design says after redemption) | A crash after redemption then leaves EXECUTING, which the 7.3 reconciler turns into UNCERTAIN, never into a silent APPROVED |
| A8 | Target barrier checked in G7, before anything is spent, as well as by the unique index | An approval should not be consumed only to find the target busy |
| A9 | The verifier takes its own before-image of the non-permitted columns (probe) after the claim and before the intent | SC-4 needs a before-image from the verifier's own path |
| A10 | Ending ledger-degraded mode is a CLI act for `governance_authority`, not an HTTP route | Same boundary as re-enablement (governance_authority has no API permission) |
| A11 | Migration 5 adds `execution_grants`, `ledger_outbox`, `ledger_mode` with protective triggers (grant single use, immutable events, no deletes) | Persistence for 7.5 and 7.7. **Applies to `data/operations.sqlite3` on the next application start: owner acknowledgement needed** |

## 4. Fail-closed matrix (verified by tests)

| Condition | Result | Spent? |
|---|---|---|
| Unknown action, extra or trusted field, invalid parameters | 422 `invalid_proposal`, no operation, EV-02 recorded | Nothing |
| CRITICAL / UNKNOWN, production, protected database, not allow-listed | BLOCKED, no approval request | Nothing |
| Ledger cannot record at CP-1 | BLOCKED `ledger_commit_failed`, ledger degraded | Nothing |
| Any error during evaluation | BLOCKED `governance_error` | Nothing |
| Not APPROVED, expired, rejected, cancelled, tampered approval | Refused, EXPIRED or BLOCKED | Nothing |
| Parameters, policy set, risk class or target changed after approval | BLOCKED | Approval unspent |
| Suspension or stale evidence at use | BLOCKED by the VSL gates | Approval unspent |
| Writer or verifier not ready (production today) | BLOCKED `writer_unavailable` / `verifier_unavailable` | Approval unspent |
| Ledger degraded at use | Refused, no state change | Approval unspent |
| Intent cannot be recorded (CP-3) | BLOCKED, claim released | Approval unspent |
| Grant refused before redemption | FAILED, no effect | Approval consumed |
| Writer rolled back | FAILED (definite) | Approval consumed |
| Result lost, crash after redemption, budget exceeded | UNCERTAIN `interrupted`; probe attached as evidence only; target barrier | Approval consumed |
| Verifier failed, partial, unexpected change, writer claims success with no effect | UNCERTAIN `verification_mismatch` | Approval consumed |
| Verifier unavailable after the write (after 3 read-only attempts), or not independent | UNCERTAIN `verification_unavailable` | Approval consumed |
| Result evidence cannot be committed (CP-4) | UNCERTAIN `unrecorded_success`; outbox; degraded | Approval consumed |

UNCERTAIN is left only by a person (HUM-006); there is no automatic retry anywhere (INV-016).

## 5. Test doubles and what they stand for

| Double | Stands for | Blocked real dependency |
|---|---|---|
| `SimulatedTargetDatabase` | An approved non-production table | D12 write target (allow-list empty) |
| `SimulatedWriteAdapter` | The WriterExecutor service | F1 writer identity, F2 exact grants, F3 infrastructure |
| `SimulatedReadOnlyVerifier` | The independent read-only verifier | F4 verifier identity |
| Temporary JSONL ledger | The VerbaLedger | immudb (F9 to F16) not authorised; JSONL is the configured backend |

The application never imports `app.gateway.doubles` (static test). Tests that use doubles say so in their module docstring.

## 6. Configuration (read-only, nothing to set today)

| Variable | Default | Effect |
|---|---|---|
| `WRITE_TARGET_ALLOWLIST` | empty | Approved write targets. Empty: every update is BLOCKED. Malformed or naming a protected database: registry invalid, everything BLOCKED |
| `WRITER_IDENTITY`, `WRITER_SQL_GRANTS_APPROVAL`, `WRITE_INFRASTRUCTURE_APPROVAL` | empty | Reported as missing prerequisites. Even when all are set, the real writer is not implemented and stays disabled |
| `EXECUTION_GRANT_KEY` | random per process | Grant sealing key; must differ from `APPROVAL_SIGNING_KEY` |
| `LEDGER_BACKEND` | `jsonl` | Unchanged; `immudb` only if already configured |
