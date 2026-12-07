"""T-SQL for the restricted ``dq_reader`` identity (Ecommerce diagnostics). Generated TEXT only: nothing is executed here.

Least privilege: a Windows login, a user in ``dataops_ecommerce_demo`` only, and SELECT on the nine Ecommerce tables.
No role membership, no write, DDL, EXECUTE or CONTROL permission, and nothing in any other database (the Ecommerce guard
requires that the account cannot access ``dataops_sim``). Run it yourself, as a SQL Server administrator.
"""

from __future__ import annotations

import re

from app.db.ecommerce_schema import ECOMMERCE_TABLE_NAMES
from app.ecommerce.target import ECOMMERCE_DATABASE, EXPECTED_READER_NAME

_DOMAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")


def reader_grant_sql(windows_domain: str) -> str:
    """``windows_domain`` is the machine name (or domain) that owns the local ``dq_reader`` Windows account."""
    if not _DOMAIN.match(windows_domain or ""):
        raise ValueError("windows_domain must be a plain machine or domain name (letters, digits, - and _).")
    login = f"{windows_domain}\\{EXPECTED_READER_NAME}"
    user, db = EXPECTED_READER_NAME, ECOMMERCE_DATABASE
    lines = [f"-- dq_reader: read-only access to {db} ONLY. Review, then run as a SQL Server administrator.",
             f"-- Prerequisite: a Windows account {login} already exists (it is not created here).",
             "USE [master];",
             f"IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'{login}') CREATE LOGIN [{login}] FROM WINDOWS;",
             f"USE [{db}];",
             f"IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'{user}') CREATE USER [{user}] FOR LOGIN [{login}];"]
    lines += [f"GRANT SELECT ON OBJECT::[dbo].[{t}] TO [{user}];" for t in ECOMMERCE_TABLE_NAMES]
    lines += ["-- Nothing is granted in dataops_sim, dataops_sim_test or dataops_demo_test.",
              "-- Check afterwards (read-only):",
              f"--   EXECUTE AS LOGIN = N'{login}'; SELECT DB_NAME(), IS_MEMBER('db_owner'), HAS_DBACCESS('dataops_sim'); REVERT;"]
    return "\n".join(lines) + "\n"
