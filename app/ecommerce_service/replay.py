"""Atomic, in-memory replay protection for Invocation Authorisations. ONE worker process only (a restart forgets everything, and
``verify_token`` rejects any token issued before the process booted, so a restart can never reopen a consumed authorisation)."""

from __future__ import annotations

import threading
import time
from typing import Callable

MAX_ENTRIES = 1024


class ReplayError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ReplayGuard:
    def __init__(self, capacity: int = MAX_ENTRIES, clock: Callable[[], float] = time.time) -> None:
        self._capacity, self._clock = capacity, clock
        self._lock = threading.Lock()
        self._jti: dict[str, int] = {}
        self._decisions: dict[str, int] = {}

    def consume(self, jti: str, decision_id: str, exp_ms: int) -> None:
        """Record the invocation id AND the decision id, or raise. A single critical section: of any number of concurrent
        presentations of one token (or of two tokens for one decision) exactly one returns normally. Unexpired entries are
        never evicted; at capacity new tokens are refused (``ia_capacity``). A failed invocation still consumes its token."""
        now_ms = int(self._clock() * 1000)
        with self._lock:
            for table in (self._jti, self._decisions):
                for key in [k for k, exp in table.items() if exp < now_ms]:
                    del table[key]
            if jti in self._jti or decision_id in self._decisions:
                raise ReplayError("ia_replayed")
            if len(self._jti) >= self._capacity:
                raise ReplayError("ia_capacity")
            self._jti[jti] = exp_ms
            self._decisions[decision_id] = exp_ms

    def size(self) -> int:
        with self._lock:
            return len(self._jti)
