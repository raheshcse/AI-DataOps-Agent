"""Usage and budget control for model calls (Phase 8.2, corrected). In memory, thread-safe.

SCOPE: counters live in this server process. They are per Streamlit session (the session owner token) and per process for the
daily limits. They RESET when the process restarts and are NOT shared between workers: with N workers the daily limits are
effectively N times larger. This is a guard rail against runaway use, not a billing record and not distributed enforcement.
Shared enforcement needs shared storage and belongs to later architecture work.

ACCOUNTING MODEL (reserve, then settle):
* ``reserve`` runs BEFORE a request is sent. It checks every limit against the call's worst case, then immediately counts one
  request attempt and holds the worst-case tokens (and cost, if prices are configured) against the session and the day.
  Concurrent calls therefore see each other's holds.
* ``cancel`` returns a reservation when nothing was sent (a busy slot, a bad configuration).
* ``settle`` runs after the attempt. The held amount is replaced by provider-reported usage when the provider reported it. When it
  did not, the outcome decides: an unknown result (timeout, connection failure, server error, unexpected failure, a response that
  arrived without usage) KEEPS the worst-case hold, because the provider may have processed and billed the request; a request the
  provider rejected before processing (authentication, rate limit, bad request) is charged zero tokens but still counts as an
  attempt. A successful response without usage is charged a character-based estimate that is flagged as an estimate.
Actual usage is never invented: ``uncertain_tokens`` in the snapshot is the share held conservatively, ``estimated_tokens`` the share
estimated.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from app.assistant.config import AssistantConfig


class BudgetExhausted(Exception):
    def __init__(self, scope: str):
        self.scope = scope                       # requests_per_session | tokens_per_session | tokens_per_day | cost_per_day
        super().__init__(f"model budget exhausted ({scope})")


@dataclass
class _Counts:
    requests: int = 0
    tokens: int = 0
    cost: float = 0.0
    uncertain_tokens: int = 0
    estimated_tokens: int = 0
    last_seen: float = field(default_factory=time.monotonic)


@dataclass
class Reservation:
    session_id: str
    tokens: int
    cost: float
    day: str
    open: bool = True


def estimate_tokens(chars: int) -> int:
    """A deliberately rough 4-characters-per-token count, used for worst-case holds and when a provider reports nothing."""
    return max(1, (chars + 3) // 4)


class UsageMeter:
    def __init__(self, config: AssistantConfig, clock: Callable[[], datetime] | None = None,
                 monotonic: Callable[[], float] = time.monotonic):
        self._config = config
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._mono = monotonic
        self._lock = threading.Lock()
        self._sessions: dict[str, _Counts] = {}
        self._day = ""
        self._today = _Counts()

    def _roll(self) -> None:
        day = self._clock().strftime("%Y-%m-%d")
        if day != self._day:
            self._day, self._today = day, _Counts()

    def _worst_cost(self, input_tokens: int, output_tokens: int) -> float:
        return self._config.estimate_cost(input_tokens, output_tokens) or 0.0

    # ------------------------------------------------------------------------------------------------ reserve / settle
    def reserve(self, session_id: str, *, input_chars: int, max_output_tokens: int) -> Reservation:
        """Check every limit against this call's worst case; on success count the attempt and hold the worst case."""
        cfg = self._config
        input_tokens = estimate_tokens(input_chars)
        need, worst_cost = input_tokens + max_output_tokens, self._worst_cost(input_tokens, max_output_tokens)
        with self._lock:
            self._roll()
            s = self._sessions.setdefault(session_id, _Counts())
            s.last_seen = self._mono()
            if s.requests >= cfg.max_requests_per_session:
                raise BudgetExhausted("requests_per_session")
            if s.tokens + need > cfg.max_tokens_per_session:
                raise BudgetExhausted("tokens_per_session")
            if self._today.tokens + need > cfg.max_tokens_per_day:
                raise BudgetExhausted("tokens_per_day")
            if cfg.max_cost_per_day_usd is not None and self._today.cost + worst_cost > cfg.max_cost_per_day_usd:
                raise BudgetExhausted("cost_per_day")
            for c in (s, self._today):
                c.requests += 1
                c.tokens += need
                c.cost += worst_cost
            return Reservation(session_id, need, worst_cost, self._day)

    def cancel(self, res: Reservation) -> None:
        """Nothing was sent: give the whole reservation back, including the request count."""
        with self._lock:
            if not res.open:
                return
            res.open = False
            for c in self._targets(res):
                c.requests = max(0, c.requests - 1)
                c.tokens = max(0, c.tokens - res.tokens)
                c.cost = max(0.0, c.cost - res.cost)

    def settle(self, res: Reservation, *, prompt_tokens: int | None = None, completion_tokens: int | None = None,
               estimated_tokens: int | None = None, rejected_before_processing: bool = False) -> int:
        """Replace the hold with what is known. Returns the tokens now charged for this attempt."""
        cfg = self._config
        with self._lock:
            if not res.open:
                return 0
            res.open = False
            reported = prompt_tokens is not None and completion_tokens is not None
            if reported:
                charged, kind = int(prompt_tokens) + int(completion_tokens), "actual"           # type: ignore[arg-type]
                cost = cfg.estimate_cost(int(prompt_tokens), int(completion_tokens)) or 0.0     # type: ignore[arg-type]
            elif rejected_before_processing:
                charged, kind, cost = 0, "actual", 0.0
            elif estimated_tokens is not None:
                charged, kind = min(estimated_tokens, res.tokens), "estimated"
                cost = res.cost * (charged / res.tokens) if res.tokens else 0.0
            else:
                charged, kind, cost = res.tokens, "uncertain", res.cost                           # keep the worst-case hold
            for c in self._targets(res):
                c.tokens = max(0, c.tokens - res.tokens + charged)
                c.cost = max(0.0, c.cost - res.cost + cost)
                if kind == "uncertain":
                    c.uncertain_tokens += charged
                elif kind == "estimated":
                    c.estimated_tokens += charged
            return charged

    def _targets(self, res: Reservation) -> list[_Counts]:
        targets = [self._sessions.setdefault(res.session_id, _Counts())]
        if res.day == self._day:
            targets.append(self._today)
        return targets

    # ------------------------------------------------------------------------------------------------ reporting and cleanup
    def snapshot(self, session_id: str) -> dict[str, float | int | None]:
        with self._lock:
            self._roll()
            s = self._sessions.get(session_id, _Counts())
            return {"session_requests": s.requests, "session_tokens": s.tokens, "session_uncertain_tokens": s.uncertain_tokens,
                    "session_estimated_tokens": s.estimated_tokens, "day_requests": self._today.requests,
                    "day_tokens": self._today.tokens, "day_uncertain_tokens": self._today.uncertain_tokens,
                    "day_cost_usd": round(self._today.cost, 6) if self._config.pricing_configured else None,
                    "session_token_limit": self._config.max_tokens_per_session, "day_token_limit": self._config.max_tokens_per_day}

    def forget(self, session_id: str) -> None:
        """Drop one session's counters (the session has ended). The daily totals are untouched, so this cannot be used to
        reset the daily limit. Never call it from a user action such as Clear conversation: that would reset a session budget."""
        with self._lock:
            self._sessions.pop(session_id, None)

    def prune_idle(self, max_idle_seconds: float) -> int:
        """Drop counters of sessions idle longer than ``max_idle_seconds``. Only ever removes OTHER idle sessions' entries; the
        daily totals are untouched. An idle session that returns after the interval starts with fresh SESSION counters but is
        still bound by the daily limits."""
        now = self._mono()
        with self._lock:
            gone = [k for k, v in self._sessions.items() if now - v.last_seen > max_idle_seconds]
            for k in gone:
                del self._sessions[k]
            return len(gone)

    def session_count(self) -> int:
        with self._lock:
            return len(self._sessions)
