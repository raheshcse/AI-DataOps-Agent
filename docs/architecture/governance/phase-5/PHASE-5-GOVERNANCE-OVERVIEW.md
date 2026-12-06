# Phase 5 — Governance overview

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 1 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** **1. Governance overview** · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · [10. Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The entry point to the Phase 5 specification of the VSL governance framework and policy specification. It states the model, the approved decisions it implements (D25 and D26), the preserved earlier decisions (D10 to D24), how components relate, and where each question of the assignment is answered.

---

## 1. Summary

The platform lets a DataOps Agent investigate, propose and (inside tight limits) perform operations on approved non-production data, with an independent Verba Agent for assurance. Governance is split into two layers (D25):

1. **Mandatory invariants** (document 3). Permanent safety boundaries enforced by trusted backend code. They cannot be disabled, weakened or overridden by policy.
2. **Configurable policies** (document 4). Versioned operating rules, changed only through a controlled, two-person process, always inside the invariant ceilings.

Autonomous execution is limited to explicitly approved non-production environments (D26). Production writes are prohibited. The initial `WRITE_TARGET_ALLOWLIST` stays empty. VSL authorisation never grants SQL Server permissions.

**This is a design.** No code, configuration, database, identity, permission or dependency was changed, and immudb is not installed, configured or operational.

## 2. What was inspected

| Source | Used for |
|---|---|
| `docs/architecture/PHASE-3-AGENT-ARCHITECTURE.md` and `PHASE-4-MCP-TOOL-ARCHITECTURE.md` (D1 to D24, §9 write architecture, §11.13 VerbaLedger) | Approved decisions and constraints |
| `docs/governance-catalogue.md`, `governance-architecture.md`, `governance-evidence-policy.md`, `vsl-governance.md` | Existing PreNodes PN-01 to PN-08, invariants INV-01 to INV-22, evidence-policy-v1, ledger notes |
| `app/recovery/` (`actions`, `approvals`, `risk_policy`, `runner`, `workflow`, `lifecycle`, `auth`) | Digest, seal, expiry, single use, claim, risk rules R1 to R3, logical states, permissions |
| `app/governance/` (`ledger`, `ledger_view`, `gates`, `policy`, `vsl_compat`) | Gates, recorder, ledger reads and verification |
| `app/services/` (`container`, `recoveries`), `app/api/v1/routes/ledger.py`, `dashboard/ledger_*` | Writers and readers of the ledger, inline approval execution |
| `README.md` §14, `.env.example`, `docker-compose.yml` | Roadmap text, configuration, deployment facts |

VSL Core (`super-semantics-vsl` 0.4.0) is not installed in the inspected environment, so its internals were not read. Statements about it come from the repository's own documentation and tests.

## 3. Where each assignment question is answered

| # | Question | Answer in |
|---|---|---|
| 1 | What actions may the agents perform? | Document 5 §3 (matrix), document 2 (TOOL, DQ) |
| 2 | Under what conditions? | Document 2, document 3, document 6 |
| 3 | Which actions require human approval? | Document 5 §1 and §3 |
| 4 | Which actions are always blocked? | Document 5 (CRITICAL and UNKNOWN), document 3 (INV-004 to INV-006) |
| 5 | How are mandatory invariants enforced? | Document 3 |
| 6 | How are configurable policies managed? | Document 4 |
| 7 | How does VSL interact with LangGraph, MCP, the backend and SQL Server? | §5 below, document 10 |
| 8 | How are approvals bound to exact operations? | Document 6 §3, document 2 (EXEC-002 to EXEC-006) |
| 9 | How are outcomes verified? | Document 6 step 17, INV-017, document 7 |
| 10 | How is every governance decision recorded and assured? | Document 8 |
| 11 | What happens when services fail? | Document 9 |

## 4. Approved decisions incorporated

| Decision | How Phase 5 applies it |
|---|---|
| **D25** two-layer model | Documents 3 and 4. 27 invariants, 16 configurable policies. INV-011 makes it impossible for a policy to override an invariant |
| **D26** approved non-production scope only | INV-004, INV-005, INV-022, INV-026, ENV-001 to ENV-009. Production writes prohibited. `WRITE_TARGET_ALLOWLIST` empty. Scope tuple on every axis. SQL permissions independent. Writer identity separate from `dq_reader`, `dataops_app` and administrators. No Ecommerce write. Any expansion is a new decision |
| D10 to D24 | Preserved unchanged. Document 11 lists each and where it is applied |

Nothing in Phase 5 authorises configuring, granting or enabling a database permission.

## 5. Components and roles

| Component | Status | Decides | Enforces | Executes | Verifies independently | Persists evidence |
|---|---|---|---|---|---|---|
| DataOps Agent (LangGraph) | Existing agent, Proposed registry | Proposes only | No | No | No | No |
| Verba Agent (LangGraph, in-process toolbox) | Existing toolbox, 7 read-only tools | No | No | No | Reads and verifies evidence for people | No |
| MCP read registries | Existing (19 tools) | No | `ToolPolicy` | Reads only | No | Tool-call audit rows |
| `dataops-writer` MCP server | Proposed, disabled | No | Schema only | No | No | No |
| Governance Gateway | Proposed | No | Yes (validation, token, revalidation, claim) | No | No | Writes events through the ledger service |
| Risk classifier | Existing v1, v2 Proposed | **Class** | No | No | No | Class in the event |
| Policy registry and evaluator | Proposed | **BLOCK, REQUIRE_APPROVAL or ALLOW_AUTONOMOUS** | No (Gateway enforces) | No | No | Policy history events |
| VSL gates (`GovernedActionService`) | Existing, partly compiled | **Authorisation** | Yes (PreNode, invariants) | No | No | Gate decision records |
| ApprovalService | Existing | Records the human decision | Yes (binding, seal, expiry, single use, separation) | No | No | Approval store and ledger entries |
| A human approver | Existing process | **Approval or rejection** | No | No | No | Identity in the record |
| Recovery runner | Existing | No | Yes (revalidation, claim) | **Existing actions** | Calls the verifier | Attempt, result, escalation |
| WriterExecutor | Proposed, disabled | No | Yes (sealed grant, transaction rules) | **New actions** | No | Result to the Gateway |
| Read-only verifier | Proposed (D13) | No | No | No | **Yes, for new writes** | Result to the Gateway |
| OperationsStore (SQLite) | Existing | No | No | No | No | Workflow state, approvals, outbox |
| SQL Server | Existing | No | **Grants** | Hosts the effect | No | Business data |
| VerbaLedger service and immudb | JSONL today, immudb Proposed (D24) | No | Append-only, integrity | No | Verifies its own integrity | **All governance evidence** |
| Streamlit frontend | Existing | No | No (display only) | No | No | No |

## 6. No circular governance dependency

The enforcement path is a directed acyclic graph:

`DataOps Agent` → `Gateway` → `{classifier, policy evaluator, VSL gates, ApprovalService}` → `executor` → `verifier` → `VerbaLedger service`

* The ledger service depends on nothing in the decision path. Its write path needs no policy decision, only its own credentials and health (FAIL-003).
* The policy registry writes its change events through the ledger service. Activation waits for that commit. The registry never asks the operation lifecycle for permission.
* **Verba reads the ledger and the approval views. No enforcing component asks Verba anything.** Verba cannot approve, reconcile, execute or change policy (INV-003). It is an assurance interface, not an authority and not a substitute for server-side enforcement.
* The LLM sits outside the graph. It supplies a proposal and receives status. It is never an input to classification, policy evaluation, approval or verification.

## 7. Identifier schemes

| Scheme | Format | Defined in |
|---|---|---|
| Rules | `AUTH`, `TOOL`, `DATA`, `ENV`, `RISK`, `DQ`, `EXEC`, `HUM`, `FAIL`, `LIFE`, `ASSUR`, `PADM` + `-nnn` | Document 2 |
| Invariants | `INV-nnn` (three digits) | Document 3 |
| Configurable policies | `CPOL-nnn` | Document 4 |
| Risk matrix rows | `M-nn` | Document 5 |
| Events | `EV-nn` | Document 8 |
| Audit checks | `AUD-nn` | Document 8 |
| Examples | `EX-n` | Document 6 |
| Conflicts, open decisions, proposals | `CF-nn`, `OD-nn`, `P5-nn` | Document 11 |
| Existing | `PN-nn`, `INV-nn` (two digits), `R1` to `R3` | `docs/governance-catalogue.md`, `risk_policy.py` |
| Earlier decisions and risks | `D1` to `D26`, Phase 4 `R1` to `R24`, `F1` to `F16` | Phase 4 |

## 8. Document map

1. [Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md)
2. [Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md)
3. [Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md)
4. [Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md)
5. [Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md)
6. [Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md)
7. [Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md)
8. [VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md)
9. [Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md)
10. [Architecture diagrams](PHASE-5-ARCHITECTURE-DIAGRAMS.md)
11. [Decision register](PHASE-5-DECISION-REGISTER.md)
12. [Completion report](PHASE-5-COMPLETION-REPORT.md)

Counts: 90 rules, 27 invariants, 16 configurable policies, 34 ledger events, 14 states, 8 worked examples, 7 diagrams. Full figures are in document 12.
