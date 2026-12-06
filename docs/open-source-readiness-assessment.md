# Open-source readiness: Phase 1 assessment (read-only)

Status: assessment only. No script, schema, seed file, test or setting was changed for this phase, and no database was
contacted. Everything below comes from reading the repository. Nothing about a real SQL Server is verified.

## 1. What exists

| Area | Where | State |
|---|---|---|
| Simulator schema | `app/db/schema.py` (SQLAlchemy Core, 12 tables) | Complete, with FKs, CHECKs, indexes and naming convention. **No `.sql` files, no migration tool.** |
| Create database + tables | `scripts/db_init.py` | Creates ONE database (`DB_NAME`, must end `_sim` or `_test`), skips it if it exists, `create_all` with `checkfirst`. Never drops. |
| Seed | `scripts/db_seed.py`, `app/simulation/generator.py` | Deterministic (`SIM_SEED`), idempotent, synthetic. |
| Extra synthetic incidents | `scripts/db_seed_demo_incidents.py` | ~98 incidents, additive, `--dry-run`. |
| Guarded reset | `scripts/db_reset.py`, `app/db/safety.py` | Needs `--yes-delete-all-data` and exact name; only `_sim`/`_test`. |
| App login | `scripts/db_create_app_login.py`, `app/db/permissions.py` | `dataops_app` (SQL auth) with table-level grants. Not needed for Windows auth. |
| Connection | `app/db/connection.py` | Windows or SQL auth, driver/encrypt/trust settings, local-host check. |
| Explorer | `app/db/explorer.py`, `app/api/v1/routes/databases.py`, dashboard page | Done, reused unchanged by this phase. |
| Ecommerce import | `scripts/import_olist_dataset.py` | Loads 9 CSV files into `ecom_*` tables with pandas; refuses if a table already exists; has `--dry-run`. |
| Ecommerce checks | `app/ecommerce/*`, `scripts/ecommerce_*.py` | Read-only diagnostics, fail-closed `dq_reader` guard. |
| Tests | 2339 offline tests; `tests/integration/*` (destructive, opt-in, skipped by default) | SQL Server paths are never exercised offline. |

## 2. The four databases

| Database | Tables / views / procedures | Relationships and indexes | Seed source | Depends on others |
|---|---|---|---|---|
| `dataops_sim` | The 12 simulator tables: customers, products, orders, order_items, stg_order_feed, fx_order_feed_drifted, pipeline_definitions, pipeline_runs, validation_results, incident_records, scenario_activations, sim_state. **No views, no stored procedures.** | FKs: orders to customers; order_items to orders and products; pipeline_runs to pipeline_definitions; incident_records to definitions and runs; validation_results to runs. CHECKs on statuses and amounts, unique codes and SKUs, 12 named indexes. | `db_seed` (+ optional demo incidents). **Complete.** | None. Protected: never a recovery target. |
| `dataops_sim_test` | Same simulator schema (created by `db_init` with `DB_NAME=dataops_sim_test`, or by the integration conftest). | Same, by construction. | `db_seed`. **Complete.** The integration suite wipes and reseeds it. | None. |
| `dataops_demo_test` | Same simulator schema. | Same. | `db_seed` (+ optional demo incidents). **Complete.** Never wiped by tests; a recovery target only when listed in `RECOVERY_TARGET_ALLOWLIST`. | None. A documented baseline drift exists while a scenario is active (`docs/governance-audit-and-gap-analysis.md` section 3). |
| `dataops_ecommerce_demo` | 9 `ecom_*` tables: customers, geolocation, orders, order_items, order_payments, order_reviews, products, sellers, category_translation. No views or procedures. | **None are defined.** pandas `to_sql` creates no primary keys, foreign keys or indexes. | **Missing.** The 9 Olist CSV files are not in the repo (`docs/E-Commerce Dataset/` is git-ignored). | None. Read only via `dq_reader`. |

The first three databases share one schema and differ only by name and role. I did not verify that against live databases.

## 3. Gaps and risks

1. **Ecommerce is not reproducible from the repo.** There is no DDL, no CSV, no creation script for the database itself, and no
   statement of where the dataset comes from or its licence. The authentic seed is the public Olist dataset; I did not find
   its licence mentioned anywhere in the repo and it must be checked before any redistribution. Inventing an equivalent schema
   would not be authentic, so this is a gap. Column types exist only as pandas dtype maps in the import script.
2. **No provisioning orchestrator.** `db_init` handles one database per invocation through `DB_NAME`; nothing creates all
   four, reports what exists, or sets up `dq_reader`.
3. **No `dq_reader` or Ecommerce permission script.** Only prose in `docs/ecommerce-agent.md`.
4. **Personal data in tracked files:** a local path (`<redacted local path>`) and a machine name appear in 6 docs and 2 test
   files (including my own `tests/test_database_explorer.py`, 9 times). `.env.example` now uses the neutral placeholder `YOUR_SQL_SERVER_HOST\YOUR_INSTANCE`; SQL Server Express's default instance name is `SQLEXPRESS`.
5. **`.gitignore` gaps:** `.venv-v2/` is not ignored (only `.venv/`); `*.bak`, `*.bacpac`, `*.mdf/*.ldf`, `*.csv` data exports are not ignored. Local state in the folder
   (`data/*.sqlite3`, `.dev/dev_auth.json`, `.env`) IS ignored.
6. **Git history cannot be checked here.** This folder is not a git repository, so I could not scan history for secrets or
   confirm what is tracked. That needs `git ls-files` and a history scan on your real clone.
7. **Clean-clone verification is limited.** My workspace is Linux with no SQL Server, no Docker and no `sqlcmd`. I can verify
   install, offline tests, configuration validation and the app starting. I cannot verify any SQL Server step.
8. `.env.example` has no Azure SQL section and no `DB_ENCRYPT` guidance for remote servers beyond a comment. `docker-compose.yml` expects a host SQL Server.
9. The README is Windows-focused and says SQL Server steps live in `docs/windows-setup.md`; there is no single onboarding path.

## 4. Smallest maintainable plan (proposed, nothing done yet)

| # | Change | Files | Notes |
|---|---|---|---|
| 1 | `scripts/db_setup.py`: one command with `--plan` (default, read-only) and `--apply`. For each of the four databases it reports exists / missing / tables present, creates only missing databases and tables by calling the existing `db_init` and `db_seed` logic, never drops, never overwrites. Prints a setup report. | new script; small refactor of `db_init` to expose a function | Reuses `make_engine`, `metadata.create_all`, the `_sim`/`_test` guards. No second connection manager. |
| 2 | Ecommerce: add a DDL module (`app/db/ecommerce_schema.py`) only from the dtype maps already in `import_olist_dataset.py`, no invented keys; add `db_setup --ecommerce-csv-dir`; ship a **clearly labelled synthetic sample generator** (tiny, same columns) so a developer has data without the Olist download, plus download instructions for the real set. | new schema + generator, edit `import_olist_dataset.py` to reuse it | Needs your decision (see section 5). |
| 3 | `scripts/db_grants.py` (or documented T-SQL printed, not executed by default): `dq_reader` gets only CONNECT and SELECT on `dataops_ecommerce_demo`; nothing on `dataops_sim`. | new script + `docs/database-permissions.md` | Printed by default, applied only with an explicit flag; never sysadmin or db_owner. |
| 4 | `.env.example`: neutral defaults (`localhost\SQLEXPRESS`), SQL auth block, encryption and certificate guidance, commented Azure SQL placeholders. | `.env.example` | `DB_NAME` unchanged. |
| 5 | Azure SQL readiness: documentation only plus validation that refuses `TrustServerCertificate` with a remote server. No Azure resources. | `docs/azure-sql-readiness.md`, small check in config | Managed identity is documented, not implemented. |
| 6 | Remove personal strings from docs and tests; fix `.gitignore` (`.venv-v2/`, `*.bak`, `*.bacpac`, `*.mdf`, `*.ldf`, exports). | docs, 2 tests (fixture names only), `.gitignore` | Test edits change names only, not assertions. |
| 7 | README onboarding guide; `CHANGELOG_V2.md`. | README, changelog | |
| 8 | Tests: planning and idempotency with SQLite, existing-database detection, no-drop guarantee, schema equals `metadata`, seed counts, configuration validation, `dq_reader` grants text, recovery allow-list unchanged. | `tests/test_db_setup.py` etc. | SQL Server-specific T-SQL stays unverified offline. |
| 9 | Clean-clone check: fresh venv, install, offline test suite, config validation, API and dashboard start on Linux. SQL Server steps documented as run-on-your-machine. | report | Will be labelled partial. |

Not changing: explorer API contracts, governance, approval, recovery, ledger, `RECOVERY_TARGET_ALLOWLIST`.

## 5. Decisions needed from you

1. **Ecommerce data:** is the Olist dataset's licence acceptable for you to document a download step only (recommended), and do you want the labelled synthetic sample generator so clones work without it?
2. **Default instance name:** change the example to `localhost\SQLEXPRESS`?
3. **Ecommerce keys:** keep the tables exactly as today (no primary keys or indexes), or add keys? Adding them would change the schema, so I will not unless you say so.

## Implementation status

Implemented after the decisions above: synthetic Ecommerce generator and optional Olist import, `scripts/db_setup.py` (plan by default, `--apply` to create only what is missing), `scripts/db_grants.py` (prints T-SQL, executes nothing), neutral `.env.example`, and the docs listed in the README.

Tested offline (SQLite stand-in for SQL Server, `tests/test_db_setup.py`): synthetic data, planning, repeat-safety, database separation, configuration safety, grant text, Explorer compatibility, repository hygiene.

NOT verified (needs a Windows machine with SQL Server): `CREATE DATABASE`, real T-SQL column types, Windows authentication, the `dq_reader` identity and grants, the live Explorer, and the Olist import. No clean-clone run against SQL Server has been performed.
