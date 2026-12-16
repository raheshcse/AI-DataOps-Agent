"""Restricted SQL Server write and read-only verification adapters (Phase 7, governed remediation).

These implement the EXISTING ``WriteAdapter`` and ``Verifier`` interfaces. They are not agent tools, not MCP tools and not an
SQL engine. They are reachable only from ``GovernedExecutionService`` after the compiled VSL gates, with a sealed single-use
grant, and they can do exactly one thing each:

* ``SqlServerWriteAdapter.apply``: the fixed template ``update_keyed_rows_with_expected_before_v1`` against an allow-listed
  table. Identifiers come only from the validated plan AND must equal an entry of the server-side write allow-list; every
  value is a bound parameter. There is no code path that accepts SQL text.
* ``SqlServerVerifier``: read-only re-reads of the exact keys, on its own connection and its own login.

Safety properties (each is tested with a fake DB-API connection against THIS production code):

* the grant seal, plan digest, template, expiry, target and field allow-list are checked BEFORE the grant is redeemed;
* the live connection must be the planned database, the configured login, with no impersonation, no sysadmin / db_owner and
  no table-level UPDATE, INSERT or DELETE (the writer's grant is meant to be column-level UPDATE only);
* rows are locked (UPDLOCK, ROWLOCK, HOLDLOCK) inside one transaction, must exist exactly once and hold the approved
  expected-before values; each UPDATE repeats the expected-before predicate and must affect exactly one row;
* any mismatch rolls back; the commit is refused when the budget is spent or the Gateway has already given up on this
  execution (``ExecutionBudget.cancel``), so a timed-out execution does not commit late (late-commit fencing);
* an error during COMMIT is an unknown outcome and is raised, never reported as success or failure: the Gateway records it
  as UNCERTAIN and nothing retries it;
* nothing returned or raised carries SQL text, a driver message, a credential or connection details.

Authentication is Windows integrated only (no SQL authentication, no password, ``TrustServerCertificate=no``). No account or
grant is created here, and the production wiring keeps these adapters inactive until every prerequisite is configured.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
import logging
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from app.gateway.environments import PROTECTED_DATABASES, WriteTarget
from app.gateway.execution import (TEMPLATE_ID, ExecutionBudget, ExecutorResult, GrantRejected, GrantSigner, GrantVerifier, StatementPlan,
                                   WriterUnavailable)
from app.gateway.real import FORBIDDEN_WRITER_IDENTITIES, RealWritePrerequisites
from app.gateway.verification import (FAILED, PASSED, TargetRef, VerificationRequest, VerifierReport, VerifierUnavailable,
                                      row_digest)

log = logging.getLogger("app.writer.sqlserver")

Connect = Callable[[str], Any]          # database name -> DB-API connection (autocommit off)
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
MAX_KEYS = 25                           # D21 hard cap; the Gateway has already refused more, this is defence in depth
ACTIVATION_ENV = "WRITER_ACTIVATION_APPROVAL"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def _bare(login: str) -> str:
    return (login or "").split("\\")[-1].casefold()


def _q(name: str) -> str:
    """Bracket-quote an identifier that has already matched the strict name pattern."""
    if not isinstance(name, str) or not _NAME.match(name):
        raise GrantRejected("identifier_invalid")
    return "[" + name + "]"


# ============================================================================================ connection (no secrets)
@dataclass(frozen=True)
class SqlServerSettings:
    server: str
    driver: str = "ODBC Driver 18 for SQL Server"
    login_timeout_seconds: int = 5
    query_timeout_seconds: int = 10

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> "SqlServerSettings | None":
        server = (environ.get("GATEWAY_SQL_SERVER") or "").strip()
        if not server:
            return None
        return cls(server, (environ.get("GATEWAY_SQL_DRIVER") or "ODBC Driver 18 for SQL Server").strip())


def integrated_connect(settings: SqlServerSettings) -> Connect:
    """A connect function using Windows integrated authentication only. pyodbc is imported lazily so machines without an ODBC
    driver (and the offline tests) work. The returned connection string never contains a user name or password."""
    from app.db.connection import is_local_server

    if not is_local_server(settings.server):
        raise WriterUnavailable("sql_server_not_local")

    def connect(database: str) -> Any:
        if not _NAME.match(database) or database.casefold() in PROTECTED_DATABASES:
            raise WriterUnavailable("database_not_permitted")
        import pyodbc  # noqa: PLC0415 - lazy on purpose

        text = ";".join((f"DRIVER={{{settings.driver}}}", f"SERVER={settings.server}", f"DATABASE={database}",
                         "Encrypt=yes", "TrustServerCertificate=no", "Trusted_Connection=yes")) + ";"
        conn = pyodbc.connect(text, autocommit=False, timeout=settings.login_timeout_seconds)
        conn.timeout = settings.query_timeout_seconds
        return conn

    return connect


# ============================================================================================ shared helpers
_IDENTITY_SQL = ("SELECT DB_NAME(), ORIGINAL_LOGIN(), SUSER_SNAME(), IS_SRVROLEMEMBER('sysadmin'), IS_MEMBER('db_owner'), "
                 "HAS_PERMS_BY_NAME(?, 'OBJECT', 'UPDATE'), HAS_PERMS_BY_NAME(?, 'OBJECT', 'INSERT'), "
                 "HAS_PERMS_BY_NAME(?, 'OBJECT', 'DELETE')")


def _object_name(target: WriteTarget | TargetRef) -> str:
    return f"{target.schema}.{target.table}"


def _inspect_connection(cur: Any, target: WriteTarget | TargetRef, *, expected_login: str, writer: bool) -> str | None:
    """None when the live connection is acceptable, otherwise a closed reason code. Reads only server metadata."""
    obj = _object_name(target)
    cur.execute(_IDENTITY_SQL, (obj, obj, obj))
    row = cur.fetchone()
    if row is None or len(row) < 8:
        return "identity_unreadable"
    db, original, effective, sysadmin, owner, can_update, can_insert, can_delete = row[:8]
    if str(db).casefold() != target.database.casefold():
        return "live_target_mismatch"
    if original != effective:
        return "impersonation_detected"
    if _bare(original) != _bare(expected_login) or _bare(original) in FORBIDDEN_WRITER_IDENTITIES:
        return "login_mismatch"
    if sysadmin == 1 or owner == 1:
        return "login_too_privileged"
    if can_insert == 1 or can_delete == 1:
        return "login_has_insert_or_delete"
    if writer and can_update == 1:
        return "writer_has_table_level_update"   # only column-level UPDATE on the permitted columns is acceptable
    if not writer and can_update == 1:
        return "verifier_can_write"
    return None


def _safe_close(conn: Any) -> None:
    try:
        conn.close()
    except Exception:  # noqa: BLE001
        pass


def _same(row_value: Any, expected: Any) -> bool:
    if isinstance(expected, bool):          # BIT columns come back as bool or 0/1; compare as booleans only
        return row_value in (expected, int(expected)) and not isinstance(row_value, str)
    if isinstance(row_value, Decimal) and isinstance(expected, str):          # money columns: the plan carries exact decimal text
        try:
            return row_value == Decimal(expected)
        except InvalidOperation:
            return False
    return row_value == expected


# ============================================================================================ writer
class SqlServerWriteAdapter:
    """The restricted real writer. ``readiness()`` is non-empty (so the Gateway blocks at G7, before anything is spent)
    until the writer identity, grants approval, infrastructure approval, an approved target, a configured connection and an
    explicit activation reference are all present."""

    def __init__(self, *, connect: Connect | None, signer: "GrantSigner | GrantVerifier", targets: Sequence[WriteTarget],
                 prerequisites: RealWritePrerequisites, activation: str = "",
                 clock: Callable[[], datetime] | None = None, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.connect, self.signer, self.targets = connect, signer, tuple(targets)
        self.prerequisites, self.activation = prerequisites, (activation or "").strip()
        self.identity = prerequisites.writer_identity or "writer-unconfigured"
        self._clock, self._monotonic = clock or (lambda: datetime.now(timezone.utc)), monotonic

    def readiness(self) -> tuple[str, ...]:
        out = list(self.prerequisites.missing())
        if self.connect is None:
            out.append("writer_connection_not_configured")
        if not self.activation:
            out.append("real_writer_not_activated")
        return tuple(out)

    def apply(self, grant: Mapping[str, Any], plan: StatementPlan, *, redeem: Callable[[str], bool],
              budget: ExecutionBudget) -> ExecutorResult:
        if self.readiness():
            raise WriterUnavailable("writer_not_ready")
        # ---- everything below is checked BEFORE the grant is redeemed: a refusal here provably had no effect
        if not self.signer.verify(grant):
            raise GrantRejected("grant_seal_invalid")
        if grant.get("plan_digest") != plan.digest:
            raise GrantRejected("plan_digest_mismatch")
        if plan.template_id != TEMPLATE_ID:
            raise GrantRejected("template_not_supported")
        try:
            if self._clock() >= _parse(str(grant.get("expires_at"))):
                raise GrantRejected("grant_expired")
        except ValueError as exc:
            raise GrantRejected("grant_expiry_invalid") from exc
        target = self._target(plan)
        keys = plan.key_values
        if not 1 <= len(keys) <= MAX_KEYS or len(set(keys)) != len(keys):
            raise GrantRejected("key_count_invalid")
        fields = tuple(sorted(plan.new_values))
        if not fields or not set(fields) <= target.fields or plan.key_column in fields:
            raise GrantRejected("fields_not_permitted")
        if set(plan.expected_before) != set(keys) or any(set(v) != set(fields) for v in plan.expected_before.values()):
            raise GrantRejected("expected_before_incomplete")
        lock_sql = _lock_read_sql(target, fields)       # also validates every identifier
        for key in keys:
            _update_sql(target, fields, plan.expected_before[key])
        try:
            conn = self.connect(plan.database)  # type: ignore[misc]
        except WriterUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise WriterUnavailable("writer_connection_failed") from exc
        try:
            cur = conn.cursor()
            refusal = _inspect_connection(cur, target, expected_login=self.prerequisites.writer_identity, writer=True)
            conn.rollback()
        except Exception as exc:  # noqa: BLE001
            _safe_close(conn)
            raise WriterUnavailable("writer_identity_check_failed") from exc
        if refusal is not None:
            _safe_close(conn)
            raise GrantRejected(refusal)
        if not redeem(str(grant["grant_id"])):
            _safe_close(conn)
            raise GrantRejected("grant_not_redeemable")
        # ---- the grant is spent from here on. Every outcome below is typed; an unknown one is raised.
        started = _now()
        began = self._monotonic()
        try:
            return self._transaction(conn, target, lock_sql, plan, fields, budget, began, started)
        finally:
            _safe_close(conn)

    # ------------------------------------------------------------------------------------------
    def _target(self, plan: StatementPlan) -> WriteTarget:
        match = next((t for t in self.targets if (t.environment_id, t.database, t.schema, t.table, t.key_column)
                      == (plan.environment_id, plan.database, plan.schema, plan.table, plan.key_column)), None)
        if match is None or match.database.casefold() in PROTECTED_DATABASES:
            raise GrantRejected("target_not_allowlisted")
        return match

    def _transaction(self, conn: Any, target: WriteTarget, lock_sql: str, plan: StatementPlan, fields: tuple[str, ...], budget: ExecutionBudget,
                     began: float, started: str) -> ExecutorResult:
        def done(status: str, rows: int, reason: str) -> ExecutorResult:
            return ExecutorResult(status, rows, reason, self.identity, started, _now())

        def roll_back(reason: str) -> ExecutorResult:
            try:
                conn.rollback()
            except Exception as exc:  # noqa: BLE001 - cannot prove the rollback: the outcome is unknown, never "failed"
                raise RuntimeError("rollback_failed") from exc
            return done("rolled_back", 0, reason)

        try:
            cur = conn.cursor()
            cur.execute("SET XACT_ABORT ON")
            cur.execute(f"SET LOCK_TIMEOUT {max(1, int(budget.lock_timeout_seconds * 1000))}")
            for key in plan.key_values:
                cur.execute(lock_sql, (key,))
                found = cur.fetchall()
                if len(found) != 1:
                    return roll_back("key_not_unique_or_missing")
                expected = plan.expected_before[key]
                if any(not _same(value, expected[f]) for value, f in zip(found[0], fields)):
                    return roll_back("expected_before_mismatch")
            total = 0
            for key in plan.key_values:
                cur.execute(_update_sql(target, fields, plan.expected_before[key]), _update_params(plan, fields, key))
                if cur.rowcount != 1:
                    return roll_back("row_count_mismatch")
                total += 1
            if total != len(plan.key_values):
                return roll_back("row_count_mismatch")
            if budget.cancel.is_set():                                   # the Gateway already gave up on this execution
                return roll_back("fenced_after_timeout")
            if self._monotonic() - began > budget.total_seconds:        # the budget is spent: refuse to commit late
                return roll_back("budget_exceeded_before_commit")
        except GrantRejected:
            raise
        except RuntimeError:
            raise
        except Exception as exc:  # noqa: BLE001 - before COMMIT: a statement error or lock timeout. Closed code only.
            log.info("write statement failed before commit", extra={"error": type(exc).__name__})
            return roll_back("lock_timeout" if "timeout" in str(exc).casefold() else "statement_error")
        conn.commit()          # an exception here propagates: the Gateway settles it as UNCERTAIN and never retries
        return done("committed", total, "ok")


def _update_params(plan: StatementPlan, fields: tuple[str, ...], key: str) -> tuple[Any, ...]:
    params: list[Any] = [plan.new_values[f] for f in fields]
    params.append(key)
    params.extend(plan.expected_before[key][f] for f in fields if plan.expected_before[key][f] is not None)
    return tuple(params)


def _lock_read_sql(target: WriteTarget, fields: tuple[str, ...]) -> str:
    """Fixed shape: lock and read the exact row. Only validated, bracket-quoted identifiers are formatted into it."""
    table = f"{_q(target.schema)}.{_q(target.table)}"
    return (f"SELECT {', '.join(_q(f) for f in fields)} FROM {table} WITH (UPDLOCK, ROWLOCK, HOLDLOCK) "
            f"WHERE {_q(target.key_column)} = ?")


def _update_sql(target: WriteTarget, fields: tuple[str, ...], expected_row: Mapping[str, Any]) -> str:
    """Fixed shape: the permitted columns only, one exact key, and the expected-before predicate on every changed column.
    A NULL expectation uses IS NULL, so no NULL is ever bound to an equality."""
    table = f"{_q(target.schema)}.{_q(target.table)}"
    sets = ", ".join(f"{_q(f)} = ?" for f in fields)
    guard = " AND ".join(f"{_q(f)} IS NULL" if expected_row[f] is None else f"{_q(f)} = ?" for f in fields)
    return f"UPDATE {table} SET {sets} WHERE {_q(target.key_column)} = ? AND {guard}"


# ============================================================================================ verifier
class SqlServerVerifier:
    """Read-only independent verifier. It receives the EXPECTED state from the Gateway, never the writer's result, and
    reads the exact keys on its own connection under its own login. It refuses to run if that login could write."""

    def __init__(self, *, connect: Connect | None, targets: Sequence[WriteTarget], identity: str, writer_identity: str,
                 approval: str = "") -> None:
        self.connect, self.targets = connect, tuple(targets)
        self.identity = (identity or "").strip() or "verifier-unconfigured"
        self._configured, self._writer, self._approval = (identity or "").strip(), (writer_identity or "").strip(), (approval or "").strip()

    def readiness(self) -> tuple[str, ...]:
        out: list[str] = []
        if not self._configured:
            out.append("verifier_identity_not_approved")
        elif _bare(self._configured) in FORBIDDEN_WRITER_IDENTITIES:
            out.append("verifier_identity_forbidden")
        elif self._writer and _bare(self._configured) == _bare(self._writer):
            out.append("verifier_not_independent_of_writer")
        if not self._approval:
            out.append("verifier_identity_not_approved")
        if self.connect is None:
            out.append("verifier_connection_not_configured")
        if not self.targets:
            out.append("write_target_not_approved")
        return tuple(dict.fromkeys(out))

    # ------------------------------------------------------------------------------------------
    def _open(self, target: TargetRef) -> tuple[Any, Any, WriteTarget]:
        if self.readiness():
            raise VerifierUnavailable("verifier_not_ready")
        entry = next((t for t in self.targets if (t.environment_id, t.database, t.schema, t.table)
                      == (target.environment_id, target.database, target.schema, target.table)), None)
        if entry is None or entry.database.casefold() in PROTECTED_DATABASES:
            raise VerifierUnavailable("verifier_target_mismatch")
        try:
            conn = self.connect(target.database)  # type: ignore[misc]
        except Exception as exc:  # noqa: BLE001
            raise VerifierUnavailable("verifier_connection_failed") from exc
        try:
            cur = conn.cursor()
            refusal = _inspect_connection(cur, entry, expected_login=self._configured, writer=False)
        except Exception as exc:  # noqa: BLE001
            _safe_close(conn)
            raise VerifierUnavailable("verifier_identity_check_failed") from exc
        if refusal is not None:
            _safe_close(conn)
            raise VerifierUnavailable("verifier_" + refusal)
        return conn, cur, entry

    @staticmethod
    def _read(cur: Any, entry: WriteTarget, key: str) -> list[dict[str, Any]]:
        sql = f"SELECT * FROM {_q(entry.schema)}.{_q(entry.table)} WHERE {_q(entry.key_column)} = ?"
        cur.execute(sql, (key,))
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    def probe(self, target: TargetRef, key_column: str, keys: tuple[str, ...], permitted: frozenset[str]) -> dict[str, str]:
        conn, cur, entry = self._open(target)
        try:
            if key_column != entry.key_column:
                raise VerifierUnavailable("verifier_target_mismatch")
            out: dict[str, str] = {}
            for key in keys:
                found = self._read(cur, entry, key)
                out[key] = (row_digest({c: v for c, v in found[0].items() if c not in permitted}) if len(found) == 1 else "missing")
            return out
        except VerifierUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VerifierUnavailable("verifier_read_failed") from exc
        finally:
            _safe_close(conn)

    def check(self, request: VerificationRequest) -> VerifierReport:
        conn, cur, entry = self._open(request.target)
        try:
            if request.key_column != entry.key_column:
                raise VerifierUnavailable("verifier_target_mismatch")
            permitted = frozenset(request.expected_after)
            findings: list[str] = []
            applied = absent = 0
            image: list[Any] = []
            for key in request.keys:
                found = self._read(cur, entry, key)
                if len(found) != 1:
                    findings.append("key_missing" if not found else "key_duplicated")
                    continue
                row = found[0]
                now_values = {f: row.get(f) for f in permitted}
                other = row_digest({c: v for c, v in row.items() if c not in permitted})
                image.append([key, now_values, other])
                if all(_same(now_values[f], request.expected_after[f]) for f in permitted):
                    applied += 1
                elif all(_same(now_values[f], request.expected_before.get(key, {}).get(f, object())) for f in permitted):
                    absent += 1
                    findings.append("field_not_updated")
                else:
                    findings.append("field_unexpected_value")
                if other != request.other_digest_before.get(key):
                    findings.append("other_columns_changed")
            n = len(request.keys)
            effect = "applied" if applied == n else "absent" if absent == n else "partial" if applied else "other"
            digest = hashlib.sha256(json.dumps(image, sort_keys=True, default=str).encode()).hexdigest()
            return VerifierReport(PASSED if not findings else FAILED, tuple(dict.fromkeys(findings)), digest, n,
                                  self.identity, effect, _now())
        except VerifierUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VerifierUnavailable("verifier_read_failed") from exc
        finally:
            _safe_close(conn)


# ============================================================================================ separate-process verifier
class SubprocessVerifier:
    """Runs ``SqlServerVerifier`` in a child process so it can run under a DIFFERENT Windows identity than the worker (with
    integrated authentication, one process has exactly one SQL identity). ``command`` is a fixed argument list configured by
    the owner (for example a launcher that starts ``python -m app.writer.sqlserver verify`` as the verifier account). No shell
    is used, the request is JSON on stdin, and the wait is bounded; a timeout or any fault is "unavailable", never a pass."""

    def __init__(self, command: Sequence[str], *, identity: str, writer_identity: str, approval: str = "",
                 timeout_seconds: float = 20.0, targets: Sequence[WriteTarget] = ()) -> None:
        self.command, self.timeout = tuple(command), timeout_seconds
        self.identity = (identity or "").strip() or "verifier-unconfigured"
        self._configured, self._writer, self._approval, self._targets = (identity or "").strip(), writer_identity, approval, tuple(targets)

    def readiness(self) -> tuple[str, ...]:
        out = SqlServerVerifier(connect=lambda _db: None, targets=self._targets, identity=self._configured,
                                writer_identity=self._writer, approval=self._approval).readiness()
        if not self.command:
            out = out + ("verifier_command_not_configured",)
        return out

    def _call(self, op: str, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if self.readiness():
            raise VerifierUnavailable("verifier_not_ready")
        try:
            done = subprocess.run(list(self.command), input=json.dumps({"op": op, **payload}, default=str), capture_output=True,
                                  text=True, timeout=self.timeout, shell=False, check=False)  # noqa: S603
        except subprocess.TimeoutExpired as exc:
            raise VerifierUnavailable("verifier_timeout") from exc
        except OSError as exc:
            raise VerifierUnavailable("verifier_process_unavailable") from exc
        try:
            answer = json.loads(done.stdout)
        except ValueError as exc:
            raise VerifierUnavailable("verifier_process_failed") from exc
        if done.returncode != 0 or not isinstance(answer, dict) or "error" in answer:
            code = str(answer.get("error")) if isinstance(answer, dict) and re.fullmatch(r"[a-z_]{1,64}", str(answer.get("error"))) else "verifier_process_failed"
            raise VerifierUnavailable(code)
        return answer

    def probe(self, target: TargetRef, key_column: str, keys: tuple[str, ...], permitted: frozenset[str]) -> dict[str, str]:
        out = self._call("probe", {"target": target.__dict__, "key_column": key_column, "keys": list(keys),
                                   "permitted": sorted(permitted)})
        digests = out.get("digests")
        if not isinstance(digests, dict) or set(digests) != set(keys):
            raise VerifierUnavailable("verifier_bad_answer")
        return {str(k): str(v) for k, v in digests.items()}

    def check(self, request: VerificationRequest) -> VerifierReport:
        out = self._call("check", {"request": {"operation_id": request.operation_id, "target": request.target.__dict__,
                                               "key_column": request.key_column, "keys": list(request.keys),
                                               "expected_after": dict(request.expected_after),
                                               "expected_before": {k: dict(v) for k, v in request.expected_before.items()},
                                               "other_digest_before": dict(request.other_digest_before)}})
        rep = out.get("report")
        try:
            return VerifierReport(str(rep["status"]), tuple(str(f) for f in rep["findings"]), str(rep["after_image_digest"]),
                                  int(rep["rows_checked"]), str(rep["identity"]), str(rep["effect"]), str(rep.get("checked_at", "")))
        except (KeyError, TypeError, ValueError) as exc:
            raise VerifierUnavailable("verifier_bad_answer") from exc


def _child_main(argv: Sequence[str]) -> int:
    """``python -m app.writer.sqlserver verify``: one JSON request on stdin, one JSON answer on stdout. Runs the read-only
    verifier under whatever Windows identity started this process; the verifier itself refuses a login that is not the
    configured verifier identity or that could write."""
    import os

    from app.gateway.environments import EnvironmentRegistry

    if list(argv)[:1] != ["verify"]:
        print(json.dumps({"error": "usage"}))
        return 2
    env = os.environ
    try:
        request = json.loads(sys.stdin.read())
        settings = SqlServerSettings.from_environ(env)
        registry = EnvironmentRegistry.from_environ(env)
        verifier = SqlServerVerifier(connect=integrated_connect(settings) if settings else None, targets=registry.write_targets,
                                     identity=env.get("VERIFIER_IDENTITY", ""), writer_identity=env.get("WRITER_IDENTITY", ""),
                                     approval=env.get("VERIFIER_IDENTITY_APPROVAL", ""))
        if request.get("op") == "probe":
            t = TargetRef(**request["target"])
            out = verifier.probe(t, request["key_column"], tuple(request["keys"]), frozenset(request["permitted"]))
            print(json.dumps({"digests": out}))
        elif request.get("op") == "check":
            r = request["request"]
            report = verifier.check(VerificationRequest(r["operation_id"], TargetRef(**r["target"]), r["key_column"], tuple(r["keys"]),
                                                        r["expected_after"], r["expected_before"], r["other_digest_before"]))
            print(json.dumps({"report": report.__dict__}, default=str))
        else:
            print(json.dumps({"error": "unknown_operation"}))
            return 2
    except VerifierUnavailable as exc:
        print(json.dumps({"error": exc.code}))
        return 1
    except Exception as exc:  # noqa: BLE001 - never print a driver message
        print(json.dumps({"error": "verifier_process_failed"}))
        log.info("verifier child failed", extra={"error": type(exc).__name__})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_child_main(sys.argv[1:]))
