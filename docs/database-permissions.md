# Database identity and permissions

Principle: least privilege, and never a silent fallback to a more powerful account.

| Identity | Used for | Needs | Must NOT have |
|---|---|---|---|
| Your Windows account (setup) | `scripts.db_setup`, `db_init`, `db_seed`, `db_reset` | CREATE DATABASE, create tables, insert | n/a (setup only; do not run the API as an administrator) |
| The account the API runs as | simulator reads, Database Explorer for `sim`, `sim_test`, `demo_test` | CONNECT and SELECT on those databases | write permissions beyond what the app needs |
| `dq_reader` (Windows account) | Ecommerce diagnostics, and the Explorer's Ecommerce source | CONNECT and SELECT on the nine `ecom_*` tables in `dataops_ecommerce_demo` | sysadmin, db_owner, db_datawriter, INSERT/UPDATE/DELETE/EXECUTE/DDL, any access to `dataops_sim` |
| `dataops_app` (SQL login, optional) | SQL-authentication mode only (`scripts.db_create_app_login`) | table-level grants on the simulator | db_owner, DDL, delete of run history |

## `dq_reader`
Create the Windows account `<machine>\dq_reader` yourself, then generate the T-SQL and run it as an administrator:
```powershell
python -m scripts.db_grants --machine YOUR_MACHINE_NAME > dq_reader.sql   # prints text; connects to nothing
```
It creates the login and a user in `dataops_ecommerce_demo` only and grants `SELECT` on the nine tables. Run the API (or
the Ecommerce diagnostics) as that account, as described in [ecommerce-agent.md](ecommerce-agent.md). The Ecommerce guard
verifies the identity on every call (`<machine>\dq_reader`, no impersonation, no write capability, no access to `dataops_sim`)
and refuses otherwise. The Database Explorer applies the same identity rule: any other login sees `refused` for that source.

## Not changed by setup
Approvals, VSL gates, the ledger and `RECOVERY_TARGET_ALLOWLIST` are untouched. Recovery writes remain limited to a database
whose name ends in `_test` AND that you list in `RECOVERY_TARGET_ALLOWLIST`.
