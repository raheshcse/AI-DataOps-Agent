"""Ecommerce diagnostic runs (Phase 9.3, migration 6): lifecycle, caps, retention and owner-only reads.

* One row per admitted decision (``decision_id`` is unique). A run is ``pending`` -> ``running`` -> ``completed`` | ``failed``;
  expiry, interruption and a confirmed pre-start cancellation are ``failed`` with an explicit ``error_kind``.
* Cancelling a PENDING run is confirmed (nothing was sent). Cancelling a RUNNING run only records ``cancel_requested_at``: the
  worker is still accounted for (the run stays ``running``) until it exits, and nothing here claims the read-only database
  operation stopped. When the worker exits the run becomes ``completed`` (the result arrived anyway) or ``failed``/``cancelled``.
* Only a COUNTS-ONLY result is stored, re-validated here against the shared contract, at most 64 KB.
* Every read takes the owner; another principal's run is indistinguishable from a missing one. There is no listing across
  users and no administrator override.
* At most 2 active runs per principal; one active run per (principal, tool, argument digest).
* Completed and failed rows are kept 30 days, at most 500 completed and 100 failed per principal. Pending and running rows are
  never removed by retention. Retention uses exactly the two DELETE statements below (``AGED_DELETE`` and ``CAP_DELETE``); each
  hard-codes the finished statuses in its OUTER predicate, so a wrong parameter can never reach an active row. A static test pins
  both statements byte for byte and counts them (tests/delete_guard.py).
* All statements are parameterised. Every maintenance pass is one bounded transaction (``BEGIN IMMEDIATE``): the database write
  lock is what keeps several API processes from cleaning up at the same time.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Iterator

from app.assistant_gov import result_contract as rc
from app.persistence.database import OperationsDatabase, StoreError

MAX_ACTIVE_PER_PRINCIPAL = 2
MAX_COMPLETED_PER_PRINCIPAL = 500
MAX_FAILED_PER_PRINCIPAL = 100
RETENTION = timedelta(days=30)
DEADLINE = timedelta(seconds=75)
AGED_BATCH = 500                 # rows removed per statement
AGED_MAX_BATCHES = 20            # per pass: at most 10,000 aged rows; the rest waits for the next pass
CAP_MAX_PRINCIPALS = 200         # per pass and status
EXPIRE_MAX = 200                 # overdue rows examined per pass
ERROR_KINDS = frozenset({"interrupted", "expired", "cancelled", "service_unavailable", "identity_mismatch", "busy", "timeout",
                         "guard_refused", "db_error", "result_too_large", "authorisation_rejected", "output_rejected", "tool_error"})

# The ONLY two DELETE statements in the persistence layer. Both name the finished statuses in the OUTER predicate.
AGED_DELETE = ("DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at IS NOT NULL AND completed_at < ? "
               "AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at < ? "
               "ORDER BY completed_at, run_id LIMIT ?)")
CAP_DELETE = ("DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND requested_by = ? "
              "AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE requested_by = ? AND status = ? "
              "ORDER BY completed_at DESC, run_id DESC LIMIT -1 OFFSET ?)")


class RunConflict(Exception):
    """``code`` is ``too_many_active`` or ``duplicate_active`` (``existing`` then holds the owner's own active run)."""

    def __init__(self, code: str, existing: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code, self.existing = code, existing
        self.authorisation_spent = False        # True only when a one-shot authorisation had already been issued for this request


def _ts(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


_COLUMNS = ("run_id, decision_id, requested_by, principal_ref, tool, arg_digest, arguments_json, status, error_kind, result_json, "
            "result_digest, result_bytes, created_at, started_at, completed_at, deadline_at, cancel_requested_at")


def _row(r: sqlite3.Row | tuple) -> dict[str, Any]:
    keys = [c.strip() for c in _COLUMNS.split(",")]
    d = dict(zip(keys, tuple(r)))
    d["arguments"] = json.loads(d.pop("arguments_json"))
    raw = d.pop("result_json")
    d["result"] = json.loads(raw) if raw else None
    return d


class DiagnosticRunStore:
    def __init__(self, database: OperationsDatabase, *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.database, self.clock = database, clock

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self.database.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def _now(self) -> str:
        return _ts(self.clock())

    # ------------------------------------------------------------------------------------------------ create
    @staticmethod
    def _admissible(conn: sqlite3.Connection, subject: str, tool: str, arg_digest: str) -> None:
        active = conn.execute("SELECT COUNT(*) FROM diagnostic_runs WHERE requested_by = ? AND status IN ('pending','running')", (subject,)).fetchone()[0]
        dup = conn.execute(f"SELECT {_COLUMNS} FROM diagnostic_runs WHERE requested_by = ? AND tool = ? AND arg_digest = ? "
                           "AND status IN ('pending','running')", (subject, tool, arg_digest)).fetchone()
        if dup:
            raise RunConflict("duplicate_active", _row(dup))
        if active >= MAX_ACTIVE_PER_PRINCIPAL:
            raise RunConflict("too_many_active")

    def check_admissible(self, subject: str, tool: str, arg_digest: str) -> None:
        """Read-only pre-check of the two caps. ``create`` repeats it atomically; this lets a caller refuse BEFORE a one-shot
        authorisation is spent."""
        with closing(self.database.connect()) as conn:
            self._admissible(conn, subject, tool, arg_digest)

    def create(self, *, decision_id: str, subject: str, principal_ref: str, tool: str, arguments: dict[str, Any], arg_digest: str) -> dict[str, Any]:
        run_id, now = "dgr-" + uuid.uuid4().hex, self.clock()
        try:
            with self._tx() as conn:
                self._admissible(conn, subject, tool, arg_digest)
                conn.execute("INSERT INTO diagnostic_runs (run_id, decision_id, requested_by, principal_ref, tool, arg_digest, arguments_json, "
                             "status, created_at, deadline_at) VALUES (?,?,?,?,?,?,?, 'pending', ?, ?)",
                             (run_id, decision_id, subject, principal_ref, tool, arg_digest, json.dumps(arguments, sort_keys=True, separators=(",", ":")),
                              _ts(now), _ts(now + DEADLINE)))
        except sqlite3.IntegrityError as exc:
            raise StoreError("diagnostic run rejected by the schema") from exc
        return self.get(run_id, subject)  # type: ignore[return-value]

    # ------------------------------------------------------------------------------------------------ transitions
    def mark_running(self, run_id: str) -> bool:
        with self._tx() as conn:
            return conn.execute("UPDATE diagnostic_runs SET status='running', started_at=? WHERE run_id=? AND status='pending'",
                                (self._now(), run_id)).rowcount == 1

    def complete(self, run_id: str, result: dict[str, Any]) -> bool:
        """Store a counts-only result. The tool is read from the row; a result that does not satisfy the contract is refused.
        A run whose cancellation was requested while it ran still completes if its result arrived: the request did not take effect."""
        with self._tx() as conn:
            row = conn.execute("SELECT tool FROM diagnostic_runs WHERE run_id = ? AND status = 'running'", (run_id,)).fetchone()
            if row is None:
                return False
            rc.validate_result(row[0], result)                      # raises ResultRejected: nothing is stored
            body = rc.canonical_bytes(result)
            conn.execute("UPDATE diagnostic_runs SET status='completed', result_json=?, result_digest=?, result_bytes=?, completed_at=? WHERE run_id=?",
                         (body.decode("ascii"), rc.result_digest(result), len(body), self._now(), run_id))
            return True

    def fail(self, run_id: str, error_kind: str) -> bool:
        """The worker has exited without a stored result. If the owner had asked to cancel, the recorded kind is ``cancelled``: the
        worker is confirmed gone; nothing is claimed about the service-side read."""
        if error_kind not in ERROR_KINDS:
            raise ValueError("unknown error_kind")
        with self._tx() as conn:
            return conn.execute("UPDATE diagnostic_runs SET status='failed', error_kind=CASE WHEN cancel_requested_at IS NOT NULL THEN 'cancelled' ELSE ? END, "
                                "completed_at=? WHERE run_id=? AND status IN ('pending','running')", (error_kind, self._now(), run_id)).rowcount == 1

    def cancel(self, run_id: str, subject: str) -> str | None:
        """The owner asks to cancel their own active run. Returns ``"cancelled"`` (a pending run: confirmed, nothing was sent),
        ``"requested"`` (a running run: only the request is recorded, the worker is still accounted for) or ``None`` (another
        principal's run, a finished run and a missing run are indistinguishable)."""
        with self._tx() as conn:
            if conn.execute("UPDATE diagnostic_runs SET status='failed', error_kind='cancelled', completed_at=? WHERE run_id=? AND requested_by=? "
                            "AND status='pending'", (self._now(), run_id, subject)).rowcount == 1:
                return "cancelled"
            row = conn.execute("SELECT status FROM diagnostic_runs WHERE run_id=? AND requested_by=?", (run_id, subject)).fetchone()
            if row is None or row[0] != "running":
                return None
            conn.execute("UPDATE diagnostic_runs SET cancel_requested_at=? WHERE run_id=? AND requested_by=? AND status='running' "
                         "AND cancel_requested_at IS NULL", (self._now(), run_id, subject))
            return "requested"

    # ------------------------------------------------------------------------------------------------ reads (owner only)
    def get(self, run_id: str, subject: str) -> dict[str, Any] | None:
        with closing(self.database.connect()) as conn:
            row = conn.execute(f"SELECT {_COLUMNS} FROM diagnostic_runs WHERE run_id = ? AND requested_by = ?", (run_id, subject)).fetchone()
        return _row(row) if row else None

    def list_own(self, subject: str, limit: int = 50) -> list[dict[str, Any]]:
        with closing(self.database.connect()) as conn:
            rows = conn.execute(f"SELECT {_COLUMNS} FROM diagnostic_runs WHERE requested_by = ? ORDER BY created_at DESC, run_id DESC LIMIT ?",
                                (subject, max(1, min(int(limit), 100)))).fetchall()
        return [_row(r) for r in rows]

    # ------------------------------------------------------------------------------------------------ maintenance
    def reconcile_interrupted(self) -> int:
        """Start-up. A pending or running run whose deadline has PASSED cannot still be running (every worker is bounded below the
        deadline), so it is marked ``interrupted``. A run still inside its deadline is left alone: another API process may own it. It
        is expired by the periodic pass if it really is gone."""
        with self._tx() as conn:
            return conn.execute("UPDATE diagnostic_runs SET status='failed', error_kind='interrupted', completed_at=? WHERE status IN ('pending','running') "
                                "AND deadline_at < ?", (self._now(), self._now())).rowcount

    def expire_overdue(self, live: Iterable[str] = ()) -> int:
        """Overdue active runs become ``failed``/``expired``, except a run whose worker is still alive in this process (``live``): that
        worker stays accounted for until it exits."""
        skip = set(live)
        now, expired = self._now(), 0
        with self._tx() as conn:
            rows = conn.execute("SELECT run_id FROM diagnostic_runs WHERE status IN ('pending','running') AND deadline_at < ? ORDER BY deadline_at LIMIT ?",
                                (now, EXPIRE_MAX)).fetchall()
            for (run_id,) in rows:
                if run_id in skip:
                    continue
                expired += conn.execute("UPDATE diagnostic_runs SET status='failed', error_kind='expired', completed_at=? WHERE run_id=? "
                                        "AND status IN ('pending','running')", (now, run_id)).rowcount
        return expired

    def apply_retention(self) -> dict[str, int]:
        """Retention: remove finished rows older than 30 days (bounded batches), then enforce the per-principal caps (newest kept).
        One transaction. Active rows are never touched: both statements restrict the OUTER delete to completed/failed."""
        cutoff = _ts(self.clock() - RETENTION)
        aged = capped = 0
        with self._tx() as conn:
            for _ in range(AGED_MAX_BATCHES):
                n = conn.execute(AGED_DELETE, (cutoff, cutoff, AGED_BATCH)).rowcount
                aged += n
                if n < AGED_BATCH:
                    break
            for status, cap in (("completed", MAX_COMPLETED_PER_PRINCIPAL), ("failed", MAX_FAILED_PER_PRINCIPAL)):
                for (who,) in conn.execute("SELECT requested_by FROM diagnostic_runs WHERE status = ? GROUP BY requested_by HAVING COUNT(*) > ? "
                                           "ORDER BY requested_by LIMIT ?", (status, cap, CAP_MAX_PRINCIPALS)).fetchall():
                    capped += conn.execute(CAP_DELETE, (who, who, status, cap)).rowcount
        return {"aged_out": aged, "over_cap": capped}

    def run_maintenance(self, *, live: Iterable[str] = (), retention: bool = True) -> dict[str, int]:
        """One maintenance pass: expiry, then (when due) retention. Each step is its own bounded transaction; the database write lock
        serialises this against every other API process, so two passes can never interleave destructively."""
        out = {"expired": self.expire_overdue(live), "aged_out": 0, "over_cap": 0}
        if retention:
            out.update(self.apply_retention())
        return out
