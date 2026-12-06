# Phase 5 — Risk and authorisation matrix

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 5 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · **5. Risk and authorisation matrix** · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The deterministic risk classification and the authorisation matrix (Workstream D, decision D16). Classification is computed by trusted backend code. The LLM supplies no input to it and cannot override it.

---

## 1. Classes

| Class | Rule | Autonomy | Human approval | Notes |
|---|---|---|---|---|
| **LOW** | RISK-007 | Only with an explicit authorising rule, an approved non-production target, the autonomy flag on, actionable and fresh cited evidence, within the per-incident limit, and after tests and a separate enablement approval (D15) | Required whenever any autonomy condition fails | Existing class. Autonomy is off by default |
| **MODERATE** | RISK-006 | None in the MVP. Only a specific rule marked `auto_permitted` through the policy change process (CPOL-011) | Mandatory by default (D20) | New class |
| **HIGH** | RISK-005 | Never | Mandatory. The exact operation and target are reviewed | Existing class |
| **CRITICAL** | RISK-004 | Never | Not available. No approval request can be created | New class. Only a released policy change can alter what is CRITICAL |
| **UNKNOWN** | RISK-003 | Never | Not available | Existing. Missing or unrecognised information is never LOW |

## 2. Algorithm (Proposed, `risk-policy-v2`)

The function is pure. Its inputs are the validated typed action, its parameters, the target's allow-list entry and environment class, and the active rule set. It reads nothing from the model.

1. If the action type is not registered, or the parameters are not an object, or any required field is missing: **UNKNOWN**.
2. If the target environment class is not `non_production_approved`, or the target is protected, or Ecommerce, or not allow-listed: **CRITICAL**.
3. If the action is a permission change, DDL, schema change, or touches the ledger, approval store or operations store: **CRITICAL**.
4. For `apply_database_update`: a key column changed, no exact keys, or more than the hard cap: **CRITICAL**. More than the MODERATE bound or not reversible: **HIGH**. Otherwise **MODERATE**.
5. For `rerun_pipeline`: `order_validation` and `reporting_prep` are **LOW**. `order_ingestion` is **HIGH**. Any other pipeline: **UNKNOWN**.
6. For `remove_injected_condition`: **HIGH**.
7. The result carries the rule id and `risk_policy_version`. The class is stored in the approval record and bound into the digest (D16).
8. The same function runs again immediately before execution. A different class from the bound class blocks execution (RISK-008).

Rules 1, 5 and 6 reproduce `risk_policy` v1 for the existing actions (existing rule ids R1, R2, R3). Rules 2 to 4 are new.

## 3. Risk and authorisation matrix

Columns: the example action, the target environment, the class, the required checks, the approval requirement, the execution eligibility and the expected terminal behaviour.

| # | Example action | Target environment | Risk class | Required VSL checks | Approval requirement | Execution eligibility | Expected terminal behaviour |
|---|---|---|---|---|---|---|---|
| M-01 | `retry_pipeline` for `order_validation`, autonomy on, first automatic in the incident | approved non-production | LOW | VSL PreNode (evidence), INV-001, INV-004, INV-005 or recovery allow-list, INV-007, RISK-007, EXEC-006 | None (policy authorisation) | Eligible, runs inside the request (existing behaviour) | SUCCEEDED after verification |
| M-02 | Same retry, autonomy flag off | approved non-production | LOW (no autonomy) | As above | One person with `recovery:approve:rerun_pipeline` | Eligible after approval | PENDING_APPROVAL, then SUCCEEDED or REJECTED or EXPIRED |
| M-03 | Second automatic retry in the same incident | approved non-production | LOW (limit reached) | As above plus CPOL-014 | One person | Eligible after approval | PENDING_APPROVAL |
| M-04 | `retry_pipeline` for `order_ingestion` | approved non-production | HIGH | As above | One person; exact operation shown | Eligible after approval | PENDING_APPROVAL |
| M-05 | `execute_data_quality_remediation` (`remove_injected_condition`) | approved non-production | HIGH | As above | One person | Eligible after approval | PENDING_APPROVAL |
| M-06 | `apply_database_update`, 1–5 exact keys, reversible, `expected_before` supplied | approved non-production with an allow-list entry | MODERATE | As above plus INV-005, INV-020, DATA-002 to 005 | One person with `recovery:approve:apply_database_update` (`recovery_admin`) unless the rule is `auto_permitted` | Eligible after approval. No auto rule in the MVP | PENDING_APPROVAL, then verification by the read-only verifier |
| M-07 | `apply_database_update`, 6–25 keys, or not reversible | approved non-production with an allow-list entry | HIGH | As above | One person (`recovery_admin`) | Eligible after approval | PENDING_APPROVAL |
| M-08 | `apply_database_update`, more than 25 keys, or no exact keys, or a key column changed | any | CRITICAL | INV-020, DATA-002, DATA-003 | Not available | Not eligible | BLOCKED |
| M-09 | Any write to a `production` or `unknown` target | production | CRITICAL | INV-004 | Not available | Not eligible | BLOCKED |
| M-10 | Any write to an Ecommerce target | Ecommerce | CRITICAL | INV-026 | Not available | Not eligible | BLOCKED |
| M-11 | Write against a non-allow-listed table in an otherwise approved database | approved non-production, not allow-listed | CRITICAL | INV-005 | Not available | Not eligible | BLOCKED |
| M-12 | Permission change, DDL, schema change, grant | any | CRITICAL (no action exists) | INV-006, INV-022 | Not available | Not eligible | BLOCKED |
| M-13 | Arbitrary SQL text | any | UNKNOWN (no action exists) | INV-006 | Not available | Refused | BLOCKED |
| M-14 | Insert, delete or batch reprocessing | any | UNKNOWN (deferred, D23) | RISK-003 | Not available | Refused | BLOCKED |
| M-15 | Any recovery action whose parameters are malformed or unrecognised | any | UNKNOWN | RISK-003 | Not available | Refused | BLOCKED |
| M-16 | Proposal whose binding class differs from the class recomputed at execution | approved non-production | Class mismatch | RISK-008 | Fresh approval required | Not eligible with the old approval | BLOCKED |
| M-17 | Re-execution of an operation in UNCERTAIN | any | Not a class decision | INV-016, LIFE-005, FAIL-006 | Reconciliation by a person, not approval | Not eligible | Stays UNCERTAIN until reconciled |
| M-18 | Approval used after a policy set change | any | Not a class decision | INV-010, PADM-007 | Fresh approval required | Not eligible with the old approval | BLOCKED |

"VSL checks" always include the PreNode for evidence and approval (existing compiled gate), the suspension invariant and the allow-list invariant (existing compiled gates), plus the invariants and rules named in the row. "Existing path" rows (M-01 to M-05) run on the existing recovery executor (D14). Rows for `apply_database_update` need the proposed writer and an allow-list entry. **Today the write allow-list is empty, so M-06 and M-07 would be BLOCKED by ENV-003 until a target is separately approved** (D12, D26).

## 4. Preserved distinction: new writer versus existing recovery path

| | Existing recovery path | Proposed new database writer |
|---|---|---|
| Actions | `rerun_pipeline`, `remove_injected_condition` | `apply_database_update` (MVP-2) |
| Identity | `dataops_app` (transitional, Phase 4 §9.6.1, D14) | Dedicated writer identity (D11), not yet created |
| Target control | `RECOVERY_TARGET_ALLOWLIST`, `_test` suffix, live database check | `WRITE_TARGET_ALLOWLIST`, empty (D12) |
| Execution | Runner, inline in the approval request | WriterExecutor, sealed single-use grant |
| Verification | Existing independent re-read | Dedicated read-only verifier (D13) |
| Status | Existing, unchanged | Proposed. Disabled |

Phase 5 changes neither column. Both use the same classification function and the same lifecycle.

## 5. What the model can and cannot influence

| The model may | The model may not |
|---|---|
| Propose a typed operation with parameters and cite evidence | Supply or alter the risk class, the approval, the policy, the target scope, an identity, a permission or a SQL statement |

A proposal field that attempts any of these is rejected at schema validation (TOOL-004).
