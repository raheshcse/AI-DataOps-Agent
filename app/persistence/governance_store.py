"""Persistence for the protected path (Phase 7 milestones 7.5 and 7.7): execution grants, the ledger outbox and the
persisted ledger mode. All three live in the operations database (migration 5). Rows are never deleted; triggers make
grants single-use and outbox events immutable once written.

The outbox is NOT evidence of record (Phase 6 document 7 §6). It holds bounded, secret-free events that must still reach
the VerbaLedger, written in the same SQLite transaction as the operation state change they describe, and drained in order.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Mapping

from app.persistence.database import OperationsDatabase, StoreError

_CODE = re.compile(r"^[A-Za-z0-9_.:@-]{1,64}$")
_EVENT_ID = re.compile(r"^evt-[0-9a-f]{32}$")
_GRANT_ID = re.compile(r"^grt-[0-9a-f]{32}$")
MAX_PAYLOAD = 4000


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class OutboxEvent:
    """One governance event waiting for the ledger. ``payload`` holds codes, ids, digests and counts only."""
    event_id: str
    decision_id: str
    event_code: str
    outcome: str
    payload: Mapping[str, Any]
    operation_id: str | None = None
    caused_by: str | None = None

    def validate(self) -> str:
        if not _EVENT_ID.match(self.event_id):
            raise StoreError("invalid_event_id")
        for name in ("decision_id", "event_code", "outcome"):
            if not _CODE.match(str(getattr(self, name))):
                raise StoreError(f"invalid_{name}")
        if self.operation_id is not None and not _CODE.match(self.operation_id):
            raise StoreError("invalid_operation_id")
        if self.caused_by is not None and not _CODE.match(self.caused_by):
            raise StoreError("invalid_caused_by")
        text = json.dumps(dict(self.payload), sort_keys=True, separators=(",", ":"))
        if len(text) > MAX_PAYLOAD:
            raise StoreError("outbox_payload_too_large")
        return text


def insert_outbox_rows(conn: sqlite3.Connection, events: tuple[OutboxEvent, ...] | list[OutboxEvent], now: str) -> None:
    """Insert events inside the caller's open transaction (the transactional-outbox write). Duplicate event ids fail the
    whole transaction, so a state change and its evidence are written together or not at all."""
    for ev in events:
        payload = ev.validate()
        conn.execute("INSERT INTO ledger_outbox (event_id, operation_id, decision_id, event_code, outcome, caused_by, "
                     "payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (ev.event_id, ev.operation_id, ev.decision_id, ev.event_code, ev.outcome, ev.caused_by, payload, now))


class _Base:
    def __init__(self, database: OperationsDatabase, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self.database, self.clock = database, clock

    def _now(self) -> str:
        return _ts(self.clock())

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with closing(self.database.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        try:
            with closing(self.database.connect()) as conn:
                yield conn
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc


class OutboxStore(_Base):
    def add(self, events: list[OutboxEvent]) -> None:
        try:
            with self._tx() as conn:
                insert_outbox_rows(conn, events, self._now())
        except sqlite3.Error as exc:
            raise StoreError("outbox_write_failed") from exc

    def pending(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute("SELECT * FROM ledger_outbox WHERE state = 'pending' ORDER BY outbox_id LIMIT ?",
                                (int(limit),)).fetchall()
        return [_decode(r) for r in rows]

    def for_operation(self, operation_id: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute("SELECT * FROM ledger_outbox WHERE operation_id = ? ORDER BY outbox_id",
                                (operation_id,)).fetchall()
        return [_decode(r) for r in rows]

    def get(self, event_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM ledger_outbox WHERE event_id = ?", (event_id,)).fetchone()
        return _decode(row) if row else None

    def counts(self) -> dict[str, int]:
        with self._read() as conn:
            rows = conn.execute("SELECT state, COUNT(*) AS n FROM ledger_outbox GROUP BY state").fetchall()
        out = {"pending": 0, "delivered": 0}
        out.update({r["state"]: int(r["n"]) for r in rows})
        return out

    def mark_delivered(self, event_id: str, ledger_entry_id: str) -> bool:
        """Exactly once: only a pending row can become delivered (a trigger refuses any change to a delivered row)."""
        try:
            with self._tx() as conn:
                cur = conn.execute("UPDATE ledger_outbox SET state = 'delivered', delivered_at = ?, ledger_entry_id = ?, "
                                   "attempts = attempts + 1 WHERE event_id = ? AND state = 'pending'",
                                   (self._now(), str(ledger_entry_id)[:80], event_id))
                return cur.rowcount == 1
        except sqlite3.Error as exc:
            raise StoreError("outbox_write_failed") from exc

    def note_failure(self, event_id: str, error_code: str) -> None:
        code = error_code if _CODE.match(error_code or "") else "delivery_failed"
        try:
            with self._tx() as conn:
                conn.execute("UPDATE ledger_outbox SET attempts = attempts + 1, last_error = ?, last_attempt_at = ? "
                             "WHERE event_id = ? AND state = 'pending'", (code, self._now(), event_id))
        except sqlite3.Error as exc:
            raise StoreError("outbox_write_failed") from exc


class LedgerModeStore(_Base):
    """The persisted ledger-degraded flag. It survives restarts; no timer clears it (Phase 6 document 7 §6)."""

    def get(self) -> dict[str, Any]:
        with self._read() as conn:
            row = conn.execute("SELECT mode, reason, since, changed_by FROM ledger_mode WHERE singleton = 1").fetchone()
        if row is None:
            raise StoreError("ledger_mode_missing")  # fail closed: treated as degraded by callers
        return dict(row)

    def is_degraded(self) -> bool:
        try:
            return self.get()["mode"] != "normal"
        except StoreError:
            return True

    def set(self, mode: str, *, reason: str, changed_by: str) -> None:
        if mode not in ("normal", "degraded") or not _CODE.match(reason) or not _CODE.match(changed_by):
            raise StoreError("invalid_ledger_mode")
        try:
            with self._tx() as conn:
                conn.execute("UPDATE ledger_mode SET mode = ?, reason = ?, since = ?, changed_by = ? WHERE singleton = 1",
                             (mode, reason, self._now(), changed_by))
        except sqlite3.Error as exc:
            raise StoreError("ledger_mode_write_failed") from exc


class GrantStore(_Base):
    def insert(self, grant: Mapping[str, Any]) -> None:
        if not _GRANT_ID.match(str(grant.get("grant_id"))):
            raise StoreError("invalid_grant_id")
        cols = ("grant_id", "operation_id", "approval_request_id", "claim_ref", "binding_digest", "plan_digest", "nonce",
                "key_id", "seal", "issued_at", "expires_at")
        try:
            with self._tx() as conn:
                conn.execute(f"INSERT INTO execution_grants ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             tuple(grant[c] for c in cols))
        except sqlite3.IntegrityError as exc:
            raise StoreError("grant_rejected_by_database") from exc  # second grant for one operation, or a reused nonce
        except sqlite3.Error as exc:
            raise StoreError("grant_write_failed") from exc

    def get(self, grant_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM execution_grants WHERE grant_id = ?", (grant_id,)).fetchone()
        return dict(row) if row else None

    def for_operation(self, operation_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM execution_grants WHERE operation_id = ?", (operation_id,)).fetchone()
        return dict(row) if row else None

    def redeem(self, grant_id: str, *, by: str, now: str) -> bool:
        """Atomic ``issued -> redeemed`` while unexpired. A second redemption, or one after expiry, returns False."""
        try:
            with self._tx() as conn:
                cur = conn.execute("UPDATE execution_grants SET state = 'redeemed', redeemed_at = ?, redeemed_by = ? "
                                   "WHERE grant_id = ? AND state = 'issued' AND expires_at > ?",
                                   (now, str(by)[:64], grant_id, now))
                return cur.rowcount == 1
        except sqlite3.Error as exc:
            raise StoreError("grant_write_failed") from exc

    def settle(self, grant_id: str, state: str) -> bool:
        """``issued -> expired`` or ``issued -> void`` (never from redeemed)."""
        if state not in ("expired", "void"):
            raise StoreError("invalid_grant_state")
        try:
            with self._tx() as conn:
                cur = conn.execute("UPDATE execution_grants SET state = ? WHERE grant_id = ? AND state = 'issued'",
                                   (state, grant_id))
                return cur.rowcount == 1
        except sqlite3.Error as exc:
            raise StoreError("grant_write_failed") from exc


def _decode(row: sqlite3.Row | None) -> dict[str, Any]:
    out = dict(row) if row is not None else {}
    if "payload_json" in out:
        out["payload"] = json.loads(out.pop("payload_json"))
    return out
