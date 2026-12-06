# Database setup (reproducible, non-destructive)

`python -m scripts.db_setup` creates the four DataOps databases on YOUR SQL Server. It reuses the existing connection builder
(`app/db/connection.py`), the simulator schema (`app/db/schema.py`) and seeding service, and the Ecommerce structure in
`app/db/ecommerce_schema.py`. The logic is in `app/db/provision.py`.

| Database | Contents | Created from |
|---|---|---|
| `dataops_sim` | simulator (12 tables) | `app/db/schema.py` + deterministic baseline seed |
| `dataops_sim_test` | same schema; disposable, used by the opt-in integration tests | same |
| `dataops_demo_test` | same schema; the demo/recovery test database | same |
| `dataops_ecommerce_demo` | 9 `ecom_*` tables | `app/db/ecommerce_schema.py` + SYNTHETIC sample data (or the optional Olist import) |

The three simulator databases are independent copies of one schema. The four databases never depend on each other.

## Commands
```powershell
python -m scripts.db_setup                 # PLAN: read-only, shows what exists and what would be created
python -m scripts.db_setup --apply         # create only what is missing
python -m scripts.db_setup --apply --only sim_test,ecommerce
python -m scripts.db_setup --apply --ecommerce-data none     # Ecommerce tables, no rows
python -m scripts.db_setup --use-configured-auth ...         # use DB_AUTH_MODE/DB_USER/DB_PASSWORD (needs CREATE DATABASE rights)
```
By default setup uses your Windows account (it needs the right to CREATE DATABASE; the application login must not have it).

## Safety rules (enforced in code and tests)
* **Plan first.** Without `--apply` nothing is changed.
* **Existing databases are detected** and never recreated, dropped, truncated, deleted from or overwritten.
* **Data is loaded only into a database that has none.** A simulator database with data but no baseline marker is reported as
  a conflict and is not seeded over. Ecommerce sample data is loaded only when all nine tables are empty.
* **Only the four fixed names** are accepted; there is no way to pass another database name.
* **Refuses** `APP_ENV=production`, and `DB_TRUST_SERVER_CERTIFICATE=true` with a remote server or in production, and an unencrypted remote connection.
* **Not governance:** setup never touches approvals, the ledger, VSL gates or `RECOVERY_TARGET_ALLOWLIST`. Recovery targets
  stay exactly as you configure them. `scripts.db_reset` remains the only (separately guarded, confirmed) delete path.

## After setup
```powershell
python -m scripts.db_verify                # for the database named by DB_NAME
python -m scripts.db_seed_demo_incidents   # optional ~98 synthetic incidents (additive)
```
Then start the stack (README) and open **Database Explorer**: each database is listed separately. `dataops_ecommerce_demo` shows
as `refused` unless the API runs as `dq_reader` (see [database-permissions.md](database-permissions.md)).

## Environments
| Environment | Typical `DB_NAME` | Notes |
|---|---|---|
| Local development | `dataops_sim` | read by the API and dashboards; never a recovery target |
| Test | `dataops_sim_test` | disposable; the integration tests may wipe it (typed confirmation required) |
| Demo | `dataops_demo_test` | the shared demo/recovery database; add it to `RECOVERY_TARGET_ALLOWLIST` yourself if you want recovery demos; never wiped by tests |

## What is verified, and what is not
The planning, repeat-safety, separation and seeding logic is tested offline against SQLite (`tests/test_db_setup.py`).
`CREATE DATABASE`, real T-SQL types, Windows authentication and `dq_reader` need a real SQL Server and are **not**
verified by the offline suite: run `python -m scripts.db_setup`, then `python -m scripts.db_setup --apply`, on your machine.
