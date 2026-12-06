# Phase 6 — Identity and permission model

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 2 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · **2. Identity and permission model** · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** Workstream 6.2. The identity and permission model for proposing, approving, cancelling, executing and reconciling operations. Separation of duties is a server-side rule. The existing development authentication model is documented with its limits. No identity provider is chosen and no authentication setting changes.

---

## 1. Principals

| Kind | Prefix | Examples | Can propose | Can approve | Can execute | Notes |
|---|---|---|---|---|---|---|
| Human user | none | a named operator, approver or administrator | Through the API with `recovery:request` (existing) or `operation:propose` (Proposed) | Only with the action's approve permission | No | Credential verified by the authenticator (V-17) |
| DataOps Agent | `agent:` | `agent:dataops` | Yes, typed proposals only | **Never** | No | Holds no SQL credential. Acts for a user session when there is one |
| Verba Agent | `agent:` | `agent:verba` | No | **Never** | No | Read-only tools only (INV-003) |
| Policy principal | `policy:` | `policy:risk-policy-v1` (existing) | No | LOW only, under policy | No | A person can never present as it (V-06) |
| Gateway | `service:` | `service:gateway` | Creates records | No | Delegates only | Holds the approval signing key and the grant key |
| WriterExecutor | `service:` | `service:writer` | No | No | Yes, on a sealed grant only | Own Windows service identity (D11) |
| Verifier | `service:` | `service:verifier` | No | No | No (read-only) | Own read-only SQL identity (D13) |

## 2. Identity rules

| ID | Rule | Source | Existing or proposed |
|---|---|---|---|
| ID-01 | Identity comes from a verified credential only. No header, body field, query parameter, tool argument or model output names or changes a subject | AUTH-001 | Existing for approvals and the API (V-17). The Gateway applies it to every operation route |
| ID-02 | Four principal kinds with reserved prefixes: human (no prefix), `agent:<id>`, `policy:<version>`, `service:<name>`. A human credential can never carry a reserved prefix. The authenticator refuses to issue one and `ApprovalService` refuses to accept one | AUTH-003, INV-025 | `policy:` refusal exists (V-06). `agent:` and `service:` are Proposed |
| ID-03 | The requester recorded on an operation is the authenticated principal that created it, taken by the server. The agent's own claim of who asked is ignored | INV-012 | Today `requested_by` is a free string with default `"agent"` (V-07). Proposed fix |
| ID-04 | If a person instructed the agent in chat, the server also records `on_behalf_of`, the authenticated subject of that chat session. Both are bound in digest v2 | INV-012, HUM-001 | Proposed. Open question OD6-02 asks whether to count this person as a requester |
| ID-05 | **Requester-is-not-approver:** the approver's subject must differ from `requested_by` and from `on_behalf_of`. Compared as normalised, case-folded subject strings after authentication. Enforced inside `ApprovalService._decide` before any state change. A failure is recorded as `approval_attempt_refused` with code `requester_cannot_approve` | D22, HUM-001 | **Missing today** (V-06). Proposed, CF6-01 |
| ID-06 | An agent principal can never approve, reject, cancel another's request, claim, consume or reconcile. The permission tables give `agent:` principals only `operation:propose` and `operation:read` on their own proposals | HUM-002, AUTH-004 | Proposed |
| ID-07 | The approver must currently hold `recovery:approve:<action>` (for database updates `recovery:approve:apply_database_update`, held by `recovery_admin` only, D17). The permission is checked at decision, again at claim and again at consume | AUTH-002, D17 | Decision check exists. Re-checks at use exist in `check()` (V-08). Database action permission is Proposed |
| ID-08 | A separate HTTP permission (`approval:decide`) only opens the route. It grants no approval ability by itself | AUTH-002 | Existing (V-18) |
| ID-09 | The roles for new permissions are not assigned in this phase. They are open decision OD-02 from Phase 5 and OD6-03 here | PADM-004 | Unresolved |
| ID-10 | A subject whose roles are revoked after approving makes the approval unusable at the next check (`approver_no_longer_permitted`). The Gateway turns it into `BLOCKED` | INV-010 | Existing check (V-08). Gateway handling Proposed |
| ID-11 | A failed authentication never changes approval state. It may write a refused-attempt event. It never reveals whether the request exists beyond what the existing `not_found` code does | INV-014 | Existing (V-06) |
| ID-12 | An expired session or revoked token mid-decision fails the call with 401. The decision is not recorded. The caller re-authenticates and decides again. The page shows the current state | INV-014 | Proposed UI behaviour |
| ID-13 | The policy principal (`policy:<version>`) can authorise only LOW operations, only when policy allows, and never a MODERATE, HIGH, CRITICAL or UNKNOWN operation. It cannot be requested by a person | RISK-007, AUTH-003 | Existing for LOW recovery (V-23) |
| ID-14 | Service principals (`service:gateway`, `service:writer`, `service:verifier`) are workload identities. They carry no approval permission. The writer's SQL login is a separate Windows service identity, different from `dq_reader`, `dataops_app` and administrators | ENV-008, D11 | Proposed. Feasibility F6-02 open |

## 3. Permission model

Existing permissions are shown as such. New ones are Proposed. **No role assignment is made for a new permission** except where an approved decision already fixes it (D17).

| Permission | Purpose | Held today by | Proposed holder | Evidence or source |
|---|---|---|---|---|
| `recovery:approve:rerun_pipeline` | Approve a pipeline re-run | `recovery_approver`, `recovery_admin` | Unchanged | V-18 |
| `recovery:approve:remove_injected_condition` | Approve removing an injected condition | `recovery_admin` | Unchanged | V-18 |
| `recovery:approve:apply_database_update` | Approve a typed database update | Does not exist | `recovery_admin` only (D17) | D17 |
| `approval:read`, `approval:decide` | HTTP read and decide-route access | approver roles (decide). Read roles (read) | Unchanged | V-15, V-18 |
| `approval:list` | See the approval queue | Does not exist | Approver roles and read roles (OD6-05) | New |
| `approval:cancel` | Cancel a request | Does not exist | Requester (own) and approver roles | New |
| `operation:propose` | Create an operation proposal | Does not exist | `agent:dataops` service principal. Human roles only if OD6-04 is approved | New |
| `operation:read` | Read operation, execution, verification and evidence summaries | Does not exist | Read roles. Verba read-only tools | New |
| `recovery:reconcile` | Resolve an UNCERTAIN operation | Does not exist (service method requires the approve permission, V-11) | **Unassigned** (OD-02, OD6-03). Must not be the requester | P5-08 |
| `governance:re_enable` | Re-enable after suspension | `governance_authority` (no API permission) | Unchanged. Not exposed over HTTP | V-18 |
| `ledger:read` | Read VerbaLedger Explorer API | read roles, approver roles | Unchanged | V-15, V-18 |

## 4. Separation of duties

| Duty pair | Rule | Enforced by | Status |
|---|---|---|---|
| Requester and approver | Different subjects (ID-05) | `ApprovalService._decide` | Proposed (missing today, V-06) |
| Agent and approver | An agent can never approve (ID-06) | Permission tables plus prefix refusal | Proposed |
| Approver and executor | The approver has no executor access. The executor has no approval access | Process and credential separation | Proposed (D10) |
| Executor and verifier | Different processes, different SQL identities, different connection paths | Design (D13) | Proposed. The existing recovery path verifies on the same object (V-14), documented as D14 |
| Policy author and policy approver | Different subjects (PADM-004) | Policy registry | Proposed (Phase 5) |
| Requester and reconciler | Recommended different (OD6-06) | `reconcile` check | Proposed, owner decision needed |
| Reconciler and approver of the original | No rule. Reconciliation is not approval | n/a | Stated for clarity |

## 5. Server-side enforcement of requester-is-not-approver

The check is in the backend and runs for **every** path that can approve:

1. `ApprovalService._decide` (human approve or reject).
2. `ApprovalService.authorise_by_policy` (the requester is a person or an agent, the approver is `policy:`; allowed for LOW only because the principal is a policy, not a person).
3. The `check()` and `consume()` re-validation recomputes the comparison from stored `requested_by`, `on_behalf_of` and `decided_by`. A mismatch yields `invalid` with `requester_is_approver`. This covers an approval written by a bug, a migration or direct database editing.

The interface may hide the approve control for the requester. If it does, that is a courtesy only. The API test suite (document 9, TA-09) calls the route directly with the requester's own token and requires 403 `approval_denied` with reason `requester_cannot_approve`.

**Edge cases**

* Case and whitespace differences between subjects are compared after the authenticator's normalisation (the existing subject pattern allows letters, digits and `_.@-`, V-17). Two distinct spellings that the authenticator treats as different identities are different people.
* Two credentials for one person are the same subject only if the authenticator says so. A single human with two accounts is an organisational control, not a software one, and is listed as a residual risk in document 11.
* A delegated chat session where the person instructs the agent: `on_behalf_of` is the session's authenticated subject (ID-04).

## 6. The existing development authentication model and its limits

**Existing (V-17).** `APPROVAL_AUTH_MODE=disabled` denies everything. `dev_static` reads a JSON list of tokens (stored as digests), their subjects and roles from `APPROVAL_DEV_CREDENTIALS`. It refuses to start when `APP_ENV=production`. Tokens must be at least 24 characters. Roles are re-read on each use (`current_roles`), so a role change takes effect without a new token.

| Limit | Consequence | Phase 6 stance |
|---|---|---|
| Bearer tokens in an environment variable | Anyone who can read the process environment or the file holds every approver's token | Acceptable for development only (D19) |
| No expiry, rotation or revocation list | A leaked token works until the configuration is edited and the service restarted | Production authentication is a prerequisite (D19, AUTH-005) |
| No second factor, session, device or origin check | No protection against replay of a captured token | Out of scope. Documented |
| No user lifecycle | Joiner, mover and leaver cannot be managed | Out of scope |
| Roles are static in configuration | Revocation means a restart | The existing per-use role re-read is kept (ID-10) |
| Single authenticator for all routes | No separate trust level for approval | The approval route already relays the caller's own token to `ApprovalService` (V-15) |
| The dashboard collects an approver token in a form field | The token passes through the browser session once | Existing (V-26). A production design replaces it with a verified login |

**No production enablement is possible** until production authentication and authorisation exist (D19, INV-025). Phase 6 does not choose an identity provider and does not change the authentication configuration.

## 7. Failure behaviour

| Condition | Result | State change | Evidence |
|---|---|---|---|
| No or invalid credential | 401 `unauthenticated` | None | Refused attempt event if the request exists |
| Valid credential without route permission | 403 `forbidden` | None | None (route level) |
| Valid credential without the action permission | 403 `approval_denied` reason `not_permitted` | None | `approval_attempt_refused` |
| Requester equals approver | 403 `approval_denied` reason `requester_cannot_approve` | None | `approval_attempt_refused` |
| Approver's permission revoked after decision | Operation `BLOCKED` at claim, reason `approver_no_longer_permitted` | `APPROVED → BLOCKED` | EV-13 or EV-14 |
| Authenticator unavailable | 503, no decision | None | None possible. Reported as unavailable (FAIL-005) |
| Token expires mid-form | 401 on submit. Nothing recorded | None | None |

## 8. Requirements for later phases

* Implement ID-02, ID-03, ID-04, ID-05 and ID-06 in `ApprovalService` and the authenticator, with new tests only (document 9).
* Production authentication and authorisation (D19, F6-01).
* Role assignment for the permissions in §3 (OD6-03).
