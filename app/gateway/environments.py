"""Environment registry (Gateway stage G3; Phase 6 document 5 §4, D12, D26, INV-004, INV-005, INV-026).

The registry, not the proposer, decides what environment a target belongs to and whether a write to it is approved. The
agent supplies registry *names* only (Phase 6 document 5 §5); the class is always computed here.

* Environments are code-defined. Anything not listed is ``unknown``. An id that names production is ``production``.
* A database update is possible only for an exact (environment, database, schema, table) on ``WRITE_TARGET_ALLOWLIST``,
  restricted to the key columns and fields that entry permits. The allow-list is EMPTY by default (D12), so every database
  update resolves to ``non_production_unapproved`` and the Gateway blocks it. Adding an entry is a separate owner approval.
* Protected databases (the simulator, the Ecommerce database and SQL Server's system databases) can never be written,
  whatever the allow-list says. An allow-list entry that names one makes the whole registry invalid (fail closed).

Allow-list format (one entry per ``;``):  ``<environment_id>:<database>.<schema>.<table>:<key_column>:<field>|<field>...``
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping

PRODUCTION, APPROVED, UNAPPROVED, UNKNOWN = "production", "non_production_approved", "non_production_unapproved", "unknown"

# Never writable through the Gateway: dataops_sim must never be modified; Ecommerce writes are prohibited (INV-026, D26).
PROTECTED_DATABASES = frozenset({"dataops_sim", "dataops_ecommerce_demo", "master", "model", "msdb", "tempdb"})

_SQL = r"[A-Za-z_][A-Za-z0-9_]{0,127}"
_PRODUCTION_TOKENS = frozenset({"prod", "production", "prd", "live"})


def names_production(environment_id: str) -> bool:
    """An unregistered id that names production as a whole token (``prod-main``, ``eu.production``), not as part of a
    word (``sim-nonprod`` is not production; it is simply unknown)."""
    return any(token in _PRODUCTION_TOKENS for token in re.split(r"[-_.:]", environment_id.casefold()))
_ENTRY = re.compile(rf"^([A-Za-z0-9_.:-]{{1,64}}):({_SQL})\.({_SQL})\.({_SQL}):({_SQL}):({_SQL}(?:\|{_SQL}){{0,9}})$")


@dataclass(frozen=True)
class Environment:
    environment_id: str
    environment_class: str            # production | non_production (writes still need an allow-list entry)
    server_ref: str | None = None
    description: str = ""


@dataclass(frozen=True)
class WriteTarget:
    environment_id: str
    database: str
    schema: str
    table: str
    key_column: str
    fields: frozenset[str]


@dataclass(frozen=True)
class Resolution:
    environment_id: str
    environment_class: str
    server_ref: str | None
    target: WriteTarget | None
    reasons: tuple[str, ...] = ()
    protected_database: bool = False

    @property
    def approved(self) -> bool:
        return self.environment_class == APPROVED and self.target is not None and not self.reasons


# Code-defined environments. Neither non-production entry has an approved write target until the allow-list names one.
BUILTIN_ENVIRONMENTS: dict[str, Environment] = {
    "sim-local": Environment("sim-local", "non_production", "local", "Local SQL Server simulator (dataops_sim is protected)"),
    "demo-test": Environment("demo-test", "non_production", "local", "Recovery test database dataops_demo_test"),
    "sim-test": Environment("sim-test", "non_production", "local", "Recovery test database dataops_sim_test (first real remediation target)"),
    "ecommerce-demo": Environment("ecommerce-demo", "non_production", "local", "Ecommerce demo database (read-only, INV-026)"),
}


class RegistryConfigError(ValueError):
    """The write allow-list is malformed or names a protected database. The registry then approves nothing."""


@dataclass(frozen=True)
class EnvironmentRegistry:
    environments: Mapping[str, Environment] = field(default_factory=lambda: dict(BUILTIN_ENVIRONMENTS))
    write_targets: tuple[WriteTarget, ...] = ()
    config_error: str | None = None

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> "EnvironmentRegistry":
        try:
            targets = parse_allowlist(environ.get("WRITE_TARGET_ALLOWLIST", ""), BUILTIN_ENVIRONMENTS)
        except RegistryConfigError as exc:
            return cls(write_targets=(), config_error=str(exc))
        return cls(write_targets=targets)

    def resolve(self, *, environment_id: str, database: str, schema: str, table: str,
                key_column: str, fields: frozenset[str] | set[str]) -> Resolution:
        if self.config_error:
            return Resolution(environment_id, UNKNOWN, None, None, ("registry_invalid",))
        env = self.environments.get(environment_id)
        if env is None:
            cls_ = PRODUCTION if names_production(environment_id) else UNKNOWN
            return Resolution(environment_id, cls_, None, None,
                              ("production_target",) if cls_ == PRODUCTION else ("environment_unknown",))
        if env.environment_class == PRODUCTION:
            return Resolution(environment_id, PRODUCTION, env.server_ref, None, ("production_target",))
        if database.casefold() in PROTECTED_DATABASES:
            return Resolution(environment_id, UNAPPROVED, env.server_ref, None, ("protected_database",), protected_database=True)
        entry = next((t for t in self.write_targets if (t.environment_id, t.database, t.schema, t.table)
                      == (environment_id, database, schema, table)), None)
        if entry is None:
            return Resolution(environment_id, UNAPPROVED, env.server_ref, None, ("target_not_approved",))
        reasons: list[str] = []
        if key_column != entry.key_column:
            reasons.append("key_column_not_permitted")
        if not set(fields) <= entry.fields:
            reasons.append("fields_not_permitted")
        return Resolution(environment_id, APPROVED, env.server_ref, entry, tuple(reasons))


def parse_allowlist(text: str, environments: Mapping[str, Environment]) -> tuple[WriteTarget, ...]:
    entries: list[WriteTarget] = []
    for raw in (text or "").split(";"):
        item = raw.strip()
        if not item:
            continue
        m = _ENTRY.match(item)
        if m is None:
            raise RegistryConfigError("malformed_allowlist_entry")
        env_id, db, schema, table, key, fields = m.groups()
        env = environments.get(env_id)
        if env is None or env.environment_class == PRODUCTION or names_production(env_id):
            raise RegistryConfigError("allowlist_names_unknown_or_production_environment")
        if db.casefold() in PROTECTED_DATABASES:
            raise RegistryConfigError("allowlist_names_protected_database")
        field_set = frozenset(fields.split("|"))
        if key in field_set:
            raise RegistryConfigError("allowlist_permits_key_change")
        entries.append(WriteTarget(env_id, db, schema, table, key, field_set))
    return tuple(entries)
