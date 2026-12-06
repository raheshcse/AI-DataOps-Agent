# Database Explorer (multi-database, read-only)

A dashboard page ("Database Explorer", just above Settings) and `/api/v1/databases` routes that show the four SQL Server
databases as four **separate** data sources. Code: `app/db/explorer.py` (the one shared manager),
`app/api/v1/routes/databases.py`, `dashboard/ops_app.py`, `dashboard/ops_client.py`.

| Key | Database | Role | Who may see it |
|---|---|---|---|
| `sim` | `dataops_sim` | simulator (never a recovery target) | the account the API runs as |
| `sim_test` | `dataops_sim_test` | simulator test copy | the account the API runs as |
| `demo_test` | `dataops_demo_test` | demo / recovery test database | the account the API runs as |
| `ecommerce` | `dataops_ecommerce_demo` | Ecommerce diagnostics data | **only `<machine>\dq_reader`** (otherwise REFUSED) |

## Configuration
No new variables. The explorer reuses `DB_SERVER`, `DB_AUTH_MODE`, `DB_DRIVER`, `DB_ENCRYPT`, `DB_TRUST_SERVER_CERTIFICATE`
and `DB_LOGIN_TIMEOUT_SECONDS` and the existing ODBC string builder; only the database name differs per source. The four names
are constants in `app/db/explorer.py` (the Ecommerce name is the one in `app/ecommerce/target.py`). `DB_NAME` and the simulator
routes are unchanged. Permission: `database:read` (viewer, api_reader, investigator, operator, recovery roles; not governance_authority).

## Guarantees
* **Read-only, no SQL input:** metadata, `COUNT` and one ordered page of `SELECT` with bound page numbers. A schema/table name
  is used only if the server just listed it; identifiers are quoted by SQLAlchemy. Page size is capped at 100.
* **Independent and short-lived:** one `NullPool` connection per call, disposed straight away; a failing database never
  changes another's result. Health for all four runs concurrently.
* **No fallback identity:** Ecommerce uses the existing identity rule (`app.ecommerce.guard.evaluate_identity`). If the API
  is not connected as `<machine>\dq_reader` (or Windows auth / a local server are missing) it is refused and nothing is read.
  The explorer never switches accounts.
* **Not governance:** nothing is written, approved, recovered or recorded; `RECOVERY_TARGET_ALLOWLIST` is displayed, never changed.
* **No secrets:** driver text is never returned (reason codes only); columns named like password/secret/token/key are hidden.

## Verifying on the Windows machine (not possible from the Linux VM)
```powershell
.\.venv-v2\Scripts\Activate.ps1
python -m scripts.check_prereqs
.\.venv-v2\Scripts\python.exe -m scripts.dev_stack --show-approver-token --open
```
Open **Database Explorer**: each source shows `ok`, `unavailable` or `refused`. With the API running as your own account, the
first three should be `ok` (if your account may read them) and Ecommerce is expected to be `refused`. To see Ecommerce, run the
API as `dq_reader` as described in `docs/ecommerce-agent.md`.

## Manual SQL Server setup that may still be needed
Nothing is created or granted by this code. Your Windows account needs `CONNECT` and `SELECT` on the three simulator/demo
databases. `dq_reader` (a Windows account you create) needs only `CONNECT` and `SELECT` on `dataops_ecommerce_demo` and must have
no access to `dataops_sim`; it must not be sysadmin, db_owner, or hold write permissions.
