"""Stored responses for the ``Idempotency-Key`` header (Phase 6 document 8 §1; migration 4, owner-approved).

A mutating route that receives the same key from the same caller on the same route within the retention period returns
the original response instead of acting again. The same key with a different request body is a conflict. Only the caller's
subject, the route name, a digest of the request and the response are stored: never a credential.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.persistence.database import OperationsDatabase, StoreError

RETENTION = timedelta(hours=48)
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


@dataclass(frozen=True)
class StoredResponse:
    request_digest: str
    status_code: int
    body: Any


def _ts(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class IdempotencyStore:
    def __init__(self, database: OperationsDatabase, *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 retention: timedelta = RETENTION) -> None:
        self.database, self.clock, self.retention = database, clock, retention

    def lookup(self, caller: str, route: str, key: str) -> StoredResponse | None:
        """The stored response for this key, or None if there is none within the retention period."""
        cutoff = _ts(self.clock() - self.retention)
        try:
            with closing(self.database.connect()) as conn:
                row = conn.execute("SELECT request_digest, status_code, response_json FROM api_idempotency_keys "
                                   "WHERE caller = ? AND route = ? AND idempotency_key = ? AND created_at > ?",
                                   (caller, route, key, cutoff)).fetchone()
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc
        return None if row is None else StoredResponse(row["request_digest"], int(row["status_code"]), json.loads(row["response_json"]))

    def save(self, caller: str, route: str, key: str, request_digest: str, status_code: int, body: Any) -> None:
        """Store the first response for a key. A live row is never overwritten; only a row past retention is replaced."""
        now = self.clock()
        try:
            with closing(self.database.connect()) as conn:
                conn.execute(
                    "INSERT INTO api_idempotency_keys (caller, route, idempotency_key, request_digest, status_code, response_json, "
                    "created_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT (caller, route, idempotency_key) DO UPDATE SET "
                    "request_digest = excluded.request_digest, status_code = excluded.status_code, "
                    "response_json = excluded.response_json, created_at = excluded.created_at "
                    "WHERE api_idempotency_keys.created_at <= ?",
                    (caller, route, key, request_digest, status_code, json.dumps(body, sort_keys=True, default=str), _ts(now),
                     _ts(now - self.retention)))
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc
