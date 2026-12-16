# Phase 7 — Implementation assessment and master roadmap

**Date:** 2026-12-07 (updated after 7.8) · Maintained after every milestone. Statuses: Not started · In progress · Implemented · Testing ·
Blocked · Completed and verified.

## 1. Actual implementation status (verified in the repository, not from design documents)

| Milestone | Status | Evidence | What is missing |
|---|---|---|---|
| 7.1 Approval security foundation | **Testing** | Digest v2, separation of duties, operation record, migrations 2 and 3, protective triggers. Windows: recovery verified; 129/129 milestone tests; 774 regression passed | Windows full suite: first run stopped at 56%; T5b not yet run |
| 7.2 Approval service and API | **Testing** | 8 routes, migration 4, atomic v2 decision, 30 tests; Linux full suite 2,527 passed | Windows full suite (T5b); owner review |
| 7.3 Operation lifecycle and reconciliation | **Testing** | Reconciler, sweepers, start-up pass, read-only recovery view (OD6-12); 37 tests; Linux full suite 2,564 passed | Windows full suite (T5b) |
| 7.4 Governance Gateway | **Testing** | Gateway, classifier v2 (risk-policy-v2), PSET-000001, environment registry, compiled VSL gates via `GovernedActionService.evaluate`, digest-v2 approvals for `apply_database_update` (recovery_admin only); 63 tests; Linux full suite 2,734 passed on 3.10 and 3.12 | Windows full suite; owner review; OD6-03/OD6-04 (who holds `operation:propose`: today nobody, so `POST /operations` is 403) |
| 7.5 Governed execution | **Testing** (test doubles) · **Blocked** (real execution) | Revalidation, gates at use, claim, intent read-back, `consume_v2`, sealed single-use grant, adapter contract, D21 budget, no retry, worker pass; fail-closed production adapter; 32 tests | Writer identity and exact SQL grants (F1–F3), an approved target (D12), a real writer implementation, a scheduler for the worker |
| 7.6 Independent verification | **Testing** (test doubles) · **Blocked** (real verifier) | Verifier contract and service, own before-probe, SC-1 to SC-8, bounded read-only retries, identity independence; production verifier never ready; 20 tests | Read-only verifier identity (F4) and a real verifier implementation |
| 7.7 VerbaLedger integration | **Testing** · immudb **Blocked** | Ledger port over the recorder, verified writes, transactional outbox (migration 5), ordered duplicate-safe drain, persisted degraded mode with governance-authority exit (CLI), evidence correlation and audit status, status API; 23 tests | immudb (F9–F16, D24); owner acknowledgement of migration 5 before the app runs against the real `data/` |
| 7.8 Frontend | **Testing** | `dashboard/platform_app.py`: one Streamlit application, seven sections (Overview, DataOps Assistant, Operations Monitor, Approvals, Governed Actions & Audit with two views, Environments, Settings) and a conversational assistant over real read-only endpoints, Electric Cobalt light and dark from a token system, approvals relayed with the approver's own token, 138 tests; Linux full suite 2,952 passed, 53 skipped on 3.10 and 3.12 (after the 7.9 tests); Windows targeted ledger runs only (3.10.11: 3 and 26 passed) | Windows full suite; owner review. No proposal can be made from the interface until OD6-03/OD6-04 assign `operation:propose` |
| 7.9 End-to-end integration | **Testing** (test doubles) | Governed lifecycle end to end through the API with test doubles (27 tests, including bypass and static checks); writer-timeout and late-commit characterisation, verification bounds, adapter fail-closed and UI-boundary tests (24 tests, `test_p7_9_*`) | The blocked real dependencies; timeout, late-commit recording and UNCERTAIN resolution before any real writer (see `PHASE-7-ACCEPTANCE-ASSESSMENT.md`) |
| 7.10 Final acceptance | **In progress** | Offline reference-implementation acceptance assessed in `PHASE-7-ACCEPTANCE-ASSESSMENT.md` (full regression 2,952 passed, 53 skipped on Python 3.10 and 3.12; conformance CONFORMANT) | Production readiness is blocked on the items listed there |

## 2. Formerly known failure (resolved 2026-12-07)

Resolved: the owner accepted a documented reconstruction of the snapshot from commit `c0799f2` (see `tests/data/README.md`).
The working copy now carries the same four files as the publishing branch, so its full suite is green. The original
classification is kept below for the record.

### Original classification

`tests/test_simulation_catalogue_intact.py::test_the_eleven_simulation_tools_are_unchanged` needs
`tests/data/sim_mcp_catalogue.json`. The file was never in the repository: `README.md` records the same failure on the
original commit, `docs/ecommerce-agent.md` lists it as a file of a separate integration plan, and the original backup
(`BACKUP_original_v0.2.0_20261206`) has no `tests/data`. **Classification: upstream missing fixture, not caused by
Phase 7.** It is not regenerated from current code, because the test exists to detect change and a regenerated snapshot
would pass vacuously. Resolution needs the original file from its author (owner action).

## 3. External dependencies (cannot be resolved by code)

| Dependency | Blocks | Owner action |
|---|---|---|
| Writer Windows service identity and exact SQL grants (F1–F3) | Real execution in 7.5 | Approve identity, target database and exact SQL |
| Read-only verifier identity (F4) | Real verification in 7.6 | Approve identity and grants |
| immudb (F9–F16) | Authoritative ledger in 7.7 | Approve infrastructure |
| An approved non-production write target (D12) | Any real database update | Approve a target and add it to the allow-list |
| Production authentication (D19) | Production | Separate phase |

Until these exist, 7.5 and 7.6 are delivered as tested code paths that refuse to run against a real database, and the
Gateway blocks every database update (empty allow-list), exactly as D12 and D26 require.

## 4. Owner decisions on record (2026-12-07)

Added after 7.7: reconstructed simulation snapshot accepted as the documented baseline (CI fix on the publishing branch).

Needed next (not taken by the implementation): OD6-03/OD6-04 for `operation:propose`; acknowledgement of migration 5
before the application runs against the real `data/`; F1–F4 and D12 for real execution and verification; a scheduler for
the Gateway worker.


OD6-03 roles and OD6-05 masking (7.2); migration 4 (7.2); T-18 pin update (7.2); OD6-12 read-only recovery mapping (7.3);
OD-02 code-defined policy set and OD-03 D21 plus existing defaults (7.4); 7.5 and 7.6 built with test doubles only.
