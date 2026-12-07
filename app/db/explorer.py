"""Read-only multi-database explorer: ONE shared connection manager for the four SQL Server databases.

It reuses the existing connection settings (``DB_SERVER``, ``DB_DRIVER``, encryption, ``DB_AUTH_MODE``) and the existing
ODBC string builder (``build_odbc_connection_string``); only the database name differs per source. It never replaces or
changes the simulator, recovery or Ecommerce paths, and it never touches ``RECOVERY_TARGET_ALLOWLIST``.

Guarantees (each is covered by tests/test_database_explorer.py):

* Read-only: metadata, ``COUNT`` and one bounded, ordered page of ``SELECT``. There is no way to supply SQL: schema and
  table names must equal a name the server itself just listed, identifiers are quoted by SQLAlchemy, and the page numbers
  are bound parameters.
* Independent: every call opens its own short-lived connection (``NullPool``, disposed straight away). A failing database
  affects only its own result. Nothing is kept open between calls.
* Separate: each result names its source (key, database, role). Results of different databases are never merged.
* No fallback identity: the Ecommerce database may only be shown to ``<machine>\\dq_reader`` (the same identity rule as
  the Ecommerce diagnostics, ``app.ecommerce.guard.evaluate_identity``). Any other login is REFUSED, not shown.
* No secrets: driver messages are never returned (only a short reason code); columns that look like secrets are hidden.
"""

from __future__ import annotations

import datetime as _dt
import decimal
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy import column, create_engine, func, inspect, select, table as sa_table, text
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from app.config import Settings
from app.db.connection import DatabaseConfigError, build_odbc_connection_string, is_local_server
from app.ecommerce.guard import IDENTITY_SQL, evaluate_identity
from app.ecommerce.target import ECOMMERCE_DATABASE, SIMULATION_DATABASE

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 25
MAX_PAGE = 100_000
MAX_TABLES = 300
MAX_CELL_CHARS = 200
SYSTEM_SCHEMAS = frozenset({"sys", "information_schema", "guest"})
_SECRET_COLUMN = re.compile(r"(password|passwd|secret|token|api_?key|credential|connection_?string)", re.I)
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$# .-]{0,127}$")


class ExplorerError(Exception):
    """A request the explorer refuses or cannot serve. ``code`` is a short, safe reason (never a driver message)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class DatabaseSpec:
    key: str
    name: str
    role: str
    label: str
    description: str
    reader_only: bool = False  # only <machine>\dq_reader may see it; any other login is refused (no fallback)


SPECS: tuple[DatabaseSpec, ...] = (
    DatabaseSpec("sim", SIMULATION_DATABASE, "simulator", "SQL Server simulator",
                 "The simulator: pipeline definitions, runs, validations and incident records. Recovery can never write here."),
    DatabaseSpec("sim_test", "dataops_sim_test", "simulator_test", "Simulator test copy",
                 "A separate test database for the simulator. Kept apart from the live simulator."),
    DatabaseSpec("demo_test", "dataops_demo_test", "demo_test", "Demo test database",
                 "The demo/recovery test database. Recovery writes are allowed only if it is on RECOVERY_TARGET_ALLOWLIST."),
    DatabaseSpec("ecommerce", ECOMMERCE_DATABASE, "ecommerce_demo", "Ecommerce demo",
                 "The Ecommerce diagnostics data. Shown only to the read-only dq_reader identity.", reader_only=True),
)
_BY_KEY = {s.key: s for s in SPECS}

EngineFactory = Callable[[Settings, DatabaseSpec], Engine]
IdentityReader = Callable[[Connection, DatabaseSpec], dict[str, Any] | None]


def spec_for(key: str) -> DatabaseSpec:
    spec = _BY_KEY.get(key)
    if spec is None:
        raise ExplorerError("unknown_database", "No such database source.")
    return spec


def _default_engine(settings: Settings, spec: DatabaseSpec) -> Engine:
    """Short-lived engine from the SAME settings and ODBC builder as the rest of the app, for ``spec.name``."""
    conn_str = build_odbc_connection_string(settings, database=spec.name)
    return create_engine(URL.create("mssql+pyodbc", query={"odbc_connect": conn_str}), poolclass=NullPool,
                         connect_args={"timeout": settings.db_login_timeout_seconds})


def _default_identity(conn: Connection, spec: DatabaseSpec) -> dict[str, Any] | None:
    if conn.dialect.name != "mssql":
        return None  # cannot establish an identity: callers fail closed for reader-only sources
    row = conn.execute(text(IDENTITY_SQL)).mappings().first()
    return dict(row) if row is not None else None


def _cell(name: str, value: Any) -> Any:
    if _SECRET_COLUMN.search(name):
        return "[hidden]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<binary {len(bytes(value))} bytes>"
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, (decimal.Decimal, uuid.UUID)):
        return str(value)
    text_value = str(value)
    return text_value if len(text_value) <= MAX_CELL_CHARS else text_value[:MAX_CELL_CHARS] + "…"


class DatabaseExplorer:
    """The shared manager. Stateless apart from its settings, so there is nothing to keep open or to close."""

    def __init__(self, settings: Settings, *, engine_factory: EngineFactory | None = None,
                 identity_reader: IdentityReader | None = None) -> None:
        self._settings = settings
        self._engine_factory = engine_factory or _default_engine
        self._identity = identity_reader or _default_identity

    # ------------------------------------------------------------------ source description
    def source(self, spec: DatabaseSpec) -> dict[str, Any]:
        s = self._settings
        return {"key": spec.key, "database": spec.name, "role": spec.role, "label": spec.label, "description": spec.description,
                "reader_only": spec.reader_only,
                "is_configured_database": spec.name.lower() == s.db_name.lower(),  # DB_NAME, unchanged
                "recovery_allowlisted": spec.name.lower() in s.recovery_targets(),  # information only; never changed here
                "recovery_eligible": spec.name.lower().endswith("_test") and spec.name.lower() in s.recovery_targets()}

    # ------------------------------------------------------------------ connection (one short-lived connection per call)
    def _connect(self, spec: DatabaseSpec) -> tuple[Engine, Connection]:
        s = self._settings
        if spec.reader_only:
            if s.db_auth_mode != "windows":
                raise ExplorerError("refused", "This source requires Windows authentication as the read-only reader.")
            if not is_local_server(s.db_server):
                raise ExplorerError("refused", "This source is only available on a local SQL Server.")
        try:
            engine = self._engine_factory(s, spec)
        except DatabaseConfigError as exc:
            raise ExplorerError("misconfigured", str(exc)) from exc
        except (ImportError, SQLAlchemyError, OSError) as exc:
            raise ExplorerError("unavailable", "The SQL Server driver is not available.") from exc
        try:
            conn = engine.connect()
        except (SQLAlchemyError, OSError, ImportError) as exc:
            engine.dispose()
            raise ExplorerError("unavailable", "Could not connect to this database.") from exc
        try:
            self._verify(conn, spec)
        except BaseException:
            conn.close()
            engine.dispose()
            raise
        return engine, conn

    def _verify(self, conn: Connection, spec: DatabaseSpec) -> None:
        try:
            if conn.dialect.name == "mssql":
                actual = conn.execute(text("SELECT DB_NAME()")).scalar()
                if not isinstance(actual, str) or actual.lower() != spec.name.lower():
                    raise ExplorerError("refused", "The connection is not on the expected database.")
            else:
                conn.execute(text("SELECT 1"))
            if spec.reader_only:
                row = self._identity(conn, spec)
                result = evaluate_identity(row)
                if not result["ok"]:
                    raise ExplorerError("refused", "Not shown: this source is only available to the read-only dq_reader identity, "
                                                   "and the API is connected as a different login. Nothing was read.")
        except ExplorerError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise ExplorerError("unavailable", "The database could not be verified.") from exc

    def _with(self, spec: DatabaseSpec, fn: Callable[[Connection], Any]) -> Any:
        engine, conn = self._connect(spec)
        try:
            return fn(conn)
        except ExplorerError:
            raise
        except (SQLAlchemyError, OSError) as exc:
            raise ExplorerError("error", "The database request failed.") from exc
        finally:
            conn.close()
            engine.dispose()

    # ------------------------------------------------------------------ health
    def health(self, key: str) -> dict[str, Any]:
        spec = spec_for(key)
        out = {**self.source(spec), "status": "ok", "reason": None, "message": None, "login_ok": None}
        try:
            self._with(spec, lambda conn: None)
        except ExplorerError as exc:
            out.update(status=exc.code, reason=exc.code, message=exc.message)
        return out

    def health_all(self) -> list[dict[str, Any]]:
        """Every source, checked concurrently and independently (one failure never changes another's result)."""
        with ThreadPoolExecutor(max_workers=len(SPECS)) as pool:
            return list(pool.map(lambda sp: self.health(sp.key), SPECS))

    # ------------------------------------------------------------------ tables
    @staticmethod
    def _discover(conn: Connection) -> list[tuple[str, str]]:
        insp = inspect(conn)
        found: list[tuple[str, str]] = []
        for schema in sorted(insp.get_schema_names()):
            low = schema.lower()
            if low in SYSTEM_SCHEMAS or low.startswith("db_"):
                continue
            for name in sorted(insp.get_table_names(schema=schema)):
                found.append((schema, name))
        return found[:MAX_TABLES]

    def tables(self, key: str) -> dict[str, Any]:
        spec = spec_for(key)

        def run(conn: Connection) -> list[dict[str, Any]]:
            insp = inspect(conn)
            items = []
            for schema, name in self._discover(conn):
                entry: dict[str, Any] = {"schema": schema, "table": name, "columns": len(insp.get_columns(name, schema=schema)),
                                         "rows": None, "rows_error": None}
                try:
                    entry["rows"] = int(conn.execute(select(func.count()).select_from(sa_table(name, schema=schema))).scalar() or 0)
                except (SQLAlchemyError, OSError):
                    entry["rows_error"] = "count_failed"  # this table only; the rest of the listing is unaffected
                items.append(entry)
            return items

        items = self._with(spec, run)
        return {"source": self.source(spec), "items": items, "table_count": len(items), "truncated": len(items) >= MAX_TABLES}

    # ------------------------------------------------------------------ rows (paginated)
    def rows(self, key: str, schema: str, table: str, *, page: int = 1, page_size: int = DEFAULT_PAGE_SIZE) -> dict[str, Any]:
        spec = spec_for(key)
        if not (isinstance(page, int) and 1 <= page <= MAX_PAGE and isinstance(page_size, int) and 1 <= page_size <= MAX_PAGE_SIZE):
            raise ExplorerError("invalid_page", f"page must be 1..{MAX_PAGE} and page_size 1..{MAX_PAGE_SIZE}.")
        if not (_IDENT.match(schema or "") and _IDENT.match(table or "")):
            raise ExplorerError("invalid_name", "The schema or table name is not valid.")

        def run(conn: Connection) -> dict[str, Any]:
            if (schema, table) not in set(self._discover(conn)):  # only a name the server just listed is ever used
                raise ExplorerError("table_not_found", "No such table in this database.")
            insp = inspect(conn)
            names = [c["name"] for c in insp.get_columns(table, schema=schema)]
            if not names:
                raise ExplorerError("table_not_found", "No such table in this database.")
            pk = [c for c in (insp.get_pk_constraint(table, schema=schema).get("constrained_columns") or []) if c in names]
            order = pk or names  # a stable, deterministic order so pages never overlap
            tbl = sa_table(table, *[column(n) for n in names], schema=schema)
            total = int(conn.execute(select(func.count()).select_from(tbl)).scalar() or 0)
            stmt = select(*tbl.c).order_by(*[tbl.c[n] for n in order]).offset((page - 1) * page_size).limit(page_size)
            data = [{n: _cell(n, v) for n, v in zip(names, row)} for row in conn.execute(stmt).all()]
            return {"columns": names, "rows": data, "total": total, "order_by": order}

        result = self._with(spec, run)
        pages = max(1, -(-result["total"] // page_size))
        return {"source": self.source(spec), "schema": schema, "table": table, "page": page, "page_size": page_size,
                "page_count": pages, **result}
