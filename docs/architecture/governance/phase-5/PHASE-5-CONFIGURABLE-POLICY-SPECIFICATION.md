# Phase 5 — Configurable policy specification

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 4 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · **4. Configurable policy specification** · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The formal model for configurable policies (Workstream C, decision D25 layer 2). Policies set operating behaviour inside the boundaries of the mandatory invariants (document 3). A policy can never override an invariant. No agent can modify its own governance policies.

---

## 1. Position in the two-layer model

1. **Layer 1, invariants** are code. They are evaluated first and any failure is final.
2. **Layer 2, policies** are versioned data in a policy registry (Proposed, conflict CF-12). They are evaluated second and can only choose among outcomes the invariants allow.
3. **Deny overrides.** If any invariant or any policy yields BLOCK, the decision is BLOCK. The evaluation never searches for another rule that allows.
4. **Today.** There is no policy registry. Configuration is code constants and environment variables (`RECOVERY_AUTO_AUTHORIZE_LOW_RISK`, `RECOVERY_TARGET_ALLOWLIST`, a fixed approval time to live). Until the registry exists those remain the only configuration and Phase 5 changes none of them.

## 2. Identifiers, versions and the policy set

| Item | Format | Meaning |
|---|---|---|
| Policy id | `CPOL-nnn` | Stable. Never reused |
| Policy version | integer, starts at 1, increases by 1 | One version is immutable once VALIDATED |
| Content digest | SHA-256 of the canonical JSON (sorted keys, no spaces, ASCII) | Same canonical form as the approval digest |
| Policy set | the list of (policy id, version) that are ACTIVE together | Evaluated as one unit |
| `policy_set_version` | `PSET-nnnnnn`, increases by 1 on each activation, plus the SHA-256 of the set | Bound into every approval digest (digest v2, D16) and recorded in every decision event |

## 3. Policy schema (Proposed)

| Field | Required | Description |
|---|---|---|
| `policy_id` | yes | `CPOL-nnn` |
| `version` | yes | integer |
| `schema_version` | yes | version of this schema |
| `category` | yes | one of the categories in section 5 |
| `name` | yes | short name |
| `parameters` | yes | typed object defined per policy in section 4 |
| `scope` | yes | environment ids, action types, targets the policy covers. An empty scope is invalid |
| `ceiling_refs` | yes | the invariant ids whose ceilings apply (checked by the validator) |
| `owner` | yes | role responsible, not a person's name |
| `status` | yes | lifecycle state (section 7) |
| `rationale` | yes | why the change is made |
| `evidence_refs` | no | tests, reviews, incident ids supporting the change |
| `supersedes` | no | policy id and version it replaces |
| `created_by`, `created_at` | yes | author subject and time (server-set) |
| `decided_by`, `decided_at` | when approved | approver subject and time |
| `effective_from` | when active | time of activation (server-set) |
| `content_digest` | yes | SHA-256 of the canonical content |
| `test_refs` | yes for a PERMISSIVE change | the regression cases that show the intended outcomes |

## 4. The configurable policies

| ID | Category | Policy | Parameters and initial value | Ceiling or bound (invariant) | Owner role | Effect |
|---|---|---|---|---|---|---|
| CPOL-001 | Pipeline recovery | Permitted pipeline recovery operations | Catalogue of (action, pipeline) pairs with class and autonomy flag. Initial: `rerun_pipeline` for `order_validation` and `reporting_prep` (LOW), `order_ingestion` (HIGH), `remove_injected_condition` (HIGH). | Only registered typed actions (DQ-004, INV-006) | Governance policy owner | Adds or removes retry eligibility. A new pair is evaluated by the classifier. UNKNOWN stays refused. |
| CPOL-002 | Autonomy | Automatic execution eligibility (LOW) | `auto_authorise_low`: false at start (maps to `RECOVERY_AUTO_AUTHORIZE_LOW_RISK`). `max_automatic_per_incident_action_target`: 1. Environments: approved non-production only. | Never above LOW; never production (INV-004, INV-007); enablement needs tests and separate approval (D15) | Governance policy owner | Turning it on is a PERMISSIVE change and follows full change control. |
| CPOL-003 | Data quality | Data-quality thresholds | Per validation rule: threshold that makes a finding `issue_detected`. Initial values are those built into the existing validation rules until a policy version replaces them. Phase 5 sets no new number. | Thresholds classify findings only (DQ-003) | Data owner, approved by governance policy owner | Changes which findings are actionable. Never authorises an action. |
| CPOL-004 | Data quality | Duplicate-record thresholds | Per dataset: duplicate count or ratio that makes a finding `issue_detected`. No initial number set here. | As CPOL-003 | Data owner | As CPOL-003. |
| CPOL-005 | Data quality | Data-freshness thresholds | Per dataset: maximum age before a finding is `issue_detected`. No initial number set here. | As CPOL-003 | Data owner | As CPOL-003. |
| CPOL-006 | Database updates | Permitted database-update operations | List of allow-list entries (scope tuple of ENV-004). Initial: empty. Each entry names environment, server, database, schema, table, columns, operation kinds, key columns, `reversible`, `idempotent`. | `WRITE_TARGET_ALLOWLIST` empty at start (D12). One governance decision per entry (D26). Non-production environment class required (INV-004) | Governance policy owner, with the data owner's recommendation | Adding an entry is PERMISSIVE. It does not grant any SQL permission (INV-022). |
| CPOL-007 | Approval | Risk-specific approval requirements | Per class: approvals required and approver permission. Initial: LOW (when not autonomous) one approver with the action's permission; MODERATE one; HIGH one; CRITICAL and UNKNOWN none (refused). Permission for `apply_database_update` fixed to `recovery_admin` by D17. | Human approval for HIGH and MODERATE-by-default is fixed (INV-007). D17 mapping not configurable | Governance policy owner | A second approver may be required for a class (a RESTRICTIVE change). |
| CPOL-008 | Bounds | Maximum record update limits | `moderate_max_keys`: 5. `hard_cap_keys`: 25. | `hard_cap_keys` ≤ 25 (INV-020, D21). `moderate_max_keys` ≤ `hard_cap_keys` | Governance policy owner | Lowering is RESTRICTIVE. |
| CPOL-009 | Approval | Approval expiry duration | `approval_ttl`: 30 minutes. | 0 < ttl ≤ 24 hours (INV-009) | Governance policy owner | Shorter is RESTRICTIVE. |
| CPOL-010 | Environment | Permitted non-production databases and tables | Environment registry: environment id → class → server and database names. Initial writer targets: none. | Only `non_production_approved` is writable (INV-004). Ecommerce and protected stores excluded (INV-026) | Governance policy owner | Adding a database is PERMISSIVE. |
| CPOL-011 | Autonomy | MODERATE auto-permitted rules | List of rule ids marked `auto_permitted`. Initial: empty. | Needs an explicit approved rule (D20). Never above MODERATE | Governance policy owner | Any addition is PERMISSIVE. |
| CPOL-012 | Bounds | Execution budget and lock timeout | `execution_budget_seconds`: 30. `lock_timeout_seconds`: 5. | ≤ 30 and ≤ 5 (INV-020) | Governance policy owner | Lower is RESTRICTIVE. |
| CPOL-013 | Evidence | Evidence freshness window | `max_age_minutes`: 60. `max_future_seconds`: 60 (evidence-policy-v1). | Not above the existing 60 minutes and 60 seconds without a new decision | Governance policy owner | Shorter is RESTRICTIVE. |
| CPOL-014 | Concurrency | Concurrency limits | `max_in_flight_per_target`: 1. `max_automatic_per_incident`: 1. | `max_in_flight_per_target` = 1 in the initial release (EXEC-010) | Governance policy owner | Lower is RESTRICTIVE. |
| CPOL-015 | Ledger | Ledger commit timeout and retry | Commit timeout and read-your-write retry count. Initial values are not set by Phase 5 (open item F13). | Failure always fails closed (INV-015, INV-014). Values cannot permit execution without a committed record | Platform owner | Only timing changes. |
| CPOL-016 | Reconciliation | Reconciliation requirements | Which permission may reconcile an UNCERTAIN operation and what evidence is required. Initial: a human with the reconcile permission; evidence of the examination recorded. | Human only (HUM-006). Never the agent | Governance policy owner | Stricter requirements are RESTRICTIVE. |

16 configurable policies are specified. Phase 5 sets **no** initial number for CPOL-003, CPOL-004, CPOL-005 or CPOL-015 (open decision OD-03). The existing built-in values stay until a policy version replaces them. The write allow-list (CPOL-006) and the MODERATE auto-permitted list (CPOL-011) start **empty**.

## 5. Categories and ownership

| Category | Owner role (not a person) | Who may propose |
|---|---|---|
| Pipeline recovery, Autonomy, Database updates, Environment, Bounds, Concurrency, Reconciliation | Governance policy owner | A person with `policy:propose` |
| Data quality | Data owner, approved by the governance policy owner | A person with `policy:propose` |
| Approval, Evidence | Governance policy owner | A person with `policy:propose` |
| Ledger | Platform owner | A person with `policy:propose` |

The permission names are Proposed. Which roles hold them is an open decision (OD-02). **No agent principal holds any `policy:*` permission** (AUTH-004, INV-012).

## 6. Evaluation

Inputs are the validated typed operation, the target's allow-list entry, the target's environment class, the risk class and rule id, the active policy set and the invariant results. The output is exactly one of:

| Outcome | Meaning |
|---|---|
| `BLOCK` | Refuse. Includes CRITICAL, UNKNOWN, an invariant failure, a bound exceeded |
| `REQUIRE_APPROVAL` | A person must decide. Carries the approver permission and the number of approvers |
| `ALLOW_AUTONOMOUS` | Policy authorisation is permitted. Only for LOW, or MODERATE with an `auto_permitted` rule |

The evaluator is deterministic: the same inputs and the same policy set always give the same output. It records the outcome, the policy ids and versions it used, and the reason codes (event `policy_evaluated`). It reads no model text.

## 7. Policy lifecycle

States: `DRAFT` → `PROPOSED` → `VALIDATED` → `APPROVED` → `ACTIVE`. From `ACTIVE`: `SUSPENDED`, `SUPERSEDED`, `ROLLED_BACK` or `RETIRED`. A rejected change ends in `REJECTED`.

| Step | Who | What must hold | Evidence |
|---|---|---|---|
| Propose | A person with `policy:propose` | Schema valid, rationale present | `policy_proposed` |
| Validate | The registry (code) | Schema, ceilings (PADM-002), conflicts (PADM-003), impact analysis (PADM-006), regression suite passes | `policy_validated` with impact class |
| Approve | A person with `policy:approve` who is not the author (PADM-004) | The validation result is attached | `policy_decided` |
| Activate | A person with `policy:activate` | The ledger commit of the activation succeeds first (PADM-005) | `policy_activated` with the new set version and digest |
| Suspend | One person with `policy:suspend` | None beyond authentication. Restricting is quick | `policy_suspended_or_rolled_back` |
| Roll back | A person with `policy:rollback` | Creates a **new** version with earlier content. Relaxing content follows full change control | `policy_suspended_or_rolled_back` |
| Retire | As approve and activate | No pending work depends on it | `policy_activated` |

Rules: restricting is quick and relaxing is slow. History is append-only and never edited. An agent cannot take any step (INV-012). A change that fails validation never reaches approval.

## 8. Validation

1. **Schema:** required fields present and typed; unknown fields rejected.
2. **Ceilings:** every value compared with the invariant ceilings in document 3. A value above a ceiling is rejected (INV-011).
3. **Conflict detection:** two active policies with overlapping scope and different outcomes are a conflict and the change is rejected. The evaluator's deny-overrides rule exists as a safety net and raises an alarm when it ever resolves a conflict.
4. **Referential checks:** every rule id, action type and environment id named by the policy exists.
5. **Regression suite:** the golden cases (every row of document 5 and every worked example of document 6) are evaluated under the new set. The expected outcomes are part of the change.
6. **Impact analysis:** see section 9.

## 9. Impact classes and the effect on pending work

The registry evaluates the golden cases and every pending operation under the old and the new set. Outcomes are ordered from most restrictive to least: `BLOCK` < `REQUIRE_APPROVAL` with more approvers < `REQUIRE_APPROVAL` < `ALLOW_AUTONOMOUS`. Numeric bounds are compared directly (a lower bound is more restrictive).

| Impact class | Definition |
|---|---|
| RESTRICTIVE | No case becomes less restrictive and at least one becomes more restrictive |
| PERMISSIVE | At least one case becomes less restrictive or a bound is raised, and none is more restrictive |
| NEUTRAL | No outcome and no bound changes |
| INCOMPARABLE | Some cases get stricter and others looser. Handled as PERMISSIVE |

**Approvals must not silently stay valid.** The approval digest carries the policy set version (INV-010). Activating any new set version therefore changes the version every pending item was bound to. The rule is the same for all classes: nothing is carried over. The difference is the speed and the safeguards.

| Item at activation | RESTRICTIVE change | PERMISSIVE, INCOMPARABLE or NEUTRAL change |
|---|---|---|
| `PENDING_APPROVAL` | Moves to `BLOCKED` at once with reason `policy_restricted`. The decision screen shows it as withdrawn | Moves to `BLOCKED` with reason `policy_changed`. Never upgraded to a looser path |
| `AUTHORISED` or `APPROVED`, not yet claimed | `BLOCKED` at once | `BLOCKED` at revalidation (INV-010) |
| `EXECUTING` | Continues. It runs under the set recorded at its start. The result is flagged `policy_set_changed_during_execution` for review. A SUSPENSION (FAIL-002) is the tool to stop new work | As RESTRICTIVE |
| `VERIFYING` | Continues | Continues |
| `UNCERTAIN` | Unchanged. Reconciliation rules apply | Unchanged |
| New proposal | Evaluated under the new set | Evaluated under the new set |
| Terminal states | Unchanged. History is never rewritten | Unchanged |

A restriction that cannot be evaluated (registry unavailable) is treated as a block (PADM-009). Re-use of a prior approval after a permissive change is not designed (OD-09). A fresh proposal and approval are required.

**Changes that alter permissions or execution conditions** (an allow-list entry added, a key cap raised, an environment added, a TTL lengthened, an `auto_permitted` rule added, autonomy turned on) are PERMISSIVE by definition. They additionally require `test_refs` and the full change control. **Changes that only tighten** (a lower cap, a shorter TTL, a removed entry, a second approver) may be suspended or rolled back by one authorised person at once.

## 10. Policy change evidence

Every step in section 7 writes an event to VerbaLedger through the VerbaLedger service (events EV-26 to EV-31 in document 8) with the policy id, version, content digest, subjects, impact class and the set version before and after. The registry refuses to activate when the commit fails (PADM-005). The event lists the pending operations that were invalidated (`approval_invalidated_by_policy`, EV-13).

## 11. Policy history

Every version of every policy is kept, with its status transitions. A version is never edited or deleted. The ledger holds the digest of every version, so the registry content can be checked against the ledger. A rollback is a new version. Retention follows the VerbaLedger rules (retention class 3, Phase 4 §11.11).

## 12. Interaction with the existing configuration

| Today | Phase 5 target | Transition |
|---|---|---|
| `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` | CPOL-002 | The environment variable stays the only control until the registry exists (D15, D14) |
| `RECOVERY_TARGET_ALLOWLIST` | CPOL-010 for the existing path | Unchanged (ENV-007) |
| `WRITE_TARGET_ALLOWLIST` (not implemented) | CPOL-006 | Empty (D12, D26) |
| Fixed TTL 30 minutes, maximum 24 hours | CPOL-009 | Same values |
| `evidence-policy-v1` | CPOL-013 | Same values |
