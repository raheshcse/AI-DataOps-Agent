# Phase 6 — Decision register

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 11 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · **11. Decision register** · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** The register of decisions, conflicts, open decisions, technical dependencies and residual risks for Phase 6. It keeps what is approved, what Phase 6 proposes and what is unresolved apart. **No approved decision (D1 to D26) is changed by Phase 6.**

---

## 1. Approved decisions preserved

D1 to D9 (Phases 3 and 4) are preserved and unchanged. D10 to D26 are applied as follows.

| ID | Decision | Where Phase 6 applies it |
|---|---|---|
| D10 | Dedicated writer MCP server plus a separate privileged WriterExecutor | Document 5 §2, §8, §9. The writer MCP server proposes only. The executor never decides |
| D11 | Dedicated Windows service identity for the writer, subject to feasibility | Document 5 §8, document 2 ID-14. Feasibility F6-02 |
| D12 | `WRITE_TARGET_ALLOWLIST` empty initially | Documents 5 and 6 (PC-06). No value is set or proposed |
| D13 | Dedicated read-only verifier | Document 6 §5 |
| D14 | Existing recovery execution unchanged temporarily | Document 5 §9. Not wrapped, moved or expanded. Documents 3 and 4 add only additive, opt-in changes |
| D15 | LOW-risk autonomy only in non-production after tests and a separate enablement | TE-01. Enablement is a separate decision |
| D16 | Four risk classes. Digest bound to class and policy version | Document 3. Applies to new operation kinds immediately and to recovery only at Stage 3 (CF6-03) |
| D17 | `recovery:approve:apply_database_update` held by `recovery_admin` only | Document 2 §3 |
| D18 | Secrets server-side, never exposed to model, arguments or logs | Documents 3, 5, TS-13 |
| D19 | Production enablement waits for proper authentication | Document 2 §6. No production path exists in this design |
| D20 | MODERATE needs a human by default | TE-02 |
| D21 | Limits: 1 to 5 keys MODERATE, 25-key cap, 30 s budget, 5 s lock timeout | Document 6 §3 |
| D22 | Approver must not approve their own request | Document 2 §5 (server-side). CF6-01 |
| D23 | Insert, delete and batch deferred | The catalogue holds single-table typed updates only |
| D24 | immudb authoritative for VerbaLedger. JSONL an export format | Document 7. Ledger port. immudb is not assumed to exist |
| D25 | Two-layer governance: invariants and configurable policies | The Gateway evaluates invariants first, then policy. A policy cannot override an invariant (INV-011) |
| D26 | Initial scope: approved non-production only. Production writes prohibited. SQL permission independent. Separate writer. No Ecommerce write | PC-06, PC-13, TE-06, TE-07, INV-004, INV-022, INV-026 |

## 2. Phase 5 proposals carried forward

Phase 5 proposals P5-01 to P5-12 and its open decisions OD-01 to OD-10 are consumed, not re-decided. They stay *Proposed* until the owner approves them. Phase 6 refines them as follows: P5-04 (operation record) and OD-08 (operation id representation) become document 4. P5-05 (14 states) is preserved verbatim. P5-06 (commit before execute, ledger-degraded) becomes document 7. P5-11 (human reconciliation) becomes documents 6 and 8. OD-02 (permission roles) is extended by OD6-03. OD-03 (values) is extended by OD6-11. OD-09 (re-approval fast path) and OD-10 (second approver for HIGH) remain open and are not decided here.

## 3. Phase 6 design proposals (Proposed)

These are design choices inside the approved decisions. They become binding only when the owner approves them.

| ID | Proposal | Where |
|---|---|---|
| P6-01 | Only the Gateway creates approval requests. No HTTP route, tool or agent can | Documents 1, 8 |
| P6-02 | A central operation record with supporting tables, server-generated `op-` ids, in `OperationsStore` | Document 4 |
| P6-03 | Approval store stays a separate file in the first stage. A write-order protocol and a reconciler provide consistency | Document 4 §8, OD6-01 |
| P6-04 | Digest v2 field set, domain-separated hash and seal v2 with a key id | Document 3 |
| P6-05 | Four-stage migration. The existing recovery path stays on v1 until the owner approves Stage 3 | Document 3 §9, OD6-07 |
| P6-06 | Requester-is-not-approver enforced in `ApprovalService` at decision, claim and consume, including `on_behalf_of` | Document 2 §5, OD6-02 |
| P6-07 | Reserved principal prefixes `agent:`, `policy:`, `service:` | Document 2 ID-02 |
| P6-08 | An approval decision for a new operation never executes inline | Document 1 AP-R05, CF6-02 |
| P6-09 | Protected path order: reserve claim, commit intent, consume, issue grant | Document 5 §6 |
| P6-10 | Sealed single-use execution grant, short lived, separate key | Document 5 §7, OD6-09 |
| P6-11 | Executor runs fixed statement templates from a typed plan. No SQL from the model | Document 5 §8 |
| P6-12 | Eight success conditions and verifier independence. Expected values come from the Gateway | Document 6 §5, §6 |
| P6-13 | Provable-effect rule: before the grant is redeemed the outcome is `BLOCKED` or `FAILED`. After it, ambiguity is `UNCERTAIN` | Document 5 §6, document 6 §8 |
| P6-14 | A ledger port, an adapter over the existing recorder, an outbox and ledger-degraded mode | Document 7 |
| P6-15 | State transitions enforced by one function, a transition table, a trigger and a test | Document 4 §7 |
| P6-16 | Thirteen API routes. Approve and reject stay one route | Document 8 |
| P6-17 | Expiry, stuck-claim and stale-grant sweepers apply only provable transitions | Document 5 §6, document 1 AP-08 |
| P6-18 | `Idempotency-Key` for mutating routes | Document 8 §1 |

## 4. Conflicts between existing behaviour and the target

Nothing was silently changed. Each conflict is documented with its resolution or the decision needed.

| ID | Finding | Existing (evidence) | Target | Resolution |
|---|---|---|---|---|
| CF6-01 | Requester-is-not-approver is not enforced (extends CF-10) | `_decide` never compares requester and approver (V-06). `requested_by` is a free string (V-07) | D22: an approver must not approve their own request | Add the check in `ApprovalService` at three points (document 2 §5). New tests only. Until built, approvals lack this control |
| CF6-02 | Decision and execution happen in one HTTP call (extends CF-04) | `POST .../decision` resumes the recovery inline (V-16) | Approval does not execute inside the decision for new operations | New operations return after storing the decision. The recovery path keeps its behaviour under D14 |
| CF6-03 | Recovery approvals are not bound to a policy set version or risk-policy class | Digest v1 (V-03) | D16: bind class and policy version | Stage 3 of the migration, needs OD6-07. Until then the D14 exception applies to approval format as well as execution |
| CF6-04 | Stored approval `risk` is the action label, not the `risk-policy-v1` class | `medium` for `rerun_pipeline` while the policy says LOW or HIGH by pipeline (V-07, V-23) | Risk class is one authoritative value | The v2 binding stores only the trusted classifier's class. The v1 label is displayed with its source |
| CF6-05 | Approval and operation state live in different SQLite files | Approvals in their own file (V-01). Operations store separate (V-19) | A transition and an approval consumption cannot be one transaction | Write-order protocol and reconciler (document 4 §8). Alternative: unify (OD6-01) |
| CF6-06 | No conversation, turn or operation tables | V-19 | Operation record correlates conversation and turn | Nullable ids now, foreign keys later (F6-07) |
| CF6-07 | No routes for approvals list, cancel or reconcile | V-15 | Approval queue, cancellation and reconciliation | New routes E05, E08, E13. Reconcile needs an explicit owner decision to expose (OD6-10, V-11) |
| CF6-08 | Expiry is applied lazily | V-28 | Expired approvals should be visible and final | Sweeper for visibility. Time-of-use check stays authoritative |
| CF6-09 | The existing runner claims then consumes with no ledger intent between | V-13 | INV-015 and EXEC-008: intent before the effect | Existing path writes a `recovery_attempt` entry first and reads it back, which already gives evidence before the effect. The new path adds an explicit `execution_intent` between claim and consume. Both documented |
| CF6-10 | Recovery verification runs on the same object and connection as execution | V-14 | D13: independent verifier | Accepted under D14. New path uses a separate identity and path |
| CF6-11 | Existing recovery executes in the backend on `dataops_app` | V-14 | D11: dedicated writer identity | D14 exception (CF-11). Not changed |
| CF6-12 | The ledger is a JSONL file, not immudb | Existing recorder (V-13, V-25) | D24: immudb authoritative | The ledger port hides the difference. immudb is not assumed (F6-03) |
| CF6-13 | The existing logical-state mapping has 14 *different* states | V-22 | Phase 5 fourteen-state model | Different purpose. The mapping stays. The operation record uses the Phase 5 states (document 4 §9) |
| CF6-15 | Phase 5 lists EV-09 under CP-2 | Phase 5 doc 8 §4 | An approval request must not be visible before it is recorded | Phase 6 commits EV-09 at CP-1 (document 7 §4). Same fail-closed outcome, earlier point |
| CF6-14 | Phase 5 CP-3 says the approval is unspent when intent cannot be committed | Phase 5 doc 8 §4 | The existing runner consumes before acting | Order in document 5 §6: reserve claim, commit intent, then consume. The statement holds |

## 5. Open decisions

Every open decision has a recommendation and a named approver.

| ID | Question | Impact | Recommendation | Approval required from |
|---|---|---|---|---|
| OD6-01 | Approvals, claims and operation records in one SQLite database or two | One database gives atomic cross-table transactions and removes the reconciler. It changes the existing approval implementation and migrates existing rows | Start separate (D14 intact). Review before implementation | Project owner with the technical lead |
| OD6-02 | Does the person who instructed the agent count as a requester for D22? | Yes closes a laundering path (agent as proxy). No allows that person to approve what they asked for | Yes (stricter) | Project owner |
| OD6-03 | Role assignment for `approval:list`, `approval:cancel`, `operation:propose`, `operation:read`, `recovery:reconcile` (extends OD-02) | Roles are not assigned in Phase 6. D17 already fixes the database approval permission | Project owner decides. Keep `recovery:reconcile` away from requesters | Project owner and security reviewer |
| OD6-04 | May human roles propose database updates directly through the API? | Default design lets only the agent service principal propose | Agent only for database updates in the first release | Project owner |
| OD6-05 | Who may see the approval queue and which entries | Queue contains operation details | Approver roles and read roles. Mask values per policy | Project owner and security reviewer |
| OD6-06 | Must the reconciler differ from the requester? | Prevents a requester from closing their own uncertain operation | Yes | Project owner |
| OD6-07 | Move the existing recovery actions to digest v2 (Stage 3) | Binds policy version to recovery approvals. Changes the existing path's approval format. Needs a dual-verify window | Approve after Stage 2 is proven | Project owner (it touches the D14 exception) |
| OD6-08 | Symmetric HMAC or asymmetric signatures for seals | HMAC is simple and within one trust boundary. Asymmetric allows verification without the signing key | HMAC with key ids now. Revisit for production | Project owner and security reviewer |
| OD6-09 | Grant lifetime and delivery channel to the executor | Default 60 seconds. Channel is named pipe or authenticated loopback | 60 s. Channel after F6-05 | Technical lead and project owner |
| OD6-10 | Expose reconciliation over HTTP at all | The service method is deliberately not routed today (V-11) | Expose E13 behind the permission after OD6-03 and OD6-06 | Project owner |
| OD6-11 | Verification retry count and verification time limit | Default 3 retries. Extends Phase 5 OD-03 | 3 retries, limit within the 30 s class | Technical lead |
| OD6-12 | Shadow operation records for the existing recovery path | Gives one queue for both paths. Adds writes next to the existing path | Read-only mapping first. Shadow rows only if wanted | Project owner |

## 6. Technical dependencies

| ID | Dependency | What it blocks | Owner | Note |
|---|---|---|---|---|
| F6-01 | Production authentication, authorisation and a secret store (Phase 4 F5 and F6) | Production-grade approval security and key custody | Project owner and security reviewer | Blocks production. Not needed for the design review |
| F6-02 | Writer Windows service identity and least-privilege SQL grants (Phase 4 F1 to F3) | The WriterExecutor and any database update execution | SQL Server administrator, with the project owner's approval of the exact grants | Blocks implementation of the executor. Exact SQL is shown before any grant |
| F6-03 | immudb and the VerbaLedger service (Phase 4 F9 to F16) | Authoritative ledger. Verified receipts | Project owner and platform owner | Interim: ledger port over the existing recorder |
| F6-04 | Read-only verifier identity and path (Phase 4 F4) | Independent verification | SQL Server administrator | Blocks the verifier |
| F6-05 | Executor channel and grant key (Phase 4 F3) | Delivery of grants | Technical lead and security reviewer | Blocks the executor |
| F6-06 | SQL Server transaction, lock and error-code behaviour on a real instance (Phase 4 F8) | The statement template contract | SQL Server administrator | Contract is Unverified until proven |
| F6-07 | Conversation and agent-turn persistence (Phase 3) | Foreign keys for correlation | Project owner | Nullable ids until then |
| F6-08 | Environment registry and the per-target approval process for `WRITE_TARGET_ALLOWLIST` | Any target to become writable | Project owner, per target | The allow-list stays empty |

Phase 4 questions F1 to F16 remain **unanswered**. Phase 6 does not answer or decide them.

## 7. Residual risks

| ID | Risk | Treatment | Owner |
|---|---|---|---|
| R6-01 | One person holds two accounts and approves their own request | Organisational control (identity proofing). The software compares subjects (document 2 §5) | Security reviewer |
| R6-02 | The approval signing key is compromised | Seals can be forged within the trust boundary. Key ids and rotation limit the window. Asymmetric option OD6-08 | Project owner |
| R6-03 | Two stores cannot commit together | Write order plus the reconciler. OD6-01 removes the risk | Technical lead |
| R6-04 | SQLite write concurrency | One in-flight operation per target and a single backend instance keep writes low. Revisit if scaled out | Technical lead |
| R6-05 | The verifier cannot see rows outside the key set | Guarded by the predicate and rowcount check. Stated, not claimed | Technical lead |
| R6-06 | Development authentication only | D19 prerequisite. No production use | Project owner |

## 8. Verified repository facts (evidence index)

Every statement about existing behaviour in this package cites one of these.

| ID | Fact | Source |
|---|---|---|
| V-01 | `ApprovalService` and `SqliteApprovalStore` keep approvals in their **own SQLite file** (default `data/approvals.sqlite3`, `APPROVAL_STORE_PATH`), separate from the `OperationsStore` database | app/recovery/approvals.py |
| V-02 | Approval statuses are `pending`, `approved`, `rejected`, `expired`, `cancelled`, `consumed` | app/recovery/approvals.py STATUSES |
| V-03 | Digest v1 is SHA-256 over canonical JSON `{v:1, incident_id, action_type, parameters, target, evidence_refs (sorted), report_status}`. It does **not** include risk class, policy version, requester, expiry, environment or an operation id | approvals.py `binding_digest` |
| V-04 | The seal is HMAC-SHA256, keyed by `APPROVAL_SIGNING_KEY` (at least 32 bytes), over `{request_id, binding_digest, approver, decided_at, expires_at, decision}`. It is written only for approvals, and verified with a constant-time compare | approvals.py `ApprovalSigner` |
| V-05 | Time to live is a service setting: default 30 minutes, maximum 24 hours, checked in the constructor. It is not chosen per request | approvals.py `DEFAULT_TTL`, `MAX_TTL`, `ApprovalService.__init__` |
| V-06 | `_authorise` authenticates the credential, refuses any subject starting `policy:`, and checks the per-action permission `recovery:approve:<action>`. **It never compares the requester with the approver** | approvals.py `_authorise`, `_decide` |
| V-07 | `create_request` stores `requested_by` as a plain string (default `"agent"`). The stored `risk` field is the action specification's label (`medium` for `rerun_pipeline`, `high` for `remove_injected_condition`), **not** the `risk-policy-v1` class | approvals.py `create_request`, actions.py `ACTIONS` |
| V-08 | `check()` is read-only. It recomputes the digest, re-validates the action, tests expiry, verifies the seal, requires a recorded ledger decision entry, re-reads the approver's *current* roles, re-asks the policy checker for policy authorisations, and refuses if a TERMINAL ledger entry was written after the request | approvals.py `check`, `_terminal_since` |
| V-09 | `consume()` runs `check()`, compares the digest in constant time, then spends the approval with one conditional `UPDATE` (status `approved`, not expired, ledger decision present, digest equal). Only one caller can win | approvals.py `consume` |
| V-10 | `execution_claims` has a partial unique index on `idempotency_key` for states `claimed` and `uncertain`. The key is `idem-` plus the first 40 hex characters of SHA-256 over `[incident_id, action_type, parameters, target]`. `claim_execution`, `finish_claim`, `mark_claim_uncertain`, `release_uncertain` exist | approvals.py |
| V-11 | `ApprovalService.reconcile_uncertain` exists. It needs the same permission as approving the action and releases the claim. Its docstring says there is deliberately **no HTTP route** for it | approvals.py |
| V-12 | `ApprovalService.cancel` exists for `pending` and `approved` requests. **No HTTP route** exposes it | approvals.py, routes/approvals.py |
| V-13 | `RecoveryRunner.execute` order: attempt record read back from the ledger, suspension re-check, read-only precondition, **claim**, claim recorded, **consume**, side effect, action record, independent verify, final record. Result statuses: `blocked`, `failed`, `executed`, `succeeded_unrecorded`, `verification_failed`, `uncertain`. The last two escalate to a person | app/recovery/runner.py |
| V-14 | `RecoveryExecutor` holds `check_precondition`, `execute` and `verify` on the same object and the same service connection. Its target guard requires the database name to end in `_test` and to be on `RECOVERY_TARGET_ALLOWLIST`. The allow-list is commented out in `.env.example` | app/recovery/actions.py, .env.example |
| V-15 | HTTP routes that exist: `GET /approvals/{request_id}` (`approval:read`), `POST /approvals/{request_id}/decision` (`approval:decide`), `POST /incidents/{id}/recoveries` (`recovery:request`), `GET /recoveries`, `GET /incidents/{id}/recoveries`, `GET /recoveries/{id}`, `GET /recoveries/{id}/governance` (all `recovery:read`), `POST /recoveries/{id}/resume` (`recovery:resume`). There is **no** approvals list, cancel or reconcile route | app/api/v1/routes/ |
| V-16 | `POST .../decision` calls `RecoveryService.decide`, which records the decision and then **resumes the recovery in the same request**, so approval and execution happen inside one HTTP call | routes/approvals.py, services/recoveries.py |
| V-17 | Authentication: bearer token only. `APPROVAL_AUTH_MODE` is `disabled` (deny all) or `dev_static`. `dev_static` reads tokens and roles from `APPROVAL_DEV_CREDENTIALS` and is refused when `APP_ENV=production`. Short tokens (under 24 characters) are rejected | app/recovery/auth.py |
| V-18 | Roles: `recovery_approver` (approve `rerun_pipeline`), `recovery_admin` (approve both actions), `governance_authority` (`governance:re_enable`), `viewer`, `api_reader`, `investigator`, `operator`. HTTP permissions are separate (`approval:decide` only lets a caller reach the endpoint) | app/recovery/auth.py, app/api/v1/permissions.py |
| V-19 | `OperationsStore` (SQLite) tables: `incidents`, `investigations`, `recoveries`, `ticket_associations`, `ticket_events`, `schema_migrations`. It has **no** conversation, agent-turn, operation or approval table. Migrations are versioned scripts applied in order | app/persistence/database.py |
| V-20 | `recoveries` has `approval_request_id`, `status`, `execution_status`, `reasons_json`, `decision_id`, `ledger_entry_ids_json`, `verified_outcome` (`verified`, `not_verified`, `unknown`, `not_applicable`), `requested_by`, timestamps, a unique index on `approval_request_id`, and a unique index allowing one active recovery per incident | database.py |
| V-21 | `RecoveryService.reconcile` turns a row stuck in `resuming` whose approval was already `consumed` into `recovery_uncertain`, marks the claim `uncertain`, and writes a `recovery_escalated` entry. It never retries | app/services/recoveries.py |
| V-22 | `lifecycle.py` maps stored statuses to 14 *logical* states by `direct`, `derived`, `approximate` or `not_stored`. It invents no transitions and persists nothing. `transition_allowed` covers only the recovery row | app/recovery/lifecycle.py |
| V-23 | `RiskPolicy` (`risk-policy-v1`): `rerun_pipeline` on `order_validation` or `reporting_prep` is LOW, on `order_ingestion` HIGH, `remove_injected_condition` HIGH, anything else UNKNOWN. Automatic authorisation is off unless `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` is true and allows one per incident, action and target | app/recovery/risk_policy.py |
| V-24 | `GovernedActionService.govern` wraps compiled VSL gates, a recorder and a `ProtectedActionRunner` (default `NoOpProtectedAction`) in a LangGraph graph guarded by an asyncio lock | app/governance/workflow.py |
| V-25 | Ledger outcomes written today include `approval_requested`, `approval_granted`, `approval_rejected`, `approval_granted_by_policy`, `approval_attempt_refused`, `approval_cancelled`, `idempotency_claim_acquired`, `idempotency_claim_reconciled`, `recovery_attempt`, `recovery_succeeded`, `recovery_failed`, `recovery_blocked`, `recovery_verification_failed`, `recovery_uncertain`, `recovery_escalated` | approvals.py, runner.py, services/recoveries.py |
| V-26 | The dashboard decision panel takes the approver's own token in a password field, relays it once with the decision, and does not keep it. It states that the server checks the permission | dashboard/ops_app.py, ops_client.py |
| V-27 | When a ledger write fails after an approval was granted, the service reverts the approval to `pending` on a best-effort basis. If the revert fails, the approval stays unusable because `ledger_decision_entry` is empty | approvals.py `_decide` |
| V-28 | Expiry is applied lazily: a `pending` request is flipped to `expired` when someone tries to decide it. `check()` reports `expired` for pending or approved requests past `expires_at` without writing | approvals.py |
| V-29 | Existing tests that this design must not weaken include `test_recovery_approvals.py`, `test_recovery_auth_actions.py`, `test_recovery_workflow.py`, `test_recovery_e2e.py`, `test_governance_idempotency.py`, `test_governance_lifecycle.py`, `test_governance_lifecycle_distinctions.py`, `test_api_governance.py`, `test_approval_expiry_presentation.py`, `test_permissions_and_scripts.py` | tests/ |
| V-30 | `WRITE_TARGET_ALLOWLIST` is a Phase 4 *proposed* setting. A search of `app/config.py`, `app/core` and `.env.example` found no definition of it | Phase 6 inspection (narrow search) |
| V-31 | The versioned API is mounted at `/api/v1`. Request models derive from a `Strict` base. Errors use `{error:{code,message,request_id,details}}` (class `ErrorOut`). Lists use `Page{items,total,limit,offset}`. `DecisionIn` is `{decision: approve\|reject, reason: at most 300 characters}` | app/main.py, app/api/v1/schemas.py, errors.py |
| V-32 | The recoveries list route accepts `limit` 1 to 100 and `offset` 0 to 10000 | app/api/v1/routes/recoveries.py |
