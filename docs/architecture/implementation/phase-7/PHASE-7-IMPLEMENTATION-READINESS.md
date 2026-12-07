# Phase 7 — Implementation readiness report (Milestone 7.0)

**Project:** VSL-Governed DataOps Platform · **Phase:** 7 of 10 · **Date:** 2026-12-06 · **Status:** readiness assessed; owner decisions for Milestone 7.1 obtained

Companion: [Milestone 7.1 report](PHASE-7-MILESTONE-7.1-REPORT.md). Design references: `docs/architecture/governance/phase-5/` and `phase-6/`.

## 1. Repository and environment (verified, not assumed)

| Item | Finding |
|---|---|
| Repository root | The local Windows working copy named in the assignment. **Not a Git repository**, so no branch or worktree is possible. Each file was backed up outside the repository before it was edited |
| Structure | `app/` (FastAPI API, agents, recovery, governance, persistence, MCP server), `dashboard/` (Streamlit), `tests/` (94 test files at baseline), `docs/`, `config/`, `scripts/`, `data/` (local SQLite stores and ledger) |
| Python | Project `.venv` is a Windows environment. Tests here ran in a separate Python 3.10.12 environment outside the repository, built from the pinned `requirements.txt` and `requirements-dashboard.txt` (for example FastAPI 0.143.2, Pydantic 2.14.1, LangGraph 1.2.16, pytest 9.1.1, super-semantics-vsl 0.4.0, vsl-langgraph 0.2.0, Streamlit 1.65.0). Nothing was installed into the project |
| Persistence | `OperationsStore` (SQLite, `data/operations.sqlite3`, versioned migrations), approval store (separate SQLite file `data/approvals.sqlite3`), JSONL governance ledger (`data/governance_ledger.jsonl`, 0 bytes) |
| API | `/api/v1` mount; approvals routes `GET /approvals/{id}` and `POST /approvals/{id}/decision`; recoveries routes; bearer-token dev authenticator |
| Frontend | Streamlit operations dashboard and VerbaLedger Explorer |

## 2. Test baseline (before any change)

| Result | Count |
|---|---|
| Passed | about 2,367 |
| Skipped | 9 (8 need a Git work tree, 1 other existing skip) |
| Failed | 1, pre-existing: `test_simulation_catalogue_intact.py::test_the_eleven_simulation_tools_are_unchanged` needs `tests/data/sim_mcp_catalogue.json`, which is not in the repository |
| Not completed here | 3 in `test_db_setup.py` that scan the whole tree (including the Windows `.venv`) and exceed the time limit on this mount. An equivalent grep found no forbidden names or paths. **Run these on Windows** |

## 3. Decisions reviewed

| Decision | Why it matters | Blocks | Safe independent work? | Recommendation | Owner approval | Status |
|---|---|---|---|---|---|---|
| OD-02 (Phase 5) roles for `policy:*` and `recovery:reconcile` | Who may change policy and resolve uncertainty | Policy registry (7.4), reconcile route (7.2) | Yes, 7.1 needs no new role | Keep reconcile away from requesters | Required | Open |
| OD-03 (Phase 5) initial numeric values | Thresholds, timeouts | 7.4 to 7.6 | Yes | Use D21 values; defaults stay in code | Required | Open |
| OD6-01 one store or two | Store boundary for the operation record | 7.1 part C | No | Keep separate | Required | **Approved: keep separate** |
| OD6-02 instructing person counts as requester | Closes laundering through the agent | 7.1 part A | No | Yes | Required | **Approved by the Phase 7 brief** |
| OD6-03 role assignment for new permissions | Route access | 7.2 | Yes | Owner assigns | Required | Open |
| OD6-04 humans propose updates directly | Route scope | 7.2 | Yes | Agent only first | Required | Open |
| OD6-05 approval queue visibility | Data exposure | 7.2, 7.8 | Yes | Approver and read roles, masked | Required | Open |
| OD6-06 reconciler differs from requester | Separation of duties | 7.6 | Yes | Yes | Required | Open |
| OD6-07 move recovery approvals to v2 | Touches the D14 path | Later stage | Yes | Not yet | Required | **Decided by the brief: not now** |
| OD6-08 HMAC or signatures | Seal technology | 7.1 part B | No | HMAC with key id | Required | **Phase 6 design followed** |
| OD6-09 grant lifetime and channel | Executor handover | 7.5 | Yes | 60 s; channel after F6-05 | Required | Open |
| OD6-10 expose reconciliation over HTTP | New route | 7.2 / 7.6 | Yes | After OD6-03 and OD6-06 | Required | Open |
| OD6-11 verification retries | Behaviour | 7.6 | Yes | 3 | Technical lead | Open |
| OD6-12 shadow records for recovery | Dual writes | 7.3 | Yes | Read-only mapping first | Required | Open |
| Phase 4 F1–F3 writer identity and grants | The WriterExecutor | 7.5 | Yes until 7.5 | Exact SQL shown before any grant | Required | Open |
| F4 verifier identity | Verifier | 7.6 | Yes until 7.6 | Dedicated read-only login | Required | Open |
| F5, F6 secrets and production authentication | Production | Production only | Yes | Separate decision | Required | Open |
| F7 digest v2 compatibility | Migration | 7.1 | No | Additive v2, v1 kept | — | Resolved in 7.1 (v1 untouched) |
| F8 SQL Server lock and timeout behaviour | Executor contract | 7.5 | Yes | Prove on a non-production instance | Required | Open |
| F9–F16 immudb | Authoritative ledger | 7.7 and later | Yes | Ledger port over the existing recorder | Required | Open. immudb not installed |
| F6-01 to F6-08 | As Phase 6 document 11 §6 | 7.4 to 7.7 | Yes | As Phase 6 | Required | Open |

## 4. Conflicts found during Phase 7 (documented, not silently resolved)

| ID | Finding | Resolution |
|---|---|---|
| CF7-01 | The migration runner split scripts on `;`, so it could not create the SQLite triggers Phase 6 specified | **Owner approved** a backward-compatible splitter fix. Migration 1 splits identically (tested) |
| CF7-02 | Existing recovery approvals record `requested_by = "agent"`, never the operator who asked | **Owner approved:** existing path unchanged (D14). The instructing-person rule covers v2 approvals and every stored requester. Gap recorded |
| CF7-03 | The approval store compares timestamps as strings with microseconds; the v2 binding format has none | v2 expiry is compared as parsed datetimes; the row stores the existing format. Tested to the microsecond |
| CF7-04 | An existing static test forbids the words DELETE, DROP, ALTER and TRUNCATE in any SQL under `app/persistence` | The protective "no delete" triggers were **removed** rather than weakening or circumventing the test. Removing an operation is still refused by the foreign key from its history. **Owner decision needed:** permit `BEFORE DELETE` protective triggers by amending that test, or accept the current protection |
| CF7-05 | `tests/conftest.py` clears `DATABASE_URL`, so `tests/test_phase11_openapi.py` starts the app on the repository's real `data/operations.sqlite3`. With migration 2, running that test or the app applies migration 2 to the real database | See the Milestone 7.1 report §9. **Owner decision needed:** isolate that test (a test change) or accept |
| CF7-06 | Phase 6 listed three ledger commit states, none meaning "nothing recorded yet" | Added `not_recorded` as the default, so a record never claims a commit that did not happen. Ledger work is Milestone 7.7 |
| CF7-07 | Phase 6 AP-02 said "additive columns" on the approvals table | Implemented as an additive side table `approval_bindings_v2` (same file, same convention as the existing additive tables), so the existing record class and columns are untouched |
| CF7-08 | No policy registry or environment registry exists yet | Digest v2 takes the policy set and environment as inputs from trusted code. Only tests supply them until Milestone 7.4 |

## 5. Milestone plan (each needs its own owner review)

| Milestone | Scope | Depends on | Acceptance |
|---|---|---|---|
| 7.1 Approval security foundation | Separation of duties, digest v2, operation record | OD6-01, OD6-02 | See the Milestone 7.1 report |
| 7.2 Approval service and API | Queue, detail, cancel, v2 decision without inline execution, `GET /operations` routes (Phase 6 E02 to E09) | 7.1, OD6-03, OD6-05 | API tests TA-01 to TA-14, existing route behaviour unchanged |
| 7.3 Operation lifecycle | Sweepers, two-store reconciler, status retrieval, idempotent proposal | 7.1, OD6-12 | Crash cases X1 to X4, TE-20 |
| 7.4 Governance Gateway | Classifier v2, environment registry, policy registry and evaluator, VSL integration, `create_request_v2` callers | 7.3, OD-02, OD-03 | TE-01 to TE-07, TS-04, TS-08 |
| 7.5 Governed execution | Grant protocol, `dataops-writer` MCP server, WriterExecutor process | 7.4, F1–F3, F8, OD6-09 | TE-09 to TE-12, TS-05, TS-09, TS-10. No writer identity without approval |
| 7.6 Independent verification | Verifier, uncertain handling, reconcile | 7.5, F4, OD6-06, OD6-10 | TE-13 to TE-15, TE-19 |
| 7.7 VerbaLedger integration | Ledger port over the existing recorder, commit points, outbox, degraded mode | 7.5 | TE-16, TE-17, A-LED tests. immudb not assumed |
| 7.8 Frontend | Six-section Streamlit application | 7.2 to 7.7 | UI tests, no client-side authority |
| 7.9 Integration and regression | Agents, MCP, dashboard | all | Full suite |
| 7.10 Phase completion | Verification and handover | all | Formal report |
