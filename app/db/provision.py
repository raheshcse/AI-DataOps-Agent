"""Reproducible, non-destructive provisioning of the four DataOps databases.

* PLAN is read-only: it inspects what exists and lists what ``apply`` WOULD do.
* APPLY only ever creates what is missing: a database that does not exist, tables that do not exist, and baseline/sample
  data in a database that has none. It never drops, truncates, deletes, overwrites or re-seeds existing data, and it
  refuses (reports a conflict) instead of guessing.
* The databases are the four fixed sources of the Database Explorer (``app.db.explorer.SPECS``); no other name is accepted.
* The three simulator databases use the existing schema (``app.db.schema``) and the existing seeding service. The
  Ecommerce database uses the structure in ``app.db.ecommerce_schema`` and either synthetic sample data or nothing
  (the original Olist import stays a separate, explicit step).
* Nothing here touches governance, approvals, the ledger or ``RECOVERY_TARGET_ALLOWLIST``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import insert, inspect, select, func, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings
from app.db.connection import connection_safety_problems, make_engine
from app.db.ecommerce_schema import ECOMMERCE_TABLE_NAMES, ecommerce_metadata, ecommerce_tables
from app.db.explorer import SPECS, DatabaseSpec, spec_for
from app.db.repository import SqlRepository
from app.db.safety import UnsafeTarget
from app.db.schema import TABLE_NAMES, metadata as sim_metadata
from app.ecommerce.synthetic import generate_synthetic
from app.simulation.runlog import RunLogStore
from app.simulation.service import SeedConflict, SimulationService

SIM_KEYS = ("sim", "sim_test", "demo_test")
ECOMMERCE_KEY = "ecommerce"
ECOMMERCE_MODES = ("synthetic", "olist", "none")
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


class Provisioner(Protocol):
    """How databases are found, created and opened. SQL Server in production; SQLite files in the tests."""

    def database_exists(self, name: str) -> bool: ...
    def create_database(self, name: str) -> None: ...
    def engine(self, name: str) -> Engine: ...


class SqlServerProvisioner:
    """Uses the existing connection builder. ``use_configured_auth`` selects DB_AUTH_MODE instead of Windows authentication."""

    def __init__(self, settings: Settings, *, use_configured_auth: bool = False) -> None:
        self._s, self._admin = settings, not use_configured_auth

    def engine(self, name: str) -> Engine:
        return make_engine(self._s, database=name, admin=self._admin)

    def database_exists(self, name: str) -> bool:
        with self.engine("master").connect() as conn:
            return bool(conn.execute(text("SELECT COUNT(*) FROM sys.databases WHERE name = :n"), {"n": name}).scalar_one())

    def create_database(self, name: str) -> None:
        if not _NAME.match(name):  # the name is one of the four fixed constants; this is defence in depth
            raise UnsafeTarget("Refusing: invalid database name.")
        with self.engine("master").connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f"CREATE DATABASE [{name}]"))


@dataclass
class DbPlan:
    key: str
    database: str
    role: str
    exists: bool = False
    tables_present: list[str] = field(default_factory=list)
    tables_missing: list[str] = field(default_factory=list)
    rows: dict[str, int] = field(default_factory=dict)
    actions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    status: str = "planned"  # planned | up_to_date | applied | conflict | error | skipped
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "database": self.database, "role": self.role, "exists": self.exists, "status": self.status,
                "tables_present": len(self.tables_present), "tables_missing": len(self.tables_missing),
                "rows": sum(self.rows.values()), "actions": list(self.actions), "notes": list(self.notes), "detail": self.detail}


def assert_provisioning_allowed(settings: Settings) -> None:
    if settings.app_env == "production":
        raise UnsafeTarget("Refusing: APP_ENV=production. Provisioning is for development, test and demo environments.")
    problems = connection_safety_problems(settings)
    if problems:
        raise UnsafeTarget("Refusing: unsafe connection settings. " + " ".join(problems))


def _expected(spec: DatabaseSpec) -> list[str]:
    return list(ECOMMERCE_TABLE_NAMES) if spec.key == ECOMMERCE_KEY else list(TABLE_NAMES)


def _row_counts(engine: Engine, tables: list[str]) -> dict[str, int]:
    from sqlalchemy import table as sa_table
    with engine.connect() as conn:
        return {t: int(conn.execute(select(func.count()).select_from(sa_table(t))).scalar() or 0) for t in tables}


def plan_database(provisioner: Provisioner, spec: DatabaseSpec, *, ecommerce_data: str = "synthetic") -> DbPlan:
    """Read-only. Never creates, alters or writes anything."""
    if ecommerce_data not in ECOMMERCE_MODES:
        raise UnsafeTarget("Refusing: unknown Ecommerce data mode.")
    plan = DbPlan(spec.key, spec.name, spec.role)
    plan.exists = provisioner.database_exists(spec.name)
    expected = _expected(spec)
    is_ecom = spec.key == ECOMMERCE_KEY
    olist = is_ecom and ecommerce_data == "olist"
    if not plan.exists:
        plan.actions.append("create database")
        plan.tables_missing = [] if olist else expected
        if olist:
            plan.notes.append("tables are created by the Olist import (scripts.import_olist_dataset), which needs the CSV files")
        else:
            plan.actions.append("create tables")
        if not is_ecom:
            plan.actions.append("seed deterministic baseline")
        elif ecommerce_data == "synthetic":
            plan.actions.append("load SYNTHETIC sample data")
        return plan
    engine = provisioner.engine(spec.name)
    try:
        present = set(inspect(engine).get_table_names())
        plan.tables_present = [t for t in expected if t in present]
        plan.tables_missing = [t for t in expected if t not in present]
        plan.rows = _row_counts(engine, plan.tables_present) if plan.tables_present else {}
        extra = sorted(present - set(expected))
        if extra:
            plan.notes.append(f"{len(extra)} other table(s) exist and will not be touched")
        if is_ecom:
            if plan.tables_missing and not olist:
                plan.actions.append("create missing tables")
            if ecommerce_data == "synthetic":
                if sum(plan.rows.values()) == 0:
                    plan.actions.append("load SYNTHETIC sample data")
                else:
                    plan.notes.append("tables already contain data: no sample data will be loaded")
            if olist and not plan.tables_present:
                plan.notes.append("tables are created by the Olist import (scripts.import_olist_dataset)")
        else:
            if plan.tables_missing:
                plan.actions.append("create missing tables")
            seeded = bool(plan.tables_present) and "sim_state" in plan.tables_present and SqlRepository(engine).get_state() is not None
            if not seeded:
                if sum(plan.rows.values()) > 0:
                    plan.notes.append("data exists without a baseline marker: it will NOT be seeded over (conflict)")
                    plan.status = "conflict"
                else:
                    plan.actions.append("seed deterministic baseline")
    finally:
        engine.dispose()
    if not plan.actions and plan.status == "planned":
        plan.status = "up_to_date"
    return plan


def plan_all(provisioner: Provisioner, keys: list[str] | None = None, *, ecommerce_data: str = "synthetic") -> list[DbPlan]:
    plans: list[DbPlan] = []
    for spec in SPECS:
        if keys and spec.key not in keys:
            continue
        try:
            plans.append(plan_database(provisioner, spec, ecommerce_data=ecommerce_data))
        except UnsafeTarget:
            raise
        except (SQLAlchemyError, OSError) as exc:  # one database failing never stops the others
            p = DbPlan(spec.key, spec.name, spec.role, status="error", detail=type(exc).__name__)
            plans.append(p)
    return plans


def _seed_sim(engine: Engine, settings: Settings, log_dir: Path) -> str:
    service = SimulationService(SqlRepository(engine), RunLogStore(log_dir), seed=settings.sim_seed,
                                freshness_threshold_minutes=settings.freshness_threshold_minutes)
    return service.seed()


def _load_synthetic(engine: Engine) -> int:
    data = generate_synthetic()
    total = 0
    with engine.begin() as conn:
        for name in ECOMMERCE_TABLE_NAMES:
            rows = data[name]
            if rows:
                conn.execute(insert(ecommerce_tables[name]), rows)
                total += len(rows)
    return total


def apply_database(provisioner: Provisioner, spec: DatabaseSpec, settings: Settings, *, ecommerce_data: str = "synthetic",
                   log_dir: Path | None = None) -> DbPlan:
    """Create only what is missing, then report. Re-planning afterwards shows what remains (nothing, when it worked)."""
    plan = plan_database(provisioner, spec, ecommerce_data=ecommerce_data)
    if not plan.actions:
        if plan.status == "planned":
            plan.status = "up_to_date"
        return plan
    done: list[str] = []
    try:
        if not plan.exists:
            provisioner.create_database(spec.name)
            done.append("created database")
        engine = provisioner.engine(spec.name)
        try:
            if spec.key == ECOMMERCE_KEY:
                if ecommerce_data != "olist":
                    ecommerce_metadata.create_all(engine, checkfirst=True)
                    done.append("created missing tables")
                if ecommerce_data == "synthetic" and sum(_row_counts(engine, list(ECOMMERCE_TABLE_NAMES)).values()) == 0:
                    done.append(f"loaded {_load_synthetic(engine)} SYNTHETIC sample rows")
            else:
                sim_metadata.create_all(engine, checkfirst=True)
                done.append("created missing tables")
                if "seed deterministic baseline" in plan.actions:
                    try:
                        done.append(_seed_sim(engine, settings, log_dir or Path(settings.sim_log_dir)))
                    except SeedConflict as exc:
                        plan.status, plan.detail = "conflict", str(exc)[:200]
        finally:
            engine.dispose()
    except (SQLAlchemyError, OSError) as exc:
        plan.status, plan.detail = "error", type(exc).__name__ + " (see the database error log; no values shown)"
    if plan.status == "planned":
        plan.status = "applied"
    plan.notes.extend(done)
    return plan


def apply_all(provisioner: Provisioner, settings: Settings, keys: list[str] | None = None, *, ecommerce_data: str = "synthetic",
              log_dir: Path | None = None) -> list[DbPlan]:
    assert_provisioning_allowed(settings)
    results: list[DbPlan] = []
    for spec in SPECS:
        if keys and spec.key not in keys:
            continue
        try:
            results.append(apply_database(provisioner, spec, settings, ecommerce_data=ecommerce_data, log_dir=log_dir))
        except (SQLAlchemyError, OSError) as exc:
            results.append(DbPlan(spec.key, spec.name, spec.role, status="error", detail=type(exc).__name__))
    return results


def render(plans: list[DbPlan], *, applied: bool) -> str:
    lines = [("SETUP REPORT" if applied else "SETUP PLAN (read-only: nothing was changed)"), ""]
    for p in plans:
        lines.append(f"[{p.status.upper():10}] {p.database}  ({p.role})  exists={p.exists}")
        if p.tables_present or p.tables_missing:
            lines.append(f"             tables present={len(p.tables_present)} missing={len(p.tables_missing)} rows={sum(p.rows.values())}")
        for a in p.actions:
            lines.append(f"             {'would' if not applied else 'planned'}: {a}")
        for n in p.notes:
            lines.append(f"             note: {n}")
        if p.detail:
            lines.append(f"             detail: {p.detail}")
    if not applied:
        lines += ["", "To apply: python -m scripts.db_setup --apply   (creates only what is missing; never drops or overwrites)"]
    return "\n".join(lines)


__all__ = ["DbPlan", "Provisioner", "SqlServerProvisioner", "assert_provisioning_allowed", "plan_database", "plan_all",
           "apply_database", "apply_all", "render", "SIM_KEYS", "ECOMMERCE_KEY", "ECOMMERCE_MODES", "spec_for"]
