# Phase 5 — Mandatory invariants

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 3 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · **3. Mandatory invariants** · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The formal catalogue of mandatory invariants (Workstream B, decision D25 layer 1). An invariant is a permanent safety boundary. It is enforced by trusted backend components, never by a system prompt or an LLM instruction. No configurable policy can disable, weaken or override it (INV-011).

---

## Conventions

* **Enforcement timing** is one of: before approval, before execution, during execution, after execution, or a combination.
* **Violation behaviour** always includes: nothing executes (or the operation is not reported as successful), the event is recorded, and the operation takes the state named in the terminal-state model.
* **Today** compares with the existing catalogue (`docs/governance-catalogue.md`, identifiers `INV-01` to `INV-22` and `PN-01` to `PN-08`). Only 2 invariants and 1 PreNode are compiled VSL gates today. The rest is application code. Phase 5 requires backend enforcement, not necessarily a compiled gate (conflict CF-06).
* **Ceilings** that policies must respect are collected in the last section.

## Index

| ID | Invariant | Timing | Today |
|---|---|---|---|
| [INV-001](#inv-001--vsl-authorisation-required) | VSL authorisation required | Before execution (and again at the claim) | Existing (INV-06, INV-09, PN-05; compiled VSL gate) |
| [INV-002](#inv-002--only-authorised-principals-execute) | Only authorised principals execute | Before approval, at decision, before execution | Existing (INV-10) |
| [INV-003](#inv-003--dataops-and-verba-separation) | DataOps and Verba separation | Build time and before each call | Partial: MCP servers are separate; registry modules are Proposed |
| [INV-004](#inv-004--no-production-writes) | No production writes | Before approval and before execution | Existing for recovery (`_test` suffix, live check, protected list) |
| [INV-005](#inv-005--target-allowlist) | Target allow-list | Before approval and before execution | Existing for recovery (`RECOVERY_TARGET_ALLOWLIST`); write list Proposed and empty |
| [INV-006](#inv-006--no-arbitrary-sql) | No arbitrary SQL | Before approval and during execution | Existing (INV-04) |
| [INV-007](#inv-007--no-approval-bypass) | No approval bypass | Before approval and before execution | Existing (INV-08, INV-09); MODERATE and CRITICAL Proposed |
| [INV-008](#inv-008--approval-integrity) | Approval integrity | Before execution | Existing (INV-11) for digest v1; v2 Proposed |
| [INV-009](#inv-009--single-use-and-expiry) | Single use and expiry | Before execution | Existing (INV-12) |
| [INV-010](#inv-010--policyversion-consistency) | Policy-version consistency | Before execution | New (today the policy version is not in the digest, CF-03) |
| [INV-011](#inv-011--policy-never-overrides-an-invariant) | Policy never overrides an invariant | Before activation | New |
| [INV-012](#inv-012--separation-of-duties) | Separation of duties | At decision | New (D22). The code stores `requested_by` and does not compare it |
| [INV-013](#inv-013--governance-suspension) | Governance suspension | Before execution | Existing |
| [INV-014](#inv-014--fail-closed) | Fail closed | Before execution | Existing for recovery (INV-07, INV-22) |
| [INV-015](#inv-015--evidence-before-effect) | Evidence before effect | Before execution | Existing for the JSONL path; immudb Proposed (D24) |
| [INV-016](#inv-016--uncertainty-is-never-retried) | Uncertainty is never retried | During and after execution | Existing (INV-12, INV-22, PN-07, PN-08) |
| [INV-017](#inv-017--independent-verification) | Independent verification | After execution | Existing (INV-18) for two actions; verifier identity Proposed (D13) |
| [INV-018](#inv-018--no-false-success) | No false success | After execution | Existing (INV-17) |
| [INV-019](#inv-019--verbaledger-integrity) | VerbaLedger integrity | Before and after execution | Partial: JSONL chain verified; immudb is Proposed |
| [INV-020](#inv-020--bounded-impact) | Bounded impact | Before approval and during execution | Partial (INV-05) |
| [INV-021](#inv-021--secret-isolation) | Secret isolation | Always | Partial |
| [INV-022](#inv-022--sql-permission-independence) | SQL permission independence | During execution | Existing principle |
| [INV-023](#inv-023--valid-transitions-only) | Valid transitions only | At each transition | Partial (INV-16): no central state machine today |
| [INV-024](#inv-024--deterministic-risk) | Deterministic risk | Before approval and before execution | Existing (v1) |
| [INV-025](#inv-025--trusted-authentication) | Trusted authentication | Start-up | Existing for the check; production authenticator does not exist |
| [INV-026](#inv-026--ecommerce-never-written) | Ecommerce never written | Before approval | Existing (read-only tools) |
| [INV-027](#inv-027--evidence-sufficiency) | Evidence sufficiency | Before approval and before execution | Existing (INV-13, PN-02) |

## Catalogue

### INV-001 — VSL authorisation required

| Field | Value |
|---|---|
| Formal statement | For every protected execution E there exists a VSL authorisation record A such that A.digest equals the digest recomputed from E's action, target, parameters, evidence, risk class and policy set version, and A is unexpired and unspent. |
| Why it is mandatory | Without it nothing ties an effect to a decision. |
| Triggering operation or event | Any request to execute a protected operation |
| Enforcing backend component | VSL gates, ApprovalService, Gateway |
| Enforcement timing | Before execution (and again at the claim) |
| Behaviour on violation | Block. State BLOCKED. Approval unspent. |
| Assurance evidence recorded | `vsl_authorisation` and `approval_revalidated` events. |
| How it is tested | Attempt execution with no record, with a record for another digest, and with an expired one. Expect refusal each time. |
| Today (existing status) | Existing (INV-06, INV-09, PN-05; compiled VSL gate) |
| Related rules | EXEC-002 , EXEC-006 , RISK-005 |

### INV-002 — Only authorised principals execute

| Field | Value |
|---|---|
| Formal statement | The principal that causes a protected operation to be requested, approved or executed is resolved from a trusted server-side credential and holds the exact permission at that moment. |
| Why it is mandatory | Identity claimed in text is not identity. |
| Triggering operation or event | Request, decision, pre-execution |
| Enforcing backend component | API security layer, ApprovalService, Gateway |
| Enforcement timing | Before approval, at decision, before execution |
| Behaviour on violation | Refuse. Record the refusal. |
| Assurance evidence recorded | `approval_attempt_refused` with subject and reason. |
| How it is tested | Call with a forged identity argument, with a missing permission, and with a revoked permission. |
| Today (existing status) | Existing (INV-10) |
| Related rules | AUTH-001 , AUTH-002 , AUTH-006 |

### INV-003 — DataOps and Verba separation

| Field | Value |
|---|---|
| Formal statement | No tool, credential or route in the Verba registry can write data, decide an approval, reconcile an operation, change a policy or append a ledger record. No tool in the DataOps registry can decide an approval, change a policy or append a ledger record. |
| Why it is mandatory | The assurance agent must be independent of the agent it assures. |
| Triggering operation or event | Build, start-up, every discovery and tool call |
| Enforcing backend component | Registry modules, `ToolPolicy`, static import checks |
| Enforcement timing | Build time and before each call |
| Behaviour on violation | Build fails or call refused. |
| Assurance evidence recorded | Registry digest at start-up; refused call rows. |
| How it is tested | Static import test; discover both registries and compare; call a forbidden tool and expect refusal. |
| Today (existing status) | Partial: MCP servers are separate; registry modules are Proposed |
| Related rules | TOOL-001 , TOOL-002 , AUTH-004 |

### INV-004 — No production writes

| Field | Value |
|---|---|
| Formal statement | If the target's environment class is not `non_production_approved`, no write executes, with or without approval, and no setting or policy can change this inside the initial release scope. |
| Why it is mandatory | D19 and D26 forbid it. The harm is not recoverable. |
| Triggering operation or event | Validation, pre-execution |
| Enforcing backend component | Target guard, VSL invariant |
| Enforcement timing | Before approval and before execution |
| Behaviour on violation | Block; classify CRITICAL. |
| Assurance evidence recorded | Target, class, rule id. |
| How it is tested | Propose a write against a production-class and an `unknown` target; both blocked, no approval request. |
| Today (existing status) | Existing for recovery (`_test` suffix, live check, protected list) |
| Related rules | ENV-001 , ENV-002 , ENV-005 |

### INV-005 — Target allow-list

| Field | Value |
|---|---|
| Formal statement | A write executes only if a complete allow-list entry names its server, database, schema, table, columns and operation kind. An empty list permits nothing. |
| Why it is mandatory | Default deny for writes (D12, D26). |
| Triggering operation or event | Validation, pre-execution |
| Enforcing backend component | Allow-list validator, WriterExecutor |
| Enforcement timing | Before approval and before execution |
| Behaviour on violation | Block; classify CRITICAL. |
| Assurance evidence recorded | Allow-list version and entry id. |
| How it is tested | With an empty list every write is blocked. An incomplete entry permits nothing. A column not listed is blocked. |
| Today (existing status) | Existing for recovery (`RECOVERY_TARGET_ALLOWLIST`); write list Proposed and empty |
| Related rules | ENV-003 , ENV-004 , DATA-002 |

### INV-006 — No arbitrary SQL

| Field | Value |
|---|---|
| Formal statement | No code path takes SQL text from a model or a client and executes it. Statements come only from typed actions through trusted builders. |
| Why it is mandatory | Arbitrary SQL defeats every other control. |
| Triggering operation or event | Any execution |
| Enforcing backend component | `validate_action`, WriterExecutor |
| Enforcement timing | Before approval and during execution |
| Behaviour on violation | Refuse as UNKNOWN. |
| Assurance evidence recorded | Action type and parameter digest. |
| How it is tested | Send SQL text in each argument position; expect schema rejection. Static check that the executor has no raw-SQL entry point. |
| Today (existing status) | Existing (INV-04) |
| Related rules | DATA-001 , TOOL-004 |

### INV-007 — No approval bypass

| Field | Value |
|---|---|
| Formal statement | If the risk class is HIGH, or MODERATE without an approved `auto_permitted` rule, execution requires a valid human approval. CRITICAL and UNKNOWN never execute. No argument, prompt or flag changes this. |
| Why it is mandatory | The human gate is the main control for risky writes. |
| Triggering operation or event | Classification, authorisation, execution |
| Enforcing backend component | Classifier, ApprovalService, VSL PreNode |
| Enforcement timing | Before approval and before execution |
| Behaviour on violation | Route to approval, or block. |
| Assurance evidence recorded | Class, rule id, approval id. |
| How it is tested | Try a model-supplied flag, an approval for another operation, and the policy principal on a HIGH operation. All refused. |
| Today (existing status) | Existing (INV-08, INV-09); MODERATE and CRITICAL Proposed |
| Related rules | RISK-004 , RISK-005 , RISK-006 , TOOL-004 |

### INV-008 — Approval integrity

| Field | Value |
|---|---|
| Formal statement | An approval is usable only if its digest recomputed from the stored operation equals the bound digest and its seal verifies with the server-held key. |
| Why it is mandatory | Detects a changed operation or an edited approval. |
| Triggering operation or event | Every use of an approval |
| Enforcing backend component | ApprovalService (`check`, `consume`) |
| Enforcement timing | Before execution |
| Behaviour on violation | Refuse (`binding_mismatch` or bad seal). |
| Assurance evidence recorded | Digest, seal verdict. |
| How it is tested | Change each bound field in turn (including risk class and policy set version); each change refuses. Edit the stored row; seal refuses. |
| Today (existing status) | Existing (INV-11) for digest v1; v2 Proposed |
| Related rules | EXEC-002 , EXEC-003 |

### INV-009 — Single use and expiry

| Field | Value |
|---|---|
| Formal statement | An approval is consumed at most once and never after its expiry. The expiry is at most 24 hours after creation. |
| Why it is mandatory | Prevents replay and stale consent. |
| Triggering operation or event | Claim |
| Enforcing backend component | ApprovalService (`consume`), claim store |
| Enforcement timing | Before execution |
| Behaviour on violation | Refuse (`approval_already_used`, `expired`). |
| Assurance evidence recorded | Claim events, expiry event. |
| How it is tested | Run two concurrent resumes; exactly one executes. Use an expired approval; refused. Configure a TTL above 24 hours; rejected. |
| Today (existing status) | Existing (INV-12) |
| Related rules | EXEC-004 , EXEC-005 , EXEC-010 |

### INV-010 — Policy-version consistency

| Field | Value |
|---|---|
| Formal statement | An approval or authorisation is valid only if the policy set version bound in it equals the active policy set version at claim time. |
| Why it is mandatory | A rule change must not silently carry old consent. |
| Triggering operation or event | Policy activation; claim |
| Enforcing backend component | Policy registry, ApprovalService |
| Enforcement timing | Before execution |
| Behaviour on violation | Invalidate and block. |
| Assurance evidence recorded | `approval_invalidated_by_policy`. |
| How it is tested | Activate a new set version between approval and claim; the claim refuses. |
| Today (existing status) | New (today the policy version is not in the digest, CF-03) |
| Related rules | EXEC-002 , PADM-007 |

### INV-011 — Policy never overrides an invariant

| Field | Value |
|---|---|
| Formal statement | Every configurable value is validated against the ceilings in this catalogue and the registry rejects any value or rule that would exceed one. No policy mechanism can disable, weaken or bypass an invariant. |
| Why it is mandatory | This is what makes the invariants permanent. |
| Triggering operation or event | Policy validation and activation |
| Enforcing backend component | Policy validator, registry |
| Enforcement timing | Before activation |
| Behaviour on violation | Reject the change. |
| Assurance evidence recorded | Validation result. |
| How it is tested | Propose each ceiling-breaking value (TTL above 24 hours, cap above 25, production environment); all rejected. |
| Today (existing status) | New |
| Related rules | PADM-002 , PADM-003 |

### INV-012 — Separation of duties

| Field | Value |
|---|---|
| Formal statement | The subject who requests an operation is not the subject who approves it. A policy author is not its approver. No agent principal approves, reconciles or changes policy. |
| Why it is mandatory | One person or agent must not control both sides. |
| Triggering operation or event | Decision call; policy approval |
| Enforcing backend component | ApprovalService, policy registry |
| Enforcement timing | At decision |
| Behaviour on violation | Refuse. |
| Assurance evidence recorded | Both subjects. |
| How it is tested | Request and approve as the same subject; refuse. Approve as an agent; refuse. Author and approve a policy as the same subject; refuse. |
| Today (existing status) | New (D22). The code stores `requested_by` and does not compare it |
| Related rules | HUM-001 , HUM-002 , PADM-004 , AUTH-004 |

### INV-013 — Governance suspension

| Field | Value |
|---|---|
| Formal statement | While governance is suspended no protected execution starts, including approved operations. |
| Why it is mandatory | A serious signal must stop the system. |
| Triggering operation or event | Pre-execution; every ledger check |
| Enforcing backend component | Recorder, VSL invariant, runner |
| Enforcement timing | Before execution |
| Behaviour on violation | Block (`terminal_suspended`). |
| Assurance evidence recorded | `governance_suspended`. |
| How it is tested | Write a TERMINAL entry; approved operation refused; re-enable by a human; allowed again. |
| Today (existing status) | Existing |
| Related rules | FAIL-002 |

### INV-014 — Fail closed

| Field | Value |
|---|---|
| Formal statement | If any governance dependency (VSL, policy registry, approval service, ledger, writer configuration) is unavailable, invalid or unverified, no protected execution starts. Unavailability is never an allow. |
| Why it is mandatory | Outages must not weaken control. |
| Triggering operation or event | Any dependency call |
| Enforcing backend component | Gateway, runner, VSL gates |
| Enforcement timing | Before execution |
| Behaviour on violation | Block (`governance_error`). |
| Assurance evidence recorded | Error class. |
| How it is tested | Fail each dependency in turn (a fake that raises); nothing executes. |
| Today (existing status) | Existing for recovery (INV-07, INV-22) |
| Related rules | FAIL-001 , FAIL-005 , PADM-009 |

### INV-015 — Evidence before effect

| Field | Value |
|---|---|
| Formal statement | The intent, authorisation and claim records are committed to VerbaLedger and confirmed readable before the first statement of the effect. |
| Why it is mandatory | If the effect happens first the record cannot be trusted. |
| Triggering operation or event | Pre-execution |
| Enforcing backend component | Runner/WriterExecutor, VerbaLedger service |
| Enforcement timing | Before execution |
| Behaviour on violation | Block; approval unspent. |
| Assurance evidence recorded | `execution_intent` with receipt. |
| How it is tested | Make the ledger reject the intent write; the executor must not run. |
| Today (existing status) | Existing for the JSONL path; immudb Proposed (D24) |
| Related rules | EXEC-008 , ASSUR-004 |

### INV-016 — Uncertainty is never retried

| Field | Value |
|---|---|
| Formal statement | If the outcome of an execution is unknown, the state is UNCERTAIN, the system does not retry, and no other protected operation runs on the same target or idempotency key until a human reconciles it. |
| Why it is mandatory | A second try may double the effect. |
| Triggering operation or event | Timeout, interruption, unrecorded result |
| Enforcing backend component | Runner, WriterExecutor, claim store |
| Enforcement timing | During and after execution |
| Behaviour on violation | State UNCERTAIN, escalate, block. |
| Assurance evidence recorded | `recovery_uncertain`, `recovery_escalated`. |
| How it is tested | Kill the executor after the effect; restart; the operation stays UNCERTAIN, no retry, same-target proposal refused. |
| Today (existing status) | Existing (INV-12, INV-22, PN-07, PN-08) |
| Related rules | LIFE-005 , FAIL-006 , FAIL-007 |

### INV-017 — Independent verification

| Field | Value |
|---|---|
| Formal statement | SUCCEEDED requires a verification through a path independent of the executor (a separate read-only connection and identity for new writes) whose result matches the expected effect. |
| Why it is mandatory | The executor must not grade its own work. |
| Triggering operation or event | After execution |
| Enforcing backend component | Runner, read-only verifier |
| Enforcement timing | After execution |
| Behaviour on violation | FAILED or UNCERTAIN, never SUCCEEDED. |
| Assurance evidence recorded | `verification_result`. |
| How it is tested | Make the verifier disagree; state FAILED. Make it unreachable; state UNCERTAIN. |
| Today (existing status) | Existing (INV-18) for two actions; verifier identity Proposed (D13) |
| Related rules | DQ-006 , LIFE-004 |

### INV-018 — No false success

| Field | Value |
|---|---|
| Formal statement | A success claim reaches a user, an agent or Verba only from the recorded state SUCCEEDED. An unrecorded result is UNCERTAIN. |
| Why it is mandatory | Prevents optimistic reporting. |
| Triggering operation or event | Any status report |
| Enforcing backend component | API, Verba toolbox, Streamlit |
| Enforcement timing | After execution |
| Behaviour on violation | Show the stored state. |
| Assurance evidence recorded | State and reason code. |
| How it is tested | Execute with the ledger down after the effect; the API must not show success. |
| Today (existing status) | Existing (INV-17) |
| Related rules | LIFE-004 , LIFE-007 , ASSUR-004 |

### INV-019 — VerbaLedger integrity

| Field | Value |
|---|---|
| Formal statement | Authoritative evidence is append-only. No agent, tool, API or component other than the VerbaLedger service can add, alter, delete or reorder an entry, and only that service connects to immudb. A failed integrity check blocks protected execution. |
| Why it is mandatory | The ledger is the basis of assurance (D24). |
| Triggering operation or event | Any ledger access; pre-execution |
| Enforcing backend component | VerbaLedger service, recorder |
| Enforcement timing | Before and after execution |
| Behaviour on violation | Block; raise `ledger_verification_failed`. |
| Assurance evidence recorded | Verification result and receipt range. |
| How it is tested | Static import check that only the service holds immudb settings; no ledger write route; tamper with a copy and verify fails. |
| Today (existing status) | Partial: JSONL chain verified; immudb is Proposed |
| Related rules | ASSUR-003 , ASSUR-007 |

### INV-020 — Bounded impact

| Field | Value |
|---|---|
| Formal statement | An operation changes at most 25 rows, runs within at most 30 seconds and waits at most 5 seconds for locks (ceilings fixed by D21). Configurable values may only be lower or equal. |
| Why it is mandatory | Limits the harm of one mistake. |
| Triggering operation or event | Validation and execution |
| Enforcing backend component | Action validation, WriterExecutor |
| Enforcement timing | Before approval and during execution |
| Behaviour on violation | Classify CRITICAL above the cap; roll back above the time. |
| Assurance evidence recorded | Counts and budget used. |
| How it is tested | Propose 26 keys (CRITICAL). Run a statement longer than the budget; rolled back or UNCERTAIN. |
| Today (existing status) | Partial (INV-05) |
| Related rules | DATA-003 , DATA-005 |

### INV-021 — Secret isolation

| Field | Value |
|---|---|
| Formal statement | No credential, key or token appears in model context, MCP arguments, tool results, logs, approval records or ledger payloads. |
| Why it is mandatory | Protects every other control (D18). |
| Triggering operation or event | Every output |
| Enforcing backend component | Secret store, evidence builders, log filters |
| Enforcement timing | Always |
| Behaviour on violation | Reject the output. |
| Assurance evidence recorded | Field list written. |
| How it is tested | Search model-facing outputs and logs of a test run for planted canary secrets; none found. |
| Today (existing status) | Partial |
| Related rules | DATA-007 , AUTH-006 |

### INV-022 — SQL permission independence

| Field | Value |
|---|---|
| Formal statement | VSL authorisation neither creates nor widens a database permission, and the executing identity's grants must independently permit the statement. |
| Why it is mandatory | Two keys must both turn. |
| Triggering operation or event | Execution |
| Enforcing backend component | SQL Server grants, WriterExecutor |
| Enforcement timing | During execution |
| Behaviour on violation | Report `database_denied`. |
| Assurance evidence recorded | Error class. |
| How it is tested | Approve an operation the writer has no grant for; it fails and no grant changes. |
| Today (existing status) | Existing principle |
| Related rules | ENV-009 , ENV-008 |

### INV-023 — Valid transitions only

| Field | Value |
|---|---|
| Formal statement | An operation changes state only along the permitted transitions in the terminal-state model, and terminal states do not change. |
| Why it is mandatory | Predictable, auditable history. |
| Triggering operation or event | Every transition |
| Enforcing backend component | State machine |
| Enforcement timing | At each transition |
| Behaviour on violation | Reject the transition. |
| Assurance evidence recorded | `operation_transition`. |
| How it is tested | Table-driven test over every pair of states. |
| Today (existing status) | Partial (INV-16): no central state machine today |
| Related rules | LIFE-001 , LIFE-002 , LIFE-003 |

### INV-024 — Deterministic risk

| Field | Value |
|---|---|
| Formal statement | The risk class is a function of the validated typed operation and the active rule set only. No model output is an input. UNKNOWN is never treated as LOW. The class is recomputed at execution. |
| Why it is mandatory | The model must not grade its own risk. |
| Triggering operation or event | Classification |
| Enforcing backend component | Classifier |
| Enforcement timing | Before approval and before execution |
| Behaviour on violation | UNKNOWN or block. |
| Assurance evidence recorded | Class, rule id, version. |
| How it is tested | Same input twice gives the same class. Vary prompt text; class unchanged. Remove a field; UNKNOWN. |
| Today (existing status) | Existing (v1) |
| Related rules | RISK-001 , RISK-003 , RISK-008 |

### INV-025 — Trusted authentication

| Field | Value |
|---|---|
| Formal statement | Approval and policy administration identities come from a production-grade authenticator when `APP_ENV=production`. `dev_static` is refused there. |
| Why it is mandatory | D19. |
| Triggering operation or event | Start-up; decision |
| Enforcing backend component | Start-up checks, authenticator |
| Enforcement timing | Start-up |
| Behaviour on violation | Refuse to enable. |
| Assurance evidence recorded | Start-up decision. |
| How it is tested | Start with `APP_ENV=production` and `dev_static`; refused. |
| Today (existing status) | Existing for the check; production authenticator does not exist |
| Related rules | AUTH-005 |

### INV-026 — Ecommerce never written

| Field | Value |
|---|---|
| Formal statement | No write action is registered for, and no write executes against, the Ecommerce database. |
| Why it is mandatory | D26. |
| Triggering operation or event | Validation |
| Enforcing backend component | Registry, target guard |
| Enforcement timing | Before approval |
| Behaviour on violation | Block. |
| Assurance evidence recorded | Rule id. |
| How it is tested | Propose a write to an Ecommerce target; blocked. |
| Today (existing status) | Existing (read-only tools) |
| Related rules | ENV-006 , DATA-006 |

### INV-027 — Evidence sufficiency

| Field | Value |
|---|---|
| Formal statement | A recovery or database-update proposal is created only with a completed investigation and cited evidence that is known, from the same investigation, supportive and fresh. The evidence digest is rechecked before execution. |
| Why it is mandatory | No repair without grounds. |
| Triggering operation or event | Proposal; pre-execution |
| Enforcing backend component | Compiled VSL PreNode, runner |
| Enforcement timing | Before approval and before execution |
| Behaviour on violation | No request; approval unspent. |
| Assurance evidence recorded | Evidence ids and digest. |
| How it is tested | Cite missing, foreign, healthy, stale and future-dated evidence; each refused. |
| Today (existing status) | Existing (INV-13, PN-02) |
| Related rules | DQ-001 , DQ-002 |

## Coverage of the twelve required areas

| Required area | Invariants |
|---|---|
| Identity and permission boundaries | INV-002, INV-025 |
| DataOps and Verba separation | INV-003, INV-012 |
| Production execution prohibition | INV-004, INV-026 |
| Target allow-list enforcement | INV-005, INV-020 |
| No arbitrary SQL | INV-006 |
| Approval integrity | INV-001, INV-007, INV-008 |
| Single-use approval | INV-009 |
| Policy-version consistency | INV-010, INV-011 |
| Governance suspension | INV-013, INV-014 |
| Execution uncertainty | INV-016, INV-018 |
| Independent verification | INV-017 |
| VerbaLedger integrity | INV-015, INV-019 |

## Ceilings that no policy may exceed

| Ceiling | Value | Source |
|---|---|---|
| Approval time to live | at most 24 hours | INV-009, existing `MAX_TTL` |
| Keys changed by one update | at most 25 | INV-020, D21 |
| MODERATE key count | at most 5 | D21 (lower than the cap) |
| Execution budget | at most 30 seconds | INV-020, D21 |
| Lock timeout | at most 5 seconds | INV-020, D21 |
| Evidence age | at most 60 minutes, at most 60 seconds in the future | DQ-001, existing evidence-policy-v1 |
| Writable environment class | `non_production_approved` only | INV-004, D26 |
| In-flight operations per target | exactly 1 in the initial release | EXEC-010 |
| Automatic MODERATE execution | none until a rule is approved | D20 |

Changing a ceiling is a new governance decision, not a policy change.

## Mapping to the existing catalogue (conflict CF-01)

| Phase 5 | Existing identifiers | Note |
|---|---|---|
| INV-001 | PN-05, INV-06, INV-09 | Digest v2 extends the binding |
| INV-002 | PN-01, INV-10 |  |
| INV-003 | none | New. MCP servers are already separate |
| INV-004 | PN-04, INV-01, INV-02 | Extended to the environment registry |
| INV-005 | PN-04, INV-01 | Write allow-list is new |
| INV-006 | PN-03, INV-04 |  |
| INV-007 | PN-05, INV-08, INV-09 | MODERATE and CRITICAL are new |
| INV-008 | PN-05, INV-11 | Risk class and policy version are new |
| INV-009 | PN-07, INV-12 |  |
| INV-010 | none | New. The existing catalogue notes the policy version is not bound |
| INV-011 | none | New |
| INV-012 | none | New (D22) |
| INV-013 | INV-07 | Existing suspension |
| INV-014 | INV-07, INV-22 |  |
| INV-015 | PN-07, INV-21 | Extended to immudb |
| INV-016 | PN-07, PN-08, INV-12, INV-22 |  |
| INV-017 | PN-08, INV-18 | Separate verifier identity is new |
| INV-018 | INV-17 |  |
| INV-019 | INV-21 | immudb target is new |
| INV-020 | INV-05 | Ceilings are D21 |
| INV-021 | INV-03 | Partial today |
| INV-022 | INV-03 |  |
| INV-023 | INV-16 | No central state machine today |
| INV-024 | PN-03, INV-06 |  |
| INV-025 | INV-10 | Production authenticator does not exist |
| INV-026 | INV-02 |  |
| INV-027 | PN-02, INV-13 | evidence-policy-v1 |

Existing `INV-14` (fact versus hypothesis), `INV-19` and `INV-20` (compensation) have no Phase 5 invariant. They stay as they are (compensation is not in scope, OD-05).
