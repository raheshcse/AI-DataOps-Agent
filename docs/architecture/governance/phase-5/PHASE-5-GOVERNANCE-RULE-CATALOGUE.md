# Phase 5 — Governance rule catalogue

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 2 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · **2. Governance rule catalogue** · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The complete rule catalogue for Workstream A. Each rule has a stable identifier, testable conditions, an enforcement component and required evidence. Mandatory rules cannot be turned off by a configurable policy. Configurable rules take their values from policies (document 4) inside invariant ceilings (document 3).

---

## How to read this catalogue

* **Identifiers:** `AUTH`, `TOOL`, `DATA`, `ENV`, `RISK`, `DQ`, `EXEC`, `HUM`, `FAIL`, `LIFE`, `ASSUR`, `PADM` followed by three digits. They are stable. A retired rule keeps its number.
* **Not the existing catalogue.** `docs/governance-catalogue.md` (generated) uses `PN-01` to `PN-08` and `INV-01` to `INV-22`. Phase 5 does not replace it. Document 3 maps the two (conflict CF-01).
* **Default failure behaviour** (shown as *Default* when a rule has no special case): Refuse. The operation moves to BLOCKED with the reason code. Nothing executes and no approval is consumed.
* **Default evidence:** A decision event with rule id, reason code, operation_id and policy_set_version (see ASSUR-001).
* **"Existing status"** says what the repository already does. It is never a claim that the future behaviour is built.

## Summary by domain

| Domain | Prefix | Rules | Mandatory | Configurable |
|---|---|---|---|---|
| 1. Identity and authority | `AUTH` | 6 | 6 | 0 |
| 2. Agent permissions and tool access | `TOOL` | 6 | 6 | 0 |
| 3. Database and data protection | `DATA` | 7 | 5 | 2 |
| 4. Environment and target restrictions | `ENV` | 9 | 9 | 0 |
| 5. Deterministic risk classification | `RISK` | 9 | 7 | 2 |
| 6. Data quality and pipeline integrity | `DQ` | 6 | 3 | 3 |
| 7. Approval and execution controls | `EXEC` | 10 | 8 | 2 |
| 8. Human oversight and separation of duties | `HUM` | 6 | 6 | 0 |
| 9. Governance suspension and failure handling | `FAIL` | 8 | 8 | 0 |
| 10. Terminal states and operation lifecycle | `LIFE` | 7 | 7 | 0 |
| 11. Assurance and VerbaLedger evidence | `ASSUR` | 7 | 7 | 0 |
| 12. Policy administration and version management | `PADM` | 9 | 9 | 0 |
| **Total** | | **90** | **81** | **9** |

## 1. Identity and authority

### AUTH-001 — Identity comes only from the server

| Field | Value |
|---|---|
| Rule description | Every protected request, approval, rejection, reconciliation and policy-administration call is attributed to a subject derived from the authenticated server-side credential. Any identity, role or permission value inside model output, tool arguments or request bodies is ignored. |
| Rule classification | Authorisation |
| Purpose | Stop a model or client from claiming an identity |
| Trigger condition | Any protected request, approval decision, reconciliation or policy-administration call |
| Required preconditions | Authentication mode is not `disabled` |
| Enforcement component | Backend API security layer (`require(permission)`), Governance Gateway |
| Expected decision or behaviour | Resolve a `Caller` from the credential, or refuse with 401. Never read identity from arguments. |
| Failure behaviour | Refuse. Record `approval_attempt_refused` with the reason. No state change. |
| Required evidence | Attempt event with subject (or `unauthenticated`), route, reason code. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for approvals and `/ledger`; Gateway is Proposed |

### AUTH-002 — Per-action permissions, re-checked at every stage

| Field | Value |
|---|---|
| Rule description | Each protected action has its own permission: `recovery:request` to request, `recovery:approve:<action>` to approve. The permission is checked when the request is made, when the decision is made and again immediately before execution. A permission revoked in between blocks execution. |
| Rule classification | Authorisation |
| Purpose | Prevent stale or borrowed authority |
| Trigger condition | Request, decision, and the revalidation step before execution |
| Required preconditions | Caller resolved by AUTH-001 |
| Enforcement component | ApprovalService (`_authorise`, `check`), Gateway per-call re-check |
| Expected decision or behaviour | Allow only when the caller holds the exact permission at that moment. |
| Failure behaviour | Refuse with `not_permitted`. Approval stays unspent. |
| Required evidence | Permission name checked, subject, decision, timestamp. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for approve and request; pre-execution re-check at the Gateway is Proposed |

### AUTH-003 — The policy principal cannot be impersonated

| Field | Value |
|---|---|
| Rule description | The subject `policy:risk-policy-*` is reserved for policy authorisation. No authenticated caller may present it, and an authorisation made by it is accepted only while the policy checker still permits it at use time. |
| Rule classification | Authorisation |
| Purpose | Stop a human or agent from forging a policy authorisation |
| Trigger condition | Any decision call; any use of an approval decided by the policy principal |
| Required preconditions | Reserved prefix defined in code |
| Enforcement component | ApprovalService (`POLICY_PRINCIPAL_PREFIX` checks, `policy_checker`) |
| Expected decision or behaviour | Refuse any caller with the reserved prefix; re-check the policy at consumption. |
| Failure behaviour | Refuse. Approval invalid. |
| Required evidence | Refusal event with subject and reason code. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### AUTH-004 — Agents hold no approval or policy authority

| Field | Value |
|---|---|
| Rule description | Agent principals (`agent:dataops`, `agent:verba`) hold no `recovery:approve:*`, `recovery:reconcile`, `policy:*` or ledger-write permission, and no registry contains a tool that exercises them. |
| Rule classification | Prohibition |
| Purpose | Make the agent unable to approve, reconcile or change policy |
| Trigger condition | Any attempt by an agent principal to call those functions; build-time registry check |
| Required preconditions | Role map is defined in code |
| Enforcement component | Permission map (`ROLE_PERMISSIONS`), registry static check |
| Expected decision or behaviour | Deny. Static check fails the build if an agent role gains one of these permissions. |
| Failure behaviour | Refuse with `not_permitted`. |
| Required evidence | Refusal event. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: roles exist; no agent principal and no static check yet |

### AUTH-005 — Production authentication gate

| Field | Value |
|---|---|
| Rule description | `dev_static` authentication is refused when `APP_ENV=production`. Any production enablement of a protected capability is deferred until production authentication and authorisation exist (D19). This gate does not authorise production writes; INV-004 prohibits them. |
| Rule classification | Prohibition |
| Purpose | Keep a development credential out of production |
| Trigger condition | Application start-up; any enablement decision |
| Required preconditions | `APP_ENV` readable |
| Enforcement component | Start-up checks (`app.core.startup`), enablement gates |
| Expected decision or behaviour | Refuse to start protected capability in production with `dev_static`. |
| Failure behaviour | Capability stays disabled. |
| Required evidence | Start-up refusal and enablement decision recorded. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for the static authenticator; production authentication does not exist |

### AUTH-006 — Delegation token is server-side and short-lived

| Field | Value |
|---|---|
| Rule description | The Gateway accepts a writer proposal only with a short-lived signed delegation token attached by `ToolPolicy` from the trusted turn context. The model never sees the token and cannot supply one. |
| Rule classification | Authorisation |
| Purpose | Bind a proposal to a real, current turn and caller |
| Trigger condition | Every call from `dataops-writer` to the Gateway |
| Required preconditions | Signing key in the server-side secret store (D18) |
| Enforcement component | Governance Gateway, `ToolPolicy` |
| Expected decision or behaviour | Accept only a valid, unexpired token bound to turn id and registry. |
| Failure behaviour | Refuse. No operation is created. |
| Required evidence | Token id (not the token), turn id, outcome. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

## 2. Agent permissions and tool access

### TOOL-001 — Separate registries

| Field | Value |
|---|---|
| Rule description | The DataOps and Verba registries are separate modules with no shared tool object. A static check proves neither imports the other's tools. |
| Rule classification | Prohibition |
| Purpose | Keep the two agents' authority apart (Phase 3, Phase 4) |
| Trigger condition | Build and test time; every discovery call |
| Required preconditions | Registry modules exist |
| Enforcement component | Registry modules, static import test |
| Expected decision or behaviour | Registry contents are fixed per agent. |
| Failure behaviour | Build fails; discovery refuses. |
| Required evidence | Test result and registry digest recorded at start-up. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for MCP servers; registry modules Proposed (Phase 4) |

### TOOL-002 — Verba is read-only

| Field | Value |
|---|---|
| Rule description | The Verba registry contains only read-only tools under `ledger:read` and the Verba toolbox. It has no database, writer, approval-decision, reconciliation or policy tool and no credential for any of them. |
| Rule classification | Prohibition |
| Purpose | Verba must not be an execution authority |
| Trigger condition | Verba tool discovery and every Verba tool call |
| Required preconditions | Registry defined |
| Enforcement component | Verba registry, `ToolPolicy` |
| Expected decision or behaviour | Deny anything outside the registry. |
| Failure behaviour | Refuse; record the denied call. |
| Required evidence | Tool-call audit row with outcome `denied`. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (seven read-only tools) |

### TOOL-003 — Write tools are discoverable only when every gate holds

| Field | Value |
|---|---|
| Rule description | The `dataops-writer` tools appear in discovery only when all enablement gates (Phase 4 §9.5.3) hold. Otherwise the tools do not exist for the agent. |
| Rule classification | Prohibition |
| Purpose | Make a disabled write capability invisible, not merely refused |
| Trigger condition | Each discovery call |
| Required preconditions | Gate values readable |
| Enforcement component | Writer registry, enablement gates |
| Expected decision or behaviour | Return an empty write registry unless all gates hold. |
| Failure behaviour | Registry empty; no write tool callable. |
| Required evidence | Gate states recorded when they change. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### TOOL-004 — Closed tool schemas

| Field | Value |
|---|---|
| Rule description | No write tool schema has any `risk`, `approval`, `auto`, `policy`, `skip_*`, `sql`, `connection` or identity field, and every schema rejects unknown fields. |
| Rule classification | Validation |
| Purpose | A model cannot pass a way around governance as an argument |
| Trigger condition | Every write tool call |
| Required preconditions | Schema versions pinned |
| Enforcement component | MCP tool schemas (`extra=forbid`), Gateway validation |
| Expected decision or behaviour | Reject the call with a validation error. |
| Failure behaviour | Refuse. Nothing proposed. |
| Required evidence | Validation failure code, argument digest. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed (existing actions already use strict models) |

### TOOL-005 — Unknown tool means refusal

| Field | Value |
|---|---|
| Rule description | A tool name not in the calling agent's registry is refused and recorded. There is no fallback to another registry. |
| Rule classification | Prohibition |
| Purpose | Default deny |
| Trigger condition | Any tool call |
| Required preconditions | Registry loaded |
| Enforcement component | `ToolPolicy` |
| Expected decision or behaviour | Deny. |
| Failure behaviour | Refuse. |
| Required evidence | Tool-call audit row. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for the MCP clients; Proposed for the full policy |

### TOOL-006 — Tool-call audit

| Field | Value |
|---|---|
| Rule description | Every tool call writes an audit row with turn id, agent, tool, schema version, argument digest, outcome code, duration, size and permission decision. Rows carry no message text, secrets or record values. |
| Rule classification | Assurance |
| Purpose | Be able to explain every call and refusal |
| Trigger condition | Every tool call |
| Required preconditions | OperationsStore reachable |
| Enforcement component | `ToolPolicy`, OperationsStore |
| Expected decision or behaviour | Record. A failure to record blocks a protected tool call and does not block a read-only call. |
| Failure behaviour | Protected call refused. |
| Required evidence | The audit row itself. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

## 3. Database and data protection

### DATA-001 — Typed operations only

| Field | Value |
|---|---|
| Rule description | The executor runs only parameterised statements built by trusted code from a validated typed action and an allow-list entry. No text from a model reaches a SQL statement as SQL. |
| Rule classification | Prohibition |
| Purpose | Remove arbitrary SQL as a possibility |
| Trigger condition | Every execution |
| Required preconditions | Typed action validated |
| Enforcement component | `validate_action`, WriterExecutor |
| Expected decision or behaviour | Build statements only from typed fields. |
| Failure behaviour | Refuse (UNKNOWN or validation failure). |
| Required evidence | Action type and parameter digest. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for two actions; WriterExecutor Proposed |

### DATA-002 — Column and key scope

| Field | Value |
|---|---|
| Rule description | A database update may change only the columns named in the allow-list entry. Key columns can never be changed. A change to a key column is CRITICAL. |
| Rule classification | Constraint |
| Purpose | Limit what an approved update can touch |
| Trigger condition | Validation of `apply_database_update` |
| Required preconditions | Allow-list entry loaded |
| Enforcement component | Action validation, risk classifier |
| Expected decision or behaviour | Reject; classify CRITICAL. |
| Failure behaviour | Blocked. |
| Required evidence | Rule id RISK-004 and offending column names (not values). |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### DATA-003 — Exact keys and bounded size

| Field | Value |
|---|---|
| Rule description | An update names 1 to N exact keys. MODERATE allows 1 to 5, the hard cap is 25 (D21). No unbounded or keyless `WHERE` exists. Above the hard cap is CRITICAL. |
| Rule classification | Constraint |
| Purpose | Bound the blast radius |
| Trigger condition | Validation and again at execution |
| Required preconditions | Key list present |
| Enforcement component | Action validation, classifier, executor |
| Expected decision or behaviour | Classify by key count: 1–5 MODERATE, 6–25 HIGH, above 25 CRITICAL. |
| Failure behaviour | Blocked or escalated per class. |
| Required evidence | Key count and class. |
| Mandatory or configurable | Configurable |
| Existing status | Proposed. Values are configurable only within INV-020 |

### DATA-004 — Expected-before check and rowcount check

| Field | Value |
|---|---|
| Rule description | An update changes a row only where the current values equal `expected_before`. The number of rows changed must equal the number of keys. Any difference rolls the transaction back. |
| Rule classification | Constraint |
| Purpose | Detect that the data changed since the proposal |
| Trigger condition | During execution |
| Required preconditions | Transaction open, locks held |
| Enforcement component | WriterExecutor |
| Expected decision or behaviour | Commit only when every row matched and the count matches. |
| Failure behaviour | Rollback; operation FAILED (no effect) with reason `precondition_changed`. |
| Required evidence | Row count expected and actual; no values. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### DATA-005 — One transaction, bounded time

| Field | Value |
|---|---|
| Rule description | A write runs in one transaction with a lock timeout and an execution budget. The initial values are 5 seconds and 30 seconds (D21). Any timeout rolls back where the database can, and the outcome is UNCERTAIN where the executor cannot tell. |
| Rule classification | Constraint |
| Purpose | Prevent long locks and silent partial effects |
| Trigger condition | During execution |
| Required preconditions | Budget values from policy |
| Enforcement component | WriterExecutor |
| Expected decision or behaviour | Roll back and report; set UNCERTAIN when the result is unknown. |
| Failure behaviour | FAILED or UNCERTAIN as stated. |
| Required evidence | Budget used, outcome code. |
| Mandatory or configurable | Configurable |
| Existing status | Proposed. Statement-timeout support is unverified (F8) |

### DATA-006 — Protected data stores are never targets

| Field | Value |
|---|---|
| Rule description | System databases, `dataops_sim`, the Ecommerce database, the SQLite stores and the ledger are never write targets, whatever an allow-list says. |
| Rule classification | Prohibition |
| Purpose | Protect the platform's own records |
| Trigger condition | Target validation |
| Required preconditions | Protected list defined |
| Enforcement component | Target guard (`PROTECTED_DATABASES`), allow-list validator |
| Expected decision or behaviour | Classify CRITICAL and block. |
| Failure behaviour | Blocked. |
| Required evidence | Target name and rule id. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (guard); extended list Proposed |

### DATA-007 — No sensitive content in evidence

| Field | Value |
|---|---|
| Rule description | Ledger entries and approval records carry identifiers, codes, digests and bounded text. Before-images are kept in the OperationsStore only. No secret, chat text or raw record value enters the ledger. |
| Rule classification | Constraint |
| Purpose | Keep evidence safe to retain |
| Trigger condition | Every evidence write |
| Required preconditions | Payload builder defined |
| Enforcement component | Evidence builders, VerbaLedger service |
| Expected decision or behaviour | Strip and bound before write; reject a payload that fails the check. |
| Failure behaviour | Refuse the write; operation BLOCKED (before execution). |
| Required evidence | Field list written. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing bounding of text; before-image rule Proposed |

## 4. Environment and target restrictions

### ENV-001 — Every target has an environment class

| Field | Value |
|---|---|
| Rule description | A target resolves to one of `production`, `non_production_approved`, `non_production_unapproved` or `unknown` from the environment registry. `unknown` is treated as production. |
| Rule classification | Validation |
| Purpose | No target is judged by its name alone |
| Trigger condition | Validation of any target |
| Required preconditions | Registry readable |
| Enforcement component | Environment registry (Proposed), target guard |
| Expected decision or behaviour | Resolve; unresolvable means `unknown`. |
| Failure behaviour | Blocked. |
| Required evidence | Environment class and registry version. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed. Today the `_test` suffix and allow-list act as the environment test |

### ENV-002 — No production writes in the initial release

| Field | Value |
|---|---|
| Rule description | A write whose target class is not `non_production_approved` is blocked, even with a valid approval. There is no override (D19, D26). |
| Rule classification | Prohibition |
| Purpose | Remove the production risk |
| Trigger condition | Validation and again before execution |
| Required preconditions | Class resolved |
| Enforcement component | Target guard, VSL invariant |
| Expected decision or behaviour | Block. |
| Failure behaviour | Blocked. Recorded as a CRITICAL event. |
| Required evidence | Target, class, rule id. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for recovery (`_test` suffix, live DB check); extended in design |

### ENV-003 — Write allow-list is empty until each target is approved

| Field | Value |
|---|---|
| Rule description | `WRITE_TARGET_ALLOWLIST` is empty at the start. Each entry needs its own explicit governance decision (D12, D26). Being non-production does not authorise a target. |
| Rule classification | Prohibition |
| Purpose | Default deny for writes |
| Trigger condition | Validation |
| Required preconditions | List loaded |
| Enforcement component | Allow-list validator |
| Expected decision or behaviour | No entry means no write. |
| Failure behaviour | Blocked. |
| Required evidence | Allow-list version. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed. The list is not implemented and stays empty |

### ENV-004 — Complete scope entries

| Field | Value |
|---|---|
| Rule description | An entry names server, database, schema, table, permitted columns, permitted operation kinds, maximum keys and environment id. An incomplete entry is invalid and permits nothing. |
| Rule classification | Validation |
| Purpose | Make scope explicit on every axis (D26) |
| Trigger condition | Allow-list load and validation |
| Required preconditions | Entry present |
| Enforcement component | Allow-list validator |
| Expected decision or behaviour | Reject incomplete entries. |
| Failure behaviour | Entry ignored; target blocked. |
| Required evidence | Entry id, missing fields. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### ENV-005 — Live target check immediately before writing

| Field | Value |
|---|---|
| Rule description | The connected database name must equal the approved target at the moment of execution (`DB_NAME()` check). |
| Rule classification | Validation |
| Purpose | Defeat configuration drift between approval and execution |
| Trigger condition | Pre-execution |
| Required preconditions | Connection open |
| Enforcement component | `assert_live_target`, WriterExecutor |
| Expected decision or behaviour | Mismatch blocks. |
| Failure behaviour | Blocked. Approval stays unspent. |
| Required evidence | Expected and actual name. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for the recovery path |

### ENV-006 — Ecommerce has no write capability

| Field | Value |
|---|---|
| Rule description | No write action is registered for the Ecommerce database and the Ecommerce database is a protected target (D26). |
| Rule classification | Prohibition |
| Purpose | Keep the unverified Ecommerce path read-only |
| Trigger condition | Any proposal naming it |
| Required preconditions | None |
| Enforcement component | Registry, target guard |
| Expected decision or behaviour | UNKNOWN or CRITICAL; blocked. |
| Failure behaviour | Blocked. |
| Required evidence | Rule id. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (read-only tools); no write path exists |

### ENV-007 — Existing recovery allow-list unchanged

| Field | Value |
|---|---|
| Rule description | `RECOVERY_TARGET_ALLOWLIST` and the existing recovery path are unchanged by Phase 5 (D14). Their transitional use of `dataops_app` and its restrictions stay as recorded in Phase 4 §9.6.1. |
| Rule classification | Constraint |
| Purpose | Avoid an unapproved change to a working path |
| Trigger condition | Design and change control |
| Required preconditions | None |
| Enforcement component | Change control |
| Expected decision or behaviour | No change without a new decision. |
| Failure behaviour | Not applicable. |
| Required evidence | Decision register entry. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### ENV-008 — Separate writer identity

| Field | Value |
|---|---|
| Rule description | The writer identity is distinct from `dq_reader`, `dataops_app` and every administrator identity (D11, D26). It is not created or granted anything by this phase. |
| Rule classification | Prohibition |
| Purpose | Isolate privilege |
| Trigger condition | Enablement and execution |
| Required preconditions | Identity exists (future) |
| Enforcement component | WriterExecutor start-up check |
| Expected decision or behaviour | Refuse to start with a forbidden identity. |
| Failure behaviour | Writer disabled. |
| Required evidence | Identity name checked (not credentials). |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed. Feasibility F1 to F3 open |

### ENV-009 — VSL authorisation does not grant SQL permission

| Field | Value |
|---|---|
| Rule description | Approval and authorisation never create or widen a database grant. The database must permit the exact statement independently. A refusal by the database is a failure to report, never a reason to widen a grant. |
| Rule classification | Prohibition |
| Purpose | Two independent keys |
| Trigger condition | Execution |
| Required preconditions | Grants set by a separate human-approved change |
| Enforcement component | SQL Server permissions, WriterExecutor |
| Expected decision or behaviour | Report the database error as FAILED. |
| Failure behaviour | FAILED with `database_denied`. |
| Required evidence | Error class (not text). |
| Mandatory or configurable | Mandatory |
| Existing status | Existing principle; the writer grants do not exist |

## 5. Deterministic risk classification

### RISK-001 — Risk is computed by trusted code

| Field | Value |
|---|---|
| Rule description | The class is computed by `risk_policy.classify` (v2) from the validated typed action, its parameters and the target entry. No model text, confidence or argument is an input. |
| Rule classification | Validation |
| Purpose | The model cannot choose its own risk |
| Trigger condition | Every proposal |
| Required preconditions | Action validated |
| Enforcement component | Risk classifier |
| Expected decision or behaviour | Return a class and a rule id. |
| Failure behaviour | UNKNOWN (RISK-003). |
| Required evidence | Class, rule id, `risk_policy_version`. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (v1: LOW, HIGH, UNKNOWN); v2 Proposed |

### RISK-002 — Closed class set

| Field | Value |
|---|---|
| Rule description | The classes are LOW, MODERATE, HIGH, CRITICAL and UNKNOWN. No other value can be stored or displayed (D16). |
| Rule classification | Constraint |
| Purpose | Avoid inconsistent labels |
| Trigger condition | Storage and display |
| Required preconditions | None |
| Enforcement component | Classifier, approval store |
| Expected decision or behaviour | Reject other values. |
| Failure behaviour | Blocked. |
| Required evidence | Class stored. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing has `ActionSpec.risk = medium` conflict (CF-02) |

### RISK-003 — UNKNOWN is refused

| Field | Value |
|---|---|
| Rule description | Missing information, an unrecognised action, malformed parameters or an unrecognised pipeline are UNKNOWN. UNKNOWN is never treated as LOW. |
| Rule classification | Prohibition |
| Purpose | Default deny |
| Trigger condition | Classification |
| Required preconditions | None |
| Enforcement component | Classifier |
| Expected decision or behaviour | Refuse. |
| Failure behaviour | Blocked. |
| Required evidence | Rule id (`unknown_action`, `unknown_pipeline`, `parameters_not_an_object`). |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### RISK-004 — CRITICAL is blocked

| Field | Value |
|---|---|
| Rule description | CRITICAL operations never receive an approval request. Ordinary human approval cannot lift the class. Only a released policy change can change what is CRITICAL. |
| Rule classification | Prohibition |
| Purpose | Make the worst cases unapprovable |
| Trigger condition | Classification |
| Required preconditions | None |
| Enforcement component | Classifier, Gateway |
| Expected decision or behaviour | Refuse before any request. |
| Failure behaviour | Blocked. |
| Required evidence | Event and rule id. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### RISK-005 — HIGH needs a human who reviewed the exact operation

| Field | Value |
|---|---|
| Rule description | HIGH needs a valid human approval bound to the exact operation. The approval screen shows the bound content. No model-controlled path replaces it. |
| Rule classification | Authorisation |
| Purpose | Human review of what will actually run |
| Trigger condition | HIGH operation |
| Required preconditions | Approver holds permission (AUTH-002) |
| Enforcement component | ApprovalService, VSL PreNode |
| Expected decision or behaviour | `PENDING_APPROVAL` until a person decides. |
| Failure behaviour | No approval, no execution. |
| Required evidence | Approval request and decision events. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### RISK-006 — MODERATE needs a human by default

| Field | Value |
|---|---|
| Rule description | MODERATE needs human approval unless a specific policy rule is explicitly marked `auto_permitted` through the policy change process (D20). The MVP has none. |
| Rule classification | Authorisation |
| Purpose | Conservative default for writes |
| Trigger condition | MODERATE operation |
| Required preconditions | CPOL-011 empty |
| Enforcement component | Classifier, ApprovalService |
| Expected decision or behaviour | `PENDING_APPROVAL`. |
| Failure behaviour | As RISK-005. |
| Required evidence | Rule id and CPOL version. |
| Mandatory or configurable | Configurable |
| Existing status | Proposed |

### RISK-007 — LOW autonomy has six conditions

| Field | Value |
|---|---|
| Rule description | LOW may run without a person only when ALL hold: an explicit authorising rule, an approved non-production target, the autonomy flag on, actionable and fresh cited evidence, within the per-incident automatic limit, and tests plus a separate enablement approval exist (D15). |
| Rule classification | Authorisation |
| Purpose | Keep autonomy narrow and reversible |
| Trigger condition | LOW operation |
| Required preconditions | All six conditions |
| Enforcement component | `RiskPolicy.evaluate`, VSL authorisation |
| Expected decision or behaviour | Authorise by policy principal; otherwise route to a person. |
| Failure behaviour | `PENDING_APPROVAL` when any condition fails. |
| Required evidence | Policy principal decision with rule id. |
| Mandatory or configurable | Configurable |
| Existing status | Existing (flag off by default; limit one per incident) |

### RISK-008 — Reclassify at execution

| Field | Value |
|---|---|
| Rule description | The class is recomputed immediately before execution. A different class from the one bound in the approval blocks execution, in either direction. |
| Rule classification | Validation |
| Purpose | Catch a change in the facts or the classifier |
| Trigger condition | Pre-execution |
| Required preconditions | Approval bound class |
| Enforcement component | Runner/WriterExecutor, ApprovalService |
| Expected decision or behaviour | Mismatch blocks. |
| Failure behaviour | Blocked, approval unspent. |
| Required evidence | Bound and recomputed class. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing recompute for LOW (`still_permits`); full recompute Proposed |

### RISK-009 — Classification evidence

| Field | Value |
|---|---|
| Rule description | Each classification records class, rule id, `risk_policy_version`, and the inputs' digest. |
| Rule classification | Assurance |
| Purpose | Make classification auditable |
| Trigger condition | Every classification |
| Required preconditions | Ledger available (EXEC-008) |
| Enforcement component | Classifier, VerbaLedger service |
| Expected decision or behaviour | Record before the next step. |
| Failure behaviour | BLOCKED if it cannot be recorded. |
| Required evidence | `risk_classified` event. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: rule id is written today |

## 6. Data quality and pipeline integrity

### DQ-001 — Evidence must be actionable, known and fresh

| Field | Value |
|---|---|
| Rule description | A proposal needs a completed investigation with status `issue_identified` and cited evidence that exists, comes from a known read-only tool, is from the same investigation, has status `issue_detected` or `warning`, is not older than 60 minutes and is not more than 60 seconds in the future (`evidence-policy-v1`). |
| Rule classification | Validation |
| Purpose | Do not repair without proof |
| Trigger condition | Proposal, and again before execution |
| Required preconditions | Evidence metadata stored |
| Enforcement component | `policy.evidence_failures` (compiled VSL PreNode) |
| Expected decision or behaviour | Pass only when every item passes. |
| Failure behaviour | No approval request; at execution the approval stays unspent. |
| Required evidence | Evidence ids and digest. |
| Mandatory or configurable | Configurable |
| Existing status | Existing |

### DQ-002 — Evidence digest rechecked

| Field | Value |
|---|---|
| Rule description | The evidence digest written at request time is recomputed before execution. A difference blocks execution. |
| Rule classification | Detection |
| Purpose | Detect edits to stored evidence after approval |
| Trigger condition | Pre-execution |
| Required preconditions | Digest recorded in the request entry |
| Enforcement component | `approval_evidence`, runner |
| Expected decision or behaviour | Block on mismatch or on a missing digest. |
| Failure behaviour | Blocked, approval unspent. |
| Required evidence | Recorded and recomputed digest. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (limits in evidence policy: metadata unsigned) |

### DQ-003 — Thresholds classify findings only

| Field | Value |
|---|---|
| Rule description | Data-quality, duplicate and freshness thresholds decide whether a finding is `issue_detected`. They never authorise or change an action. |
| Rule classification | Constraint |
| Purpose | Keep detection separate from authority |
| Trigger condition | Investigation |
| Required preconditions | Thresholds from CPOL-003 to 005 |
| Enforcement component | Diagnostics, policy registry |
| Expected decision or behaviour | Findings use the active thresholds. |
| Failure behaviour | Findings are `inconclusive`. |
| Required evidence | Threshold version in the report. |
| Mandatory or configurable | Configurable |
| Existing status | Existing thresholds are in code; versioned values are Proposed |

### DQ-004 — Closed remediation catalogue

| Field | Value |
|---|---|
| Rule description | Data-quality remediation runs only from catalogue v1, which has one entry: `remove_injected_condition`. A new entry is a governed change. |
| Rule classification | Constraint |
| Purpose | No free-form remediation |
| Trigger condition | Validation |
| Required preconditions | Catalogue loaded |
| Enforcement component | Action validator |
| Expected decision or behaviour | Unknown entry is UNKNOWN. |
| Failure behaviour | Blocked. |
| Required evidence | Catalogue version. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (one entry) |

### DQ-005 — Retry eligibility is explicit

| Field | Value |
|---|---|
| Rule description | A pipeline retry is allowed only for pipelines in CPOL-001. `order_validation` and `reporting_prep` are LOW. `order_ingestion` is HIGH because it inserts orders and idempotency is not proven. Others are UNKNOWN. |
| Rule classification | Constraint |
| Purpose | Retry only what is understood |
| Trigger condition | Retry proposal |
| Required preconditions | CPOL-001 |
| Enforcement component | Classifier |
| Expected decision or behaviour | Class by pipeline. |
| Failure behaviour | UNKNOWN is refused. |
| Required evidence | Pipeline, rule id. |
| Mandatory or configurable | Configurable |
| Existing status | Existing (R1, R2) |

### DQ-006 — Every action has an independent postcondition

| Field | Value |
|---|---|
| Rule description | Each registered action defines a postcondition that a separate read checks. An action without one cannot be registered. |
| Rule classification | Constraint |
| Purpose | Make verification possible |
| Trigger condition | Registration and execution |
| Required preconditions | Verifier exists |
| Enforcement component | Action registry |
| Expected decision or behaviour | Reject registration without a verifier. |
| Failure behaviour | Not registered. |
| Required evidence | Verifier name. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for two actions |

## 7. Approval and execution controls

### EXEC-001 — Fixed order of steps

| Field | Value |
|---|---|
| Rule description | The lifecycle steps run in the order of the lifecycle document. Execution is unreachable unless the earlier steps' evidence is recorded. |
| Rule classification | Procedure |
| Purpose | Prevent skipped checks |
| Trigger condition | Every operation |
| Required preconditions | Operation record |
| Enforcement component | Gateway, runner |
| Expected decision or behaviour | Each step checks the previous step's record. |
| Failure behaviour | Blocked. |
| Required evidence | Step events. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for recovery; the operation record is Proposed |

### EXEC-002 — Approval binds the exact operation (digest v2)

| Field | Value |
|---|---|
| Rule description | The approval binds action, target, parameters, evidence, report status, risk class and policy set version in a SHA-256 digest of canonical JSON. Any change needs a new approval. |
| Rule classification | Constraint |
| Purpose | Approval means this exact thing |
| Trigger condition | Request creation and every use |
| Required preconditions | Digest v2 implemented |
| Enforcement component | `binding_digest` (v2) |
| Expected decision or behaviour | Recompute and compare. |
| Failure behaviour | `binding_mismatch`; blocked. |
| Required evidence | Digest, risk class, policy set version. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: digest v1 lacks risk class and policy version (CF-03) |

### EXEC-003 — Sealed approvals

| Field | Value |
|---|---|
| Rule description | The approval record is sealed with an HMAC over the request id, digest, approver, time, expiry and decision, using a server-held key. A bad seal refuses. |
| Rule classification | Detection |
| Purpose | Detect an edited approval row |
| Trigger condition | Every use |
| Required preconditions | Signing key set (D18) |
| Enforcement component | `ApprovalSigner` |
| Expected decision or behaviour | Compare in constant time. |
| Failure behaviour | Refuse. |
| Required evidence | Verdict code. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### EXEC-004 — Approval expiry

| Field | Value |
|---|---|
| Rule description | The default time to live is 30 minutes and the maximum is 24 hours (CPOL-009). An expired approval never executes. A pending request past its expiry is shown as expired. |
| Rule classification | Constraint |
| Purpose | Limit how long consent lasts |
| Trigger condition | Every use and display |
| Required preconditions | Clock reliable |
| Enforcement component | ApprovalService |
| Expected decision or behaviour | Refuse when `now` is at or after expiry; refuse when the clock is unreadable. |
| Failure behaviour | Terminal state EXPIRED. |
| Required evidence | `approval_expired` event. |
| Mandatory or configurable | Configurable |
| Existing status | Existing |

### EXEC-005 — Single use, atomic

| Field | Value |
|---|---|
| Rule description | An approval is consumed by one conditional update. A second use fails. The idempotency claim allows one open claim per key. |
| Rule classification | Constraint |
| Purpose | No replay |
| Trigger condition | Claim step |
| Required preconditions | Store reachable |
| Enforcement component | `consume`, `claim_execution` |
| Expected decision or behaviour | One caller wins; others get `approval_already_used`. |
| Failure behaviour | Refuse. |
| Required evidence | Claim events. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### EXEC-006 — Revalidate everything before the claim

| Field | Value |
|---|---|
| Rule description | Immediately before the claim the Gateway rechecks identity and permissions, policy set version, risk class, target and live target, parameters, evidence, governance state and ledger verification. |
| Rule classification | Procedure |
| Purpose | Close the gap between approval and execution |
| Trigger condition | Pre-execution |
| Required preconditions | All services reachable |
| Enforcement component | Gateway, runner |
| Expected decision or behaviour | Proceed only when all pass. |
| Failure behaviour | Blocked; approval unspent. |
| Required evidence | `approval_revalidated` with the checks list. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: approvals, target, evidence and ledger are existing; policy version and per-call permission re-check are Proposed |

### EXEC-007 — Only the executor executes

| Field | Value |
|---|---|
| Rule description | Only the runner (existing actions) and the WriterExecutor (new actions) perform the effect. The WriterExecutor accepts only a sealed single-use grant from the Gateway. No MCP tool, agent or UI calls an executor method. |
| Rule classification | Prohibition |
| Purpose | One door to the effect |
| Trigger condition | Every execution |
| Required preconditions | Grant sealed |
| Enforcement component | Runner, WriterExecutor |
| Expected decision or behaviour | Reject any other caller. |
| Failure behaviour | Refuse. |
| Required evidence | Grant id. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for the runner (test T18); executor Proposed |

### EXEC-008 — Commit intent before the effect

| Field | Value |
|---|---|
| Rule description | The attempt record (intent) and the claim must be committed to VerbaLedger (immudb under D24) and read back before the first statement of the effect. If they cannot be committed, nothing executes. |
| Rule classification | Procedure |
| Purpose | Evidence before effect |
| Trigger condition | Immediately before execution |
| Required preconditions | Ledger reachable and verified |
| Enforcement component | Runner/WriterExecutor, VerbaLedger service |
| Expected decision or behaviour | Commit and confirm, or stop. |
| Failure behaviour | Blocked (`ledger_commit_failed`); approval unspent. |
| Required evidence | `execution_intent` with receipt. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for the JSONL path; immudb is Proposed (D24) |

### EXEC-009 — Long operations are tracked, not held open

| Field | Value |
|---|---|
| Rule description | An operation that may exceed the request budget runs in the background and is tracked by `operation_id`. The caller polls status. Today's recovery approval executes inline in the same request and that stays as is (D14). |
| Rule classification | Procedure |
| Purpose | Do not rely on a held HTTP request |
| Trigger condition | Operations beyond the inline budget |
| Required preconditions | Operation record |
| Enforcement component | Gateway, `get_operation_status` |
| Expected decision or behaviour | Return `operation_id` and state. |
| Failure behaviour | Timeout makes the state UNCERTAIN, not FAILED. |
| Required evidence | Operation events. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed. Existing inline execution is unchanged |

### EXEC-010 — One in-flight operation per target

| Field | Value |
|---|---|
| Rule description | Only one protected operation may run against the same target at a time. Concurrent proposals queue or are refused. |
| Rule classification | Constraint |
| Purpose | Prevent interleaved writes |
| Trigger condition | Claim |
| Required preconditions | Target key defined |
| Enforcement component | Claim store |
| Expected decision or behaviour | Refuse a second claim. |
| Failure behaviour | `duplicate_or_unreconciled_operation`. |
| Required evidence | Claim events. |
| Mandatory or configurable | Configurable |
| Existing status | Existing for the same key; per-target is Proposed |

## 8. Human oversight and separation of duties

### HUM-001 — The requester cannot approve their own request (D22)

| Field | Value |
|---|---|
| Rule description | The authenticated subject who requested an operation cannot approve it, even holding the permission. The comparison uses authenticated subjects, not names typed by a client. |
| Rule classification | Prohibition |
| Purpose | Separation of duties |
| Trigger condition | Decision call |
| Required preconditions | `requested_by` stored |
| Enforcement component | ApprovalService |
| Expected decision or behaviour | Refuse with `self_approval`. |
| Failure behaviour | Refuse; nothing consumed. |
| Required evidence | Both subjects in the refusal event. |
| Mandatory or configurable | Mandatory |
| Existing status | Not found in the code inspected (`requested_by` is stored only). Proposed |

### HUM-002 — The agent cannot approve its own operation

| Field | Value |
|---|---|
| Rule description | A request made by an agent principal can only be approved by a human with the permission. No agent principal can decide. |
| Rule classification | Prohibition |
| Purpose | The agent is never the approver |
| Trigger condition | Decision call |
| Required preconditions | AUTH-004 |
| Enforcement component | ApprovalService |
| Expected decision or behaviour | Refuse. |
| Failure behaviour | Refuse. |
| Required evidence | Refusal event. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing in effect (no agent permission); explicit check Proposed |

### HUM-003 — Approval permission is per action

| Field | Value |
|---|---|
| Rule description | `recovery:approve:rerun_pipeline` is held by `recovery_approver` and `recovery_admin`. `recovery:approve:remove_injected_condition` is held by `recovery_admin`. The new `recovery:approve:apply_database_update` is held by `recovery_admin` only (D17). |
| Rule classification | Authorisation |
| Purpose | Match authority to risk |
| Trigger condition | Decision call |
| Required preconditions | Permission map |
| Enforcement component | `ROLE_PERMISSIONS` |
| Expected decision or behaviour | Allow only holders. |
| Failure behaviour | Refuse. |
| Required evidence | Permission checked. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for two; D17 mapping Proposed |

### HUM-004 — The approver sees the exact bound operation

| Field | Value |
|---|---|
| Rule description | The decision screen and API response show action, target, parameters, expected effect, risk class and rule id, policy set version, evidence and expiry. What is shown comes from the stored bound record, not from the model's text. |
| Rule classification | Procedure |
| Purpose | Informed consent |
| Trigger condition | Approval view |
| Required preconditions | Record exists |
| Enforcement component | API `GET /approvals/{id}`, Streamlit (display only) |
| Expected decision or behaviour | Render from the record. |
| Failure behaviour | No decision possible without a record. |
| Required evidence | View event optional. |
| Mandatory or configurable | Mandatory |
| Existing status | API existing; the Governance & Approvals screen is later work |

### HUM-005 — Rejection is final

| Field | Value |
|---|---|
| Rule description | A rejected request cannot later be approved. A new proposal is needed. |
| Rule classification | Constraint |
| Purpose | Avoid second-guessing by replay |
| Trigger condition | Decision call |
| Required preconditions | Status read |
| Enforcement component | ApprovalService |
| Expected decision or behaviour | Refuse decision on a non-pending request. |
| Failure behaviour | Refuse. |
| Required evidence | Event. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### HUM-006 — Reconciliation is human

| Field | Value |
|---|---|
| Rule description | Only a human with `recovery:reconcile` (Proposed name) may record the real outcome of an UNCERTAIN operation. It must not be the requesting agent, and the reconciliation records the evidence examined. |
| Rule classification | Authorisation |
| Purpose | Resolve uncertainty with facts |
| Trigger condition | Reconciliation call |
| Required preconditions | Operation is UNCERTAIN |
| Enforcement component | Recovery service |
| Expected decision or behaviour | Record the outcome; never re-execute. |
| Failure behaviour | Refuse. |
| Required evidence | `operation_reconciled` event. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: reconciliation exists as a service method; the permission is Proposed |

## 9. Governance suspension and failure handling

### FAIL-001 — Any governance error blocks

| Field | Value |
|---|---|
| Rule description | An error from VSL, the policy registry, the approval service, the ledger or the writer configuration is treated as a refusal. No error path ends in execution. |
| Rule classification | Prohibition |
| Purpose | Fail closed |
| Trigger condition | Any dependency error |
| Required preconditions | None |
| Enforcement component | Gateway, runner, VSL gates |
| Expected decision or behaviour | BLOCKED with `governance_error`. |
| Failure behaviour | Blocked. |
| Required evidence | Error class (not text). |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for recovery |

### FAIL-002 — Suspension stops protected execution

| Field | Value |
|---|---|
| Rule description | An open TERMINAL entry, or a locally set suspension, stops every protected execution until a human authorises the transition. An already-approved operation does not run. |
| Rule classification | Prohibition |
| Purpose | Stop on a serious signal |
| Trigger condition | Pre-execution |
| Required preconditions | Ledger readable |
| Enforcement component | Governance recorder, VSL invariant, runner |
| Expected decision or behaviour | Block. |
| Failure behaviour | Blocked. |
| Required evidence | `governance_suspended`. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### FAIL-003 — Ledger degraded blocks protected execution

| Field | Value |
|---|---|
| Rule description | If required evidence cannot be committed, the system enters ledger-degraded mode. No protected operation starts until the outbox is reconciled. Reads continue. |
| Rule classification | Prohibition |
| Purpose | Never act without evidence |
| Trigger condition | Ledger commit failure |
| Required preconditions | Outbox exists |
| Enforcement component | VerbaLedger service, Gateway |
| Expected decision or behaviour | Block new protected operations. |
| Failure behaviour | As stated. |
| Required evidence | `ledger_degraded`, `ledger_recovered`. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed (D24 §11.13.5) |

### FAIL-004 — Read-only functions continue

| Field | Value |
|---|---|
| Rule description | Investigations, Verba reads, the Explorer and status polling continue during a failure where their own dependencies still work. Each reports `unavailable` instead of guessing. |
| Rule classification | Constraint |
| Purpose | Keep safe functions available |
| Trigger condition | Any failure |
| Required preconditions | None |
| Enforcement component | Registries, API |
| Expected decision or behaviour | Serve or report `unavailable`. |
| Failure behaviour | Report. |
| Required evidence | Tool-call audit row. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for Verba (`unavailable`) |

### FAIL-005 — Unavailability is not a decision

| Field | Value |
|---|---|
| Rule description | A service outage never counts as an allow, never consumes an approval and never writes an approval, policy or authorisation record. No cached allow is used. |
| Rule classification | Prohibition |
| Purpose | Stop confusing an outage with consent |
| Trigger condition | Any outage |
| Required preconditions | None |
| Enforcement component | All enforcing components |
| Expected decision or behaviour | Report unavailable; do nothing. |
| Failure behaviour | Not applicable. |
| Required evidence | Outage event. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing in effect |

### FAIL-006 — Reconciliation barrier

| Field | Value |
|---|---|
| Rule description | After an UNCERTAIN or unrecorded outcome, no protected operation runs on the same target or idempotency key until a human reconciles it. |
| Rule classification | Prohibition |
| Purpose | No second effect on top of an unknown one |
| Trigger condition | Claim |
| Required preconditions | Open claim state |
| Enforcement component | Claim store |
| Expected decision or behaviour | Refuse. |
| Failure behaviour | `duplicate_or_unreconciled_operation`. |
| Required evidence | Claim events. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### FAIL-007 — Escalation never makes success

| Field | Value |
|---|---|
| Rule description | Verification failure and uncertain outcomes create an escalation. If the escalation cannot be recorded the state is still not success. |
| Rule classification | Constraint |
| Purpose | Always hand over to a person |
| Trigger condition | Non-success outcome |
| Required preconditions | None |
| Enforcement component | Runner |
| Expected decision or behaviour | Escalate and record. |
| Failure behaviour | `escalation_record_failed` reason added. |
| Required evidence | `recovery_escalated`. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### FAIL-008 — No fallback identity

| Field | Value |
|---|---|
| Rule description | If the WriterExecutor or its identity is unavailable, the operation is blocked. The system never falls back to `dataops_app` or `dq_reader`. |
| Rule classification | Prohibition |
| Purpose | Never trade safety for availability |
| Trigger condition | Writer unavailable |
| Required preconditions | None |
| Enforcement component | Gateway |
| Expected decision or behaviour | BLOCKED `writer_unavailable`. |
| Failure behaviour | Blocked. |
| Required evidence | Event. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

## 10. Terminal states and operation lifecycle

### LIFE-001 — Closed state model

| Field | Value |
|---|---|
| Rule description | An operation has one of the 14 states in the terminal-state document. Only the permitted transitions are allowed. |
| Rule classification | Constraint |
| Purpose | No improvised states |
| Trigger condition | Every transition |
| Required preconditions | Table loaded |
| Enforcement component | Operation state machine (Proposed), recovery store |
| Expected decision or behaviour | Reject any other transition. |
| Failure behaviour | Operation BLOCKED, event recorded. |
| Required evidence | `operation_transition`. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: today's recovery statuses map to the model (CF-05) |

### LIFE-002 — Terminal states are final

| Field | Value |
|---|---|
| Rule description | SUCCEEDED, FAILED, REJECTED, BLOCKED, EXPIRED and CANCELLED never change. UNCERTAIN changes only through reconciliation. |
| Rule classification | Constraint |
| Purpose | Stable history |
| Trigger condition | Every transition |
| Required preconditions | State read |
| Enforcement component | State machine |
| Expected decision or behaviour | Reject. |
| Failure behaviour | Event. |
| Required evidence | Rejected-transition event. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### LIFE-003 — Stopped operations never execute

| Field | Value |
|---|---|
| Rule description | REJECTED, EXPIRED, BLOCKED and CANCELLED operations cannot reach EXECUTING. |
| Rule classification | Prohibition |
| Purpose | Close the obvious holes |
| Trigger condition | Claim |
| Required preconditions | State read |
| Enforcement component | State machine, `consume` |
| Expected decision or behaviour | Refuse. |
| Failure behaviour | Refuse. |
| Required evidence | Event. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing in effect |

### LIFE-004 — Success needs verification and recorded evidence

| Field | Value |
|---|---|
| Rule description | SUCCEEDED requires a passed independent verification and the committed result and verification entries. Anything less is UNCERTAIN or FAILED. |
| Rule classification | Prohibition |
| Purpose | No unsupported success claims |
| Trigger condition | VERIFYING exit |
| Required preconditions | Verifier ran |
| Enforcement component | Runner, VerbaLedger service |
| Expected decision or behaviour | SUCCEEDED only when both hold. |
| Failure behaviour | UNCERTAIN (`unrecorded_success`) or FAILED. |
| Required evidence | `verification_result`, `operation_terminal`. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (INV-17, INV-18); unrecorded case maps to `succeeded_unrecorded` |

### LIFE-005 — UNCERTAIN is not retried

| Field | Value |
|---|---|
| Rule description | An UNCERTAIN operation is never retried by the system and never treated as success or failure by default. |
| Rule classification | Prohibition |
| Purpose | No double effects |
| Trigger condition | Any retry path |
| Required preconditions | None |
| Enforcement component | Runner, Gateway |
| Expected decision or behaviour | Refuse retry. |
| Failure behaviour | Refuse. |
| Required evidence | Event. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing |

### LIFE-006 — Every transition is recorded

| Field | Value |
|---|---|
| Rule description | Each transition records previous and new state, reason code, actor and `caused_by`. |
| Rule classification | Assurance |
| Purpose | Reconstruct history |
| Trigger condition | Every transition |
| Required preconditions | Ledger reachable |
| Enforcement component | State machine, VerbaLedger service |
| Expected decision or behaviour | A transition that cannot be recorded does not occur before execution; after execution it yields UNCERTAIN. |
| Failure behaviour | See ASSUR-004. |
| Required evidence | `operation_transition`. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial |

### LIFE-007 — Reports show the stored state

| Field | Value |
|---|---|
| Rule description | API, UI and Verba report the stored state and reason code. No component derives success from silence. |
| Rule classification | Constraint |
| Purpose | Truthful status |
| Trigger condition | Any status read |
| Required preconditions | State stored |
| Enforcement component | API, Verba toolbox, Streamlit |
| Expected decision or behaviour | Show stored state. |
| Failure behaviour | Show `unknown`. |
| Required evidence | None. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (lifecycle mapping shows exactness) |

## 11. Assurance and VerbaLedger evidence

### ASSUR-001 — Required event set

| Field | Value |
|---|---|
| Rule description | The events listed in the assurance specification are recorded for every operation through the VerbaLedger service. |
| Rule classification | Assurance |
| Purpose | Complete evidence chain |
| Trigger condition | Every lifecycle step |
| Required preconditions | Ledger reachable |
| Enforcement component | VerbaLedger service |
| Expected decision or behaviour | Write each event with required fields. |
| Failure behaviour | Before execution: BLOCKED. After execution: UNCERTAIN. |
| Required evidence | The event itself. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: existing kinds cover recovery; new kinds Proposed |

### ASSUR-002 — Correlation identifiers

| Field | Value |
|---|---|
| Rule description | Each event carries `operation_id`, `decision_id`, `request_id`, `incident_id`, `investigation_id`, `idempotency_key`, `policy_set_version` and `caused_by`. |
| Rule classification | Assurance |
| Purpose | Trace one operation end to end |
| Trigger condition | Every event |
| Required preconditions | IDs assigned |
| Enforcement component | VerbaLedger service |
| Expected decision or behaviour | Reject an event missing a required identifier. |
| Failure behaviour | As ASSUR-001. |
| Required evidence | Fields. |
| Mandatory or configurable | Mandatory |
| Existing status | Partial: `decision_id` and `caused_by` exist |

### ASSUR-003 — Only the VerbaLedger service touches immudb

| Field | Value |
|---|---|
| Rule description | No agent, MCP server, tool or frontend component connects to immudb (D24). |
| Rule classification | Prohibition |
| Purpose | One mediated access path |
| Trigger condition | Build time and runtime |
| Required preconditions | None |
| Enforcement component | Import test, network binding |
| Expected decision or behaviour | Refuse. |
| Failure behaviour | Build fails. |
| Required evidence | Test result. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### ASSUR-004 — Evidence failure fails closed

| Field | Value |
|---|---|
| Rule description | If required pre-execution evidence cannot be committed the operation is blocked. If post-execution evidence cannot be committed the operation is UNCERTAIN (`unrecorded_success` or `unrecorded_failure`) and the system is ledger-degraded. |
| Rule classification | Prohibition |
| Purpose | Do not act or claim without a record |
| Trigger condition | Any ledger write |
| Required preconditions | None |
| Enforcement component | Gateway, VerbaLedger service |
| Expected decision or behaviour | As stated. |
| Failure behaviour | As stated. |
| Required evidence | Outbox record and `ledger_degraded`. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed (D24) |

### ASSUR-005 — Verba retrieves and verifies, read-only

| Field | Value |
|---|---|
| Rule description | Verba uses permission-controlled, read-only tools to read events, trace causality, run integrity verification and semantic audit. |
| Rule classification | Assurance |
| Purpose | Independent assurance |
| Trigger condition | Verba tool call |
| Required preconditions | `ledger:read` |
| Enforcement component | Verba toolbox, Ledger API |
| Expected decision or behaviour | Return data and proof status. |
| Failure behaviour | `unavailable` on failure. |
| Required evidence | Tool-call audit row. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing (seven tools) |

### ASSUR-006 — Evidence content limits

| Field | Value |
|---|---|
| Rule description | Events carry identifiers, codes, digests and bounded text only (DATA-007). |
| Rule classification | Constraint |
| Purpose | Retention safety |
| Trigger condition | Every event |
| Required preconditions | None |
| Enforcement component | Evidence builders |
| Expected decision or behaviour | Reject. |
| Failure behaviour | As ASSUR-004. |
| Required evidence | None. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing bounding |

### ASSUR-007 — Integrity verification blocks on failure

| Field | Value |
|---|---|
| Rule description | A failed ledger integrity check (VSL chain or immudb consistency) blocks protected execution until a human resolves it. |
| Rule classification | Detection |
| Purpose | Do not act on a doubtful record |
| Trigger condition | Pre-execution and on demand |
| Required preconditions | Verifier available |
| Enforcement component | Recorder `verify_or_raise`, VerbaLedger service |
| Expected decision or behaviour | Block. |
| Failure behaviour | Blocked. |
| Required evidence | `ledger_verification_failed`. |
| Mandatory or configurable | Mandatory |
| Existing status | Existing for the JSONL chain; immudb consistency Proposed |

## 12. Policy administration and version management

### PADM-001 — Policy lifecycle

| Field | Value |
|---|---|
| Rule description | A configurable policy moves DRAFT → PROPOSED → VALIDATED → APPROVED → ACTIVE, and from ACTIVE to SUSPENDED, SUPERSEDED, ROLLED_BACK or RETIRED. No step may be skipped. |
| Rule classification | Procedure |
| Purpose | Controlled change |
| Trigger condition | Any policy change |
| Required preconditions | Registry available |
| Enforcement component | Policy registry (Proposed) |
| Expected decision or behaviour | Reject out-of-order steps. |
| Failure behaviour | Change rejected. |
| Required evidence | `policy_*` events. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed. No policy registry exists today (CF-12) |

### PADM-002 — Schema and ceiling validation

| Field | Value |
|---|---|
| Rule description | A policy must match its schema and stay within the invariant ceilings (INV-011). A policy that exceeds a ceiling is rejected at validation. |
| Rule classification | Validation |
| Purpose | A policy cannot exceed an invariant |
| Trigger condition | VALIDATED step |
| Required preconditions | Schema loaded |
| Enforcement component | Policy validator |
| Expected decision or behaviour | Reject. |
| Failure behaviour | Change rejected. |
| Required evidence | Validation result, failed constraints. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### PADM-003 — Conflict detection

| Field | Value |
|---|---|
| Rule description | Two active policies with overlapping scope and different outcomes are a conflict. A conflicting change is rejected. 'Most permissive wins' is never used, and 'most restrictive wins' is applied only as a safety net with an alarm. |
| Rule classification | Validation |
| Purpose | No ambiguity |
| Trigger condition | VALIDATED step |
| Required preconditions | Active set known |
| Enforcement component | Policy validator |
| Expected decision or behaviour | Reject on conflict. |
| Failure behaviour | Change rejected. |
| Required evidence | Conflict list. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### PADM-004 — Two-person change control

| Field | Value |
|---|---|
| Rule description | The author of a policy change cannot approve it. Approval and activation need `policy:approve` and `policy:activate`. No agent proposes, validates, approves or activates a policy (INV-012). |
| Rule classification | Authorisation |
| Purpose | Separation of duties |
| Trigger condition | APPROVED and ACTIVE steps |
| Required preconditions | Subjects compared |
| Enforcement component | Policy registry |
| Expected decision or behaviour | Refuse. |
| Failure behaviour | Change rejected. |
| Required evidence | Both subjects. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed. Role mapping is an open decision (OD-02) |

### PADM-005 — Atomic activation with a new policy set version

| Field | Value |
|---|---|
| Rule description | Activation creates a new `policy_set_version` and its digest. The activation events are committed to VerbaLedger before the version takes effect. If the commit fails the old version stays active. |
| Rule classification | Procedure |
| Purpose | Every decision names the rules in force |
| Trigger condition | ACTIVE step |
| Required preconditions | Ledger reachable |
| Enforcement component | Policy registry, VerbaLedger service |
| Expected decision or behaviour | Switch only after commit. |
| Failure behaviour | Old version stays. |
| Required evidence | `policy_activated` with digest. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### PADM-006 — Impact analysis

| Field | Value |
|---|---|
| Rule description | Before approval the registry computes an impact class for the change (RESTRICTIVE, PERMISSIVE, NEUTRAL or INCOMPARABLE) and lists affected pending operations. INCOMPARABLE is handled as PERMISSIVE. |
| Rule classification | Procedure |
| Purpose | Make the effect visible |
| Trigger condition | VALIDATED step |
| Required preconditions | Pending set readable |
| Enforcement component | Policy validator |
| Expected decision or behaviour | Attach the analysis to the change. |
| Failure behaviour | Change cannot proceed without it. |
| Required evidence | Impact class and count. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### PADM-007 — Effect on pending work

| Field | Value |
|---|---|
| Rule description | On activation of any new set version every pending approval and every authorisation not yet executed is invalidated by the version change (INV-010). RESTRICTIVE changes move them to BLOCKED immediately. PERMISSIVE and NEUTRAL changes also invalidate them and never upgrade them. A fresh proposal is evaluated under the new set. Operations already EXECUTING finish under the set recorded at their start. |
| Rule classification | Procedure |
| Purpose | No silent validity |
| Trigger condition | ACTIVE step |
| Required preconditions | Pending list |
| Enforcement component | Policy registry, Gateway, ApprovalService |
| Expected decision or behaviour | Invalidate and record each. |
| Failure behaviour | Not applicable. |
| Required evidence | `approval_invalidated_by_policy` per item. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### PADM-008 — Suspension, rollback and history

| Field | Value |
|---|---|
| Rule description | One authorised person can suspend a policy at once (restricting is quick). Rollback creates a new version that restates an earlier content. Relaxing, activating or restoring a permissive version follows the full change control. History is append-only. |
| Rule classification | Procedure |
| Purpose | Restrict fast, relax slowly |
| Trigger condition | Suspension or rollback |
| Required preconditions | `policy:suspend` or `policy:rollback` |
| Enforcement component | Policy registry |
| Expected decision or behaviour | Apply and record. |
| Failure behaviour | Not applicable. |
| Required evidence | `policy_suspended`, `policy_rolled_back`. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |

### PADM-009 — Registry unavailable or invalid

| Field | Value |
|---|---|
| Rule description | If the registry cannot be read, or the active set fails its digest or validation, protected execution is blocked. Read-only functions continue. |
| Rule classification | Prohibition |
| Purpose | No policy means no action |
| Trigger condition | Any policy read |
| Required preconditions | None |
| Enforcement component | Gateway |
| Expected decision or behaviour | Block. |
| Failure behaviour | `policy_registry_unavailable`. |
| Required evidence | Event. |
| Mandatory or configurable | Mandatory |
| Existing status | Proposed |
