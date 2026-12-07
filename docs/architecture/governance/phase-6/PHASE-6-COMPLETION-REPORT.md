# Phase 6 — Completion report

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 12 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · **12. Completion report**

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** The formal closure report for Phase 6 (assignment §12).

---

## 0. Formal status

**`PHASE 6 — HUMAN APPROVAL AND GOVERNED EXECUTION: DESIGN COMPLETE`**

Phase 6 is complete **as an architecture and documentation package**. It is **not** an implemented or operational system. No application code, API, schema, configuration, identity, permission, dependency or database was changed. immudb is not installed. Phase 7 and implementation work do not start without separate project-owner approval.

## 1. Phase objective

Turn the approved Phase 1 to 5 architecture into a detailed, implementation-ready design for human approval and governed execution: an agent proposes, trusted code validates and classifies, VSL evaluates, a person approves where required, integrity is independently verified, approval is spent once, a separate executor acts, an independent verifier checks, VerbaLedger records, and uncertainty is never shown as success.

## 2. Repository components inspected

`app/recovery/` (`approvals`, `auth`, `actions`, `risk_policy`, `runner`, `workflow`, `lifecycle`, `expiry`), `app/services/recoveries.py`, `app/services/container.py`, `app/governance/workflow.py`, `app/persistence/` (schema, migrations, `OperationsStore`), `app/api/v1/` (routes `approvals`, `recoveries`, `security`, `permissions`, `schemas`, `errors`), `app/main.py` (mount), `dashboard/ops_app.py` and `ops_client.py`, `tests/` (names only), `.env.example`, and the twelve Phase 5 documents in `docs/architecture/governance/phase-5/`. All were read only.

## 3. Existing functionality identified

32 verified facts (V-01 to V-32) are listed in document 11 §8. The headline findings: approvals sit in their own SQLite file with a v1 digest, an HMAC seal, atomic single use and an idempotency claim; requester-is-not-approver is **not** enforced; the decision route also runs the recovery inline; the stored `risk` label differs from the policy class; approval list, cancel and reconcile have service methods but no routes; there is no operation, conversation or turn table; the only authenticator is a development one; the ledger is JSONL.

## 4. The eight workstreams

| Workstream | Document | Result |
|---|---|---|
| 6.1 Human approval architecture | 1 | Twelve approval operations, eleven component roles, reuse analysis, ten requirements, interface requirements |
| 6.2 Approval security and identity | 2 | 14 identity rules, permission model, separation of duties, server-side requester check, limits of the development authenticator |
| 6.3 Digest v2 and integrity | 3 | 11 rules, 20-field binding object, seal v2, tamper table, atomic consumption, replay and idempotency, invalidation, four-stage migration |
| 6.4 Operation record and lifecycle | 4 | Table, supporting tables, indexes, 27 guarded transitions, three-layer enforcement, two-store protocol, mapping from recovery statuses |
| 6.5 Governed execution gateway | 5 | Components, who-does-what matrix, twelve-stage pipeline, closed proposal schema, ordered consumption, ten crash cases, grant, executor contract, five-way distinction, D14 statement |
| 6.6 Verification and uncertain outcomes | 6 | Fourteen pre-checks, transaction contract, before and after images, independent verifier, eight success conditions, outcome table, twelve failure cases, reconciliation |
| 6.7 VerbaLedger and evidence | 7 | Ledger port, sixteen event categories mapped to EV ids, commit points CP-1 to CP-5, outbox, ledger-degraded mode |
| 6.8 Testing and failure behaviour | 9 | 14 approval, 20 execution, 14 security and crash tests, doubles, failure matrix, existing-test protection |

## 5. Approval architecture summary

Only the Gateway creates approval requests. `ApprovalService` stays the sole owner of approval state, sealing, expiry, claim and consumption, extended additively. A decision never executes inline for new operations. The queue, detail, cancel and reconcile functions get permission-gated routes. The existing recovery decision route keeps its behaviour (D14).

## 6. Identity and permission model

Four principal kinds with reserved prefixes. The requester and the person who instructed the agent are both recorded and bound. The approver must differ from both, enforced at decision, claim and consume. The approver's permission is re-read at each use. The development authenticator is documented as non-production only. No identity provider is chosen.

## 7. Digest v2 design

A 20-field binding object includes operation id, environment, target, scope, exact parameters, before-image digest, evidence digest, report status, risk class, policy set version and digest, requester, expiry and the operation key. Canonical JSON with a domain-separated SHA-256. Seal v2 with a key id. Every use recomputes and rebuilds. Four migration stages protect the existing recovery path.

## 8. Operation lifecycle

The fourteen Phase 5 states and twenty-seven transitions are preserved exactly. Each transition has an actor, a guard and a rule. A single function, a transition table, a database trigger and a full-matrix test prevent any other change.

## 9. Governed execution architecture

The model-facing writer MCP server can only propose. The Gateway runs twelve stages. The protected path is: reserve claim, commit intent, consume, issue a sealed single-use grant. A separate WriterExecutor on its own identity runs a fixed statement template. The existing recovery path stays separate and unchanged.

## 10. Independent verification approach

A separate read-only component on its own identity and connection reads the real state against expected values supplied by the Gateway. `SUCCEEDED` needs eight conditions. Ambiguity is `UNCERTAIN`. No automatic retry exists at any layer.

## 11. VerbaLedger integration

A ledger port satisfied today by an adapter over the existing recorder and later by the VerbaLedger service on immudb. Sixteen event categories map to EV-01 to EV-34. CP-3 commits the intent before the claim is consumed. A failure after the effect gives `UNCERTAIN` and ledger-degraded mode with an outbox.

## 12. API and service contracts

Thirteen routes (two existing, extended additively) with the eleven required attributes each, shared schemas, error codes and service interfaces. Nothing is implemented.

## 13. Testing strategy

49 named tests across unit, integration, API, workflow, security, end-to-end and crash levels. Existing tests are untouched.

## 14. Documentation files created

All in `docs/architecture/governance/phase-6/`:

1. `PHASE-6-APPROVAL-ARCHITECTURE.md`
2. `PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md`
3. `PHASE-6-APPROVAL-DIGEST-V2.md`
4. `PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md`
5. `PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md`
6. `PHASE-6-EXECUTION-VERIFICATION.md`
7. `PHASE-6-VERBALEDGER-INTEGRATION.md`
8. `PHASE-6-API-AND-SERVICE-CONTRACTS.md`
9. `PHASE-6-TEST-AND-FAILURE-STRATEGY.md`
10. `PHASE-6-ARCHITECTURE-DIAGRAMS.md`
11. `PHASE-6-DECISION-REGISTER.md`
12. `PHASE-6-COMPLETION-REPORT.md`

## 15. Decisions requiring project-owner approval

12 open decisions (OD6-01 to OD6-12) and 18 design proposals (P6-01 to P6-18) are listed with recommendations and approvers in document 11 §3 and §5. The ones with the greatest effect are OD6-01 (one database or two), OD6-02 (does the instructing person count as requester), OD6-07 (move recovery approvals to v2), OD6-10 (expose reconciliation) and OD6-03 (role assignment). Carried-over Phase 5 decisions OD-09 and OD-10 remain open.

## 16. Unresolved technical dependencies

8 dependencies (F6-01 to F6-08) in document 11 §6. The Phase 4 questions F1 to F16 are unanswered. Without them, implementation of the writer identity, the verifier, secrets and immudb cannot start. The existing-behaviour conflicts CF6-01 to CF6-15 are documented, not resolved in code.

## 17. Repository change verification

| Check | Result |
|---|---|
| Files in `docs/architecture/governance/phase-6/` | 12, all committed |
| Baseline comparison | All 345 files in the Phase 4 checksum baseline (application source, tests, configuration, existing docs) re-hashed: **0 differences** |
| Phase 5 documents | All 12 re-hashed against the committed Phase 5 package: **0 differences** |
| Files changed since the baseline outside the Phase 5 and Phase 6 folders | None found (modification-time search of `docs/` and two levels of the repository root) |
| `data/governance_ledger.jsonl` | Still 0 bytes |
| Application source, tests, `.env`, configuration, dependencies, database schema or contents, SQL logins or permissions, Windows service identities, immudb | None changed. No database connection, installation, configuration or test run was made |
| `WRITE_TARGET_ALLOWLIST`, `RECOVERY_TARGET_ALLOWLIST` | Not touched |
| Identifier check | 386 Phase 6 identifiers defined and all uses resolve, 0 undefined, 0 duplicate definitions. Phase 5 identifiers cited (INV, rule, EV, AUD, OD, CF, P5, FM) all exist in the Phase 5 package |
| Cross-document links | 132 links, 0 broken. Every document links to all eleven others |
| Mermaid diagrams | 10 of 10 render without error |
| Secret and personal-name scan of the 12 documents | 0 matches |
| Limits of the check | The baseline lists 345 files and is not a full-tree hash, because a whole-tree scan timed out. Files outside that list were checked by modification time only. The repository is not under version control |


## 18. Formal acceptance status

| Criterion (assignment §10) | Met | Where |
|---|---|---|
| All eight workstreams documented | Yes | Section 4 |
| Phase 5 mandatory invariants preserved | Yes | INV ids cited throughout. None weakened |
| Phase 5 configurable policies preserved | Yes | PC-05, TA-08, document 3 §8 |
| Risk classifications consistent | Yes | Five-way set. CRITICAL and UNKNOWN never reach an approval (document 3 §2) |
| Approval integrity fully specified | Yes | Document 3 |
| Digest v2 binds the approved policy version | Yes | Document 3 §2 |
| Requester-is-not-approver enforced server-side | Yes (design) | Document 2 §5, TA-09 |
| Approval consumption atomic and single-use | Yes | Document 3 §6, TA-12 |
| Operation records and transitions defined | Yes | Document 4 |
| Existing recovery behaviour accurately represented | Yes | Evidence V-01 to V-32 |
| WriterExecutor remains separate | Yes | Document 5 §2, §8, §9 |
| Independent verification defined | Yes | Document 6 |
| Uncertain execution handled safely | Yes | Documents 5 §6, 6 §9 |
| VerbaLedger commit points defined | Yes | Document 7 §4 |
| API contracts internally consistent | Yes | Document 8 §6 |
| Failure and security tests comprehensive | Yes | Document 9 |
| Diagrams match the architecture | Yes (rendered) | Document 10, section 17 |
| No unresolved conflict with D10 to D26 without documentation | Yes | Document 11 §4 |
| Every open decision has an owner or required approval | Yes | Document 11 §5, §6 |

**Status: all criteria are met as a design.** Items marked Proposed need owner review before implementation.

## 19. Recommended next practical action

Review the package and decide OD6-01, OD6-02, OD6-03 and OD6-07. Then approve an implementation plan whose first step needs no database permission, identity or immudb: the requester-is-not-approver check, digest v2 functions and the operation record migration, each with new tests and the existing suite untouched. Nothing starts until you approve it.

## 20. Project roadmap

| Phase | Subject | Status |
|---|---|---|
| 0 | Transformation briefing | Complete |
| 1 | Existing system assessment | Complete |
| 2 | UI and UX design | Approved |
| 3 | Agent architecture | Approved |
| 4 | MCP tool architecture (D10 to D24) | Approved |
| 5 | VSL governance and policy framework (D25, D26) | Complete as design |
| **6** | **Human approval and governed execution** | **DESIGN COMPLETE. Not implemented** |
| 7 to 10 | Later phases | Not started. Each needs explicit owner approval |
