# CHANGELOG_V2

V2 upgrade of the VSL-Governed DataOps Agent. What the agent may do is unchanged: the allow-list, approval binding and seal,
single-use consume, idempotency claims, `_test` + `RECOVERY_TARGET_ALLOWLIST`, the read-only `dq_reader` preflight, independent
verification and fail-closed outcomes are untouched. VSL is added on top of them, never in place of them.

## Dependencies
- `super-semantics-vsl` 0.2.0-era git pin -> `==0.4.0` (PyPI); `vsl-langgraph` git pin -> `==0.2.0` (PyPI). No floating or git pins.
- `requirements-reader.txt` (UTF-16 snapshot) updated to the same two versions; Dockerfile no longer installs git.

## Added
- `ACTION` ledger record written once after the recovery effect returns or raises (`GovernanceRecorder.action`, `RecoveryRunner._record_action`).
- Ledger-derived enforcement (`BEFORE_ACTION` / `AFTER_ACTION` / `NOT_OBSERVED`) in `audit_cli` (exit 1 on `AFTER_ACTION`) and in the Ledger Explorer summary.
- `app/governance/vsl_compat.py`: the single place that touches Core's private entry-hash helper, plus version and feature checks.
- Startup refusal of a Core lacking `write_gate_decision`, `write_action`, `enforcement` or `enforcement_by_decision`.
- Tests: `test_governance_enforcement.py`, `test_governance_vsl_contract.py` (+ Core 0.2.0 ledger fixture), `test_governance_gate_ordering.py`, `test_governance_lifecycle_distinctions.py`; extended `test_governance_ledger_backend.py`.
- CI: exact-version and feature check; VSL FutureWarnings are errors via `pytest.ini`.

- Multi-database explorer: `app/db/explorer.py`, `/api/v1/databases` routes, permission `database:read`, dashboard page "Database Explorer", `docs/database-explorer.md`, `tests/test_database_explorer.py` (32 tests). Read-only; Ecommerce only for `dq_reader`; recovery allow-list untouched.
- Open-source readiness: `scripts/db_setup.py` (plan by default, `--apply` creates only what is missing; `app/db/provision.py`), `app/db/ecommerce_schema.py` (the nine Ecommerce tables moved verbatim from the importer; no keys or indexes added), SYNTHETIC Ecommerce sample (`app/ecommerce/synthetic.py`), optional Olist import with `--data-dir` (CSV files never bundled; attribution and CC BY-NC-SA 4.0 in `docs/ecommerce-data.md`), `scripts/db_grants.py` (prints least-privilege `dq_reader` T-SQL; executes nothing), `connection_safety_problems`, neutral `.env.example` (trust off by default), `.gitignore` additions, README onboarding guide, `docs/database-setup.md`, `docs/database-permissions.md`, `docs/azure-sql-readiness.md`, `tests/test_db_setup.py`.
- Personal names and paths removed from docs and test fixtures.

## Changed
- `policy.py` no longer passes the deprecated `assurance_basis`; no VSL FutureWarning remains.
- `succeeded_unrecorded` outcome when a verified effect has no action record; `action_record_failed` reason otherwise. Never retried.
- `tests/test_stage6_ui.py`: the expected navigation list gained "Database Explorer" (an intended UI addition).
- Docs: README, `docs/vsl-governance.md`, `docs/installation-and-configuration.md`, `CHANGELOG.md`.

## Not changed on purpose
- Historical ledgers are not rewritten or re-hashed; old entries read as before.
- No Fallback retries (the adapter does not implement them; none declared).
- Specification / rules versioning, identity and cluster modules: reviewed, not adopted (no current requirement; unchanged since Core 0.2.0).
- `tests/test_simulation_catalogue_intact.py::test_the_eleven_simulation_tools_are_unchanged`: still failing. The authentic snapshot could not be recovered; no replacement snapshot was generated and the test was not weakened.
- Governance catalogue / generated doc: no enforcement entry added (entries are numbered and counted by tests).

## Test results (Python 3.10, Linux, APP_ENV=test, `-W error::FutureWarning`)
`python -m pytest -q -p no:cacheprovider -n 8 -rs`: **1 failed, 2307 passed, 53 skipped** (the one failure is the baseline exception above).
Original pins on the same environment: 1 failed, 2260 passed, 53 skipped. Your Windows baseline was 2259 / 1 / 54.
Skips: SQL Server integration (no server), git-work-tree tests (scratch copy), one live OpenAI test (needs your approval).
