"""Scheduled upkeep of the Ecommerce diagnostic runs (Phase 9.3 follow-up D1).

One asyncio task owned by the application lifespan:

* every ``expiry_interval`` (60 s) overdue pending/running runs are expired, so a run that can never finish stops holding one of a
  principal's two active slots;
* every ``retention_interval`` (1 h) the 30-day retention and the 500 completed / 100 failed per-principal caps are applied.

Nothing here deletes by itself: it calls ``DiagnosticRunStore.run_maintenance``, whose two DELETE statements are pinned by the static
guard and whose passes are single bounded transactions. SQLite's write lock (``BEGIN IMMEDIATE``) serialises passes of several API
processes, so concurrent cleanup is safe by construction (a second pass simply finds nothing left to do).

No scheduling dependency: plain ``asyncio``. The blocking database work runs in a worker thread. On shutdown the task is cancelled
and awaited, and an in-flight pass (a few milliseconds, bounded) is allowed to finish rather than being abandoned mid-transaction.
The task never builds the service container; it acts only on a container that already exists, and a failure is logged by exception
type and retried at the next tick.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any, Callable

log = logging.getLogger("diagnostic_maintenance")

DEFAULT_EXPIRY_INTERVAL = 60.0
DEFAULT_RETENTION_INTERVAL = 3600.0


class DiagnosticMaintenance:
    def __init__(self, peek_services: Callable[[], Any], *, expiry_interval: float | None = None, retention_interval: float | None = None,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self._peek = peek_services
        self.expiry_interval = DEFAULT_EXPIRY_INTERVAL if expiry_interval is None else expiry_interval
        self.retention_interval = DEFAULT_RETENTION_INTERVAL if retention_interval is None else retention_interval
        self._monotonic = monotonic
        self._last_retention: float | None = None
        self._task: asyncio.Task | None = None
        self.passes = 0                     # completed passes (for tests and diagnostics)
        self.last_result: dict[str, int] | None = None

    # ------------------------------------------------------------------------------------------------ one pass (synchronous, bounded)
    def run_pass(self) -> dict[str, int] | None:
        services = self._peek()
        store = getattr(services, "diagnostic_runs", None) if services is not None else None
        if store is None:
            return None
        due = self._last_retention is None or self._monotonic() - self._last_retention >= self.retention_interval
        svc = getattr(services, "ecommerce_diagnostics", None)
        live = svc.live_run_ids() if svc is not None else frozenset()      # a worker still alive in this process stays accounted for
        result = store.run_maintenance(live=live, retention=due)
        if due:
            self._last_retention = self._monotonic()
        self.passes += 1
        self.last_result = result
        return result

    # ------------------------------------------------------------------------------------------------ the task
    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def task_finished(self) -> bool:
        return self._task is None or self._task.done()

    def start(self) -> None:
        if self.running:
            return
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="diagnostic-maintenance")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task                                                       # returns only after the loop (and any in-flight pass) has ended

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            future = loop.run_in_executor(None, self._safe_pass)
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                with contextlib.suppress(Exception):
                    await future                                             # let the bounded transaction finish; never abandon it half way
                raise
            await asyncio.sleep(self.expiry_interval)

    def _safe_pass(self) -> None:
        try:
            self.run_pass()
        except Exception as exc:  # noqa: BLE001 - type only; nothing from the database is logged
            log.warning("diagnostic maintenance pass failed (%s)", type(exc).__name__)


@contextlib.asynccontextmanager
async def maintenance_lifespan(app: Any, peek_services: Callable[[], Any], **intervals: float):
    """Start the task for the life of ``app`` and cancel + await it on shutdown. ``app.state.diagnostic_maintenance`` exposes it."""
    maintenance = DiagnosticMaintenance(peek_services, **intervals)
    app.state.diagnostic_maintenance = maintenance
    maintenance.start()
    try:
        yield maintenance
    finally:
        await maintenance.stop()
