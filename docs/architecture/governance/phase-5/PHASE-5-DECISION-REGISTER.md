# Phase 5 — Decision register

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 11 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · **11. Decision register** · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The register of decisions, conflicts, open questions and implementation dependencies for Phase 5. It records what is approved, what Phase 5 proposes and what is unresolved, and keeps them apart.

---

## 1. Approved decisions preserved (D10 to D24)

D1 to D9 (Phase 3 and Phase 4) are also preserved and unchanged. **No approved decision was changed by Phase 5.**

| ID | Decision | Where Phase 5 applies it |
|---|---|---|
| D10 | Separate DataOps Writer MCP server and a privileged WriterExecutor process | TOOL-003, EXEC-007, AUTH-006, document 6 steps 2 and 15 |
| D11 | Dedicated Windows service identity for the writer, subject to least-privilege verification and technical feasibility | ENV-008, INV-022, FAIL-008. Feasibility F1 to F3 stays open |
| D12 | `WRITE_TARGET_ALLOWLIST` empty during initial implementation | ENV-003, INV-005, CPOL-006. **Remains empty** |
| D13 | Dedicated read-only verifier for MVP-2 | INV-017, DQ-006, document 6 step 17 |
| D14 | Existing recovery execution path unchanged temporarily, with documented restrictions | ENV-007, CF-11, document 5 §4 |
| D15 | LOW-risk autonomy only in non-production, after tests and a separate enablement approval | RISK-007, CPOL-002 |
| D16 | Four risk classes. Approval digest bound to the risk class and the policy version | RISK-001 to RISK-009, EXEC-002, INV-008, INV-010, INV-024 |
| D17 | New database-update approval permission restricted to `recovery_admin` | HUM-003 |
| D18 | Secrets stored server-side and never exposed to the model, MCP arguments or logs | INV-021, AUTH-006, DATA-007 |
| D19 | Production enablement deferred until proper authentication and authorisation exist | AUTH-005, INV-025, INV-004 |
| D20 | MODERATE operations need human approval by default | RISK-006, CPOL-011 |
| D21 | Initial limits: 1 to 5 keys MODERATE, 25-key hard cap, 30 second budget, 5 second lock timeout | DATA-003, DATA-005, INV-020, CPOL-008, CPOL-012 |
| D22 | An approver must not approve their own request | HUM-001, INV-012, CF-10 |
| D23 | Insert, delete and batch reprocessing deferred | DATA-001, RISK-003, matrix M-14 |
| D24 | immudb is the primary and authoritative VerbaLedger backend. JSONL is an export, backup or migration format | ASSUR-001 to ASSUR-007, EXEC-008, FAIL-003, INV-015, INV-019, document 8 |

## 2. Decisions approved for Phase 5

| ID | Decision | Applied in |
|---|---|---|
| **D25** | Governance policy model: **both** mandatory invariants and configurable policies. Invariants are permanent and cannot be disabled, weakened or overridden by ordinary policy. Policies control operating behaviour inside them. A policy can never override an invariant | Documents 3 and 4. INV-011, PADM-001 to PADM-009 |
| **D26** | Initial autonomous execution scope: approved non-production environments only. Production writes prohibited. `WRITE_TARGET_ALLOWLIST` stays empty until each target is approved. Non-production does not mean authorised. Scope is explicit per database, table, column, operation and execution. SQL Server permissions independently enforce access. VSL authorisation does not grant SQL permissions. The writer identity is separate from `dq_reader`, `dataops_app` and administrators. No Ecommerce write. Any expansion is a separate governance decision | INV-004, INV-005, INV-022, INV-026, ENV-001 to ENV-009, CPOL-006, CPOL-010 |

Neither decision authorises configuring, granting or enabling any database permission.

## 3. Phase 5 design proposals (Proposed)

These are design choices made inside the approved decisions. They are part of the package for project-owner review. They become binding when the owner approves the implementation plan that uses them.

| ID | Proposal | Where |
|---|---|---|
| P5-01 | Domain-prefixed, three-digit identifiers, mapped to the existing PN and INV identifiers | Document 2, document 3 §Mapping, CF-01 |
| P5-02 | A versioned policy registry with a `policy_set_version` bound into approval digests | Document 4, PADM-001 to PADM-009 |
| P5-03 | Impact classes RESTRICTIVE, PERMISSIVE, NEUTRAL, INCOMPARABLE, and the rule that no pending approval survives a set change | Document 4 §9, INV-010 |
| P5-04 | An operation record with `operation_id`, correlating all events | Document 6, CF-13, OD-08 |
| P5-05 | The 14-state model with a mapping to today's stored statuses | Document 7, CF-05 |
| P5-06 | Commit-before-execute and ledger-degraded mode on top of D24 | Document 8 §4, EXEC-008, FAIL-003, ASSUR-004 |
| P5-07 | An environment registry with four environment classes | ENV-001, CPOL-010 |
| P5-08 | New permission names: `policy:propose`, `policy:approve`, `policy:activate`, `policy:suspend`, `policy:rollback`, `recovery:reconcile` (role mapping not made) | PADM-004, HUM-006, OD-02 |
| P5-09 | Asymmetric change control: restricting is quick, relaxing is slow | PADM-008, document 4 §7 |
| P5-10 | Ten assurance audit checks AUD-01 to AUD-10 | Document 8 §7 |
| P5-11 | UNCERTAIN can only be resolved by human reconciliation, with read-only verification before SUCCEEDED | Document 7, HUM-006 |
| P5-12 | An acyclic governance dependency graph, with Verba outside the enforcement path | Document 1 §6 |

## 4. Conflicts between existing behaviour and the target (documented, not resolved by code)

| ID | Finding | Existing | Target | Required resolution |
|---|---|---|---|---|
| CF-01 | Identifier styles differ | `docs/governance-catalogue.md` (generated) uses PN-01 to PN-08 and two-digit INV-01 to INV-22 | Phase 5 uses domain prefixes and three-digit identifiers (INV-001 and so on) | Both catalogues stay. `PHASE-5-MANDATORY-INVARIANTS.md` maps each Phase 5 invariant to the existing identifiers. The generated catalogue and its generator are not edited by Phase 5. |
| CF-02 | Risk class sets differ | `risk_policy` has LOW, HIGH, UNKNOWN. `ActionSpec.risk` is `medium` for `rerun_pipeline` | Four classes plus UNKNOWN, one authority (D16) | Already resolved by Phase 4 §9.7.4: `risk-policy-v2` becomes the only authority. Implementation is later work. |
| CF-03 | Policy version is not in the approval digest | Binding digest v1 covers action, parameters, target, evidence and report status | Digest v2 adds risk class and policy set version (D16) | Implementation needed before any policy-versioned approval. Until then no approval can claim policy-version consistency. |
| CF-04 | Approval executes inline | `POST /approvals/{id}/decision` approves and resumes in one request | Operations tracked by `operation_id` with status polling | The inline path stays for existing actions (D14). New long operations use the tracked path. No separate execution endpoint is assumed to exist. |
| CF-05 | State models differ | `lifecycle.py` maps stored recovery statuses to 14 logical states (Investigating, Proposed, PendingReview, Authorized, ReadyToExecute, Executing, Succeeded, Failed, OutcomeUnknown, Rejected, Expired, Compensating, Compensated, Escalated). Several are `not_stored` or `approximate` | The 14 Phase 5 states | `PHASE-5-TERMINAL-STATE-MODEL.md` gives the mapping. Compensation states are outside Phase 5 (INV-20 is not enforced today, decision OD-05). `Escalated` becomes an event, not a state. The existing module is not edited. |
| CF-06 | Few compiled VSL gates | Only 2 invariants and 1 PreNode are compiled VSL gates. The rest is application code | Invariants enforced by trusted backend components | Satisfied: Phase 5 requires backend enforcement, not necessarily a compiled gate. Each invariant names its component. Moving more into compiled gates is a later decision (OD-06). VSL Core is not changed. |
| CF-07 | The JSONL file is the authoritative ledger today | Hash-chained JSONL; immudb is an unverified optional replica | immudb is authoritative (D24) | Phase 5 specifies evidence for the target. Every claim that depends on immudb is labelled Proposed. Phase 4 §11.13 lists the changes. |
| CF-08 | Evidence metadata is unsigned | `collected_at` is stamped locally; metadata is not tamper-sealed | Evidence-bound approvals | Documented limit. A signed evidence design is outside Phase 5 (OD-07). The digest recheck (DQ-002) is kept. |
| CF-09 | Only a development authenticator exists | `disabled` and `dev_static` | Production authentication (D19) | No production enablement. INV-025 and AUTH-005 record the gate. |
| CF-10 | Separation of duties is not enforced | `requested_by` is stored; no comparison with the approver was found in the code inspected | Approver is not the requester (D22) | New check required (HUM-001). Until implemented, treat approvals as lacking this control. |
| CF-11 | The existing recovery path uses `dataops_app` | Application login with write grants | Dedicated writer identity for new writes (D11) | D14: unchanged for now. Documented in Phase 4 §9.6.1. Phase 5 does not widen it. Moving it is a future decision. |
| CF-12 | No policy registry exists | Policy is code constants and environment variables (`RECOVERY_AUTO_AUTHORIZE_LOW_RISK`, `RECOVERY_TARGET_ALLOWLIST`, a fixed TTL) | Versioned, approved, activatable policies | The registry is new design (PADM-001 to PADM-009). Until it exists the existing settings stay the only configuration. |
| CF-13 | No operation record or operation_id exists | Recovery rows, approvals and claims are stored separately | One `operation_id` correlating every event | Proposed. `operation_id` can be derived from the recovery id and claim key in the first implementation (OD-08). |
| CF-14 | Reconciliation permission is not defined | Reconciliation is a service method called by an approver | A named human permission (HUM-006) | Proposed name `recovery:reconcile`. Needs approval (OD-02). |

## 5. Open decisions

| ID | Question | Basis and impact | Recommended next step |
|---|---|---|---|
| OD-01 | Where the trusted ledger state is stored and whether an external checkpoint is used | Phase 4 F11. Impact: rollback detection depends on it | Decide during the immudb implementation design |
| OD-02 | Roles that hold the new permissions (`policy:propose`, `policy:approve`, `policy:activate`, `policy:suspend`, `policy:rollback`, `recovery:reconcile`) | No role mapping is made here. Impact: policy change control cannot start | Project owner decision before the policy registry is built |
| OD-03 | Initial numeric values for CPOL-003 to CPOL-005 and CPOL-015 | Phase 5 sets none and keeps today's built-in values. Impact: thresholds stay in code | Data owner and platform owner, with the implementation |
| OD-04 | Whether a restrictive policy change may re-validate a pending approval automatically | Phase 5 chooses the safe rule: it invalidates. Impact: operator re-proposal effort | Review after operational experience |
| OD-05 | Whether executable compensation is ever in scope | INV-20 is not enforced today. Impact: none for Phase 5 | Separate governance decision |
| OD-06 | Whether more invariants move into compiled VSL gates | Needs vsl-core work. Impact: strength of enforcement evidence | Separate decision with VSL owners |
| OD-07 | Signed evidence collection | Needed to close CF-08. Impact: evidence provenance limit | Separate design |
| OD-08 | Representation of `operation_id` (derived or stored first) | Impact: migration of existing recovery rows | Decide in the implementation plan |
| OD-09 | Re-approval fast path after a permissive or neutral policy change | Not designed. Impact: operator effort only, not safety | Defer |
| OD-10 | Whether a second approver is ever required for HIGH operations | CPOL-007 allows it. Impact: none initially | Defer |

## 6. Carry-over technical feasibility questions from Phase 4

Phase 4 §14.4 lists F1 to F16 (Windows service identity, SQL grants, executor channel, read-only verifier, secret store, production authentication, digest v2 compatibility, statement timeouts, immudb behaviour and the ledger migration). **None is answered or decided by Phase 5.** The ones that block implementation are F1 to F3 (writer identity), F5 (secrets), F6 (production authentication) and F9 to F16 (immudb).

## 7. Implementation dependencies for later phases

| Dependency | Source | Note |
|---|---|---|
| Digest v2 and `risk-policy-v2` | D16, CF-02, CF-03 | Existing approval, risk and governance tests must stay unedited. New tests only |
| Policy registry and evaluator | P5-02, CF-12 | Needs role decision OD-02 and a storage decision (OperationsStore is the natural place) |
| Operation record and state machine | P5-04, P5-05, CF-05, CF-13 | Migration of existing recovery rows (OD-08) |
| Governance Gateway and delegation token | D10, AUTH-006 | Secret storage F5 |
| WriterExecutor, writer identity, read-only verifier identity | D11, D13 | Feasibility F1 to F4. Separate approval for any identity or permission, with exact SQL shown first. Not done |
| VerbaLedger service on immudb | D24 | vsl-core support F9, immudb behaviour F10, trusted state F11, backup F12, timeouts F13, export permission F14, key design F15, test strategy F16. Not done |
| Requester is not approver check | D22, CF-10 | Small change in ApprovalService. Not made |
| Production authentication | D19, CF-09 | Needed before any production enablement. Not designed |
| Streamlit Governance and Approvals screen | HUM-004 | Later UI work |
| Enablement decisions | D15, D12 | Separate explicit approval per environment and per target |

## 8. Traceability from decision to enforcement

Every invariant lists its related rules (document 3). Every rule names its enforcement component (document 2). The check script that produced document 12 confirmed that every identifier used in any document is defined exactly once.
