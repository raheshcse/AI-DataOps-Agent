"""Orchestrates one Ecommerce diagnostic run on the API side (Phase 9.3).

authorise (existing admission -> signed Invocation Authorisation) -> record the run -> call the isolated service -> verify the
reply independently -> store the counts-only result -> complete the governance decision. The service is NEVER called unless
``AssistantGovernance.authorise_dispatch`` issued an authorisation, and that needs an existing admitted decision. With the
Ecommerce capabilities unregistered (Phase 9.6) and the event vocabulary unratified, none can exist, so this is inert."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import result_contract as rc
from app.assistant_gov.service import AssistantGovernance, Principal
from app.integrations.ecommerce_service_client import EcommerceServiceClient, ServiceError
from app.persistence.database import StoreError
from app.persistence.diagnostic_runs import DiagnosticRunStore, RunConflict

log = logging.getLogger("ecommerce_diagnostics")


class DispatchRefused(Exception):
    """The governance authority would not authorise this call. ``reason`` is one of its fixed codes."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RunNotRecorded(Exception):
    """The authorisation was issued but the run could not be recorded. The decision has been closed as failed and the authorisation was
    dropped unused: a new admission is needed. Nothing was sent to the service."""


class EcommerceDiagnostics:
    def __init__(self, store: DiagnosticRunStore, governance: AssistantGovernance, client: EcommerceServiceClient) -> None:
        self.store, self.governance, self.client = store, governance, client
        self._live: set[str] = set()                                  # runs whose worker is alive in THIS process (accounted until it exits)
        self._live_lock = threading.Lock()

    def live_run_ids(self) -> frozenset[str]:
        with self._live_lock:
            return frozenset(self._live)

    def start(self, principal: Principal, tool: str, decision_id: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], "_Dispatch"]:
        """Authorise, then record the run.

        Ordering (D4). ``authorise_dispatch`` is one-shot, so the two caps are checked FIRST with a read-only pre-check: a refusal that
        is predictable never spends an authorisation. The run row is then created; ``create`` repeats the caps atomically, so a race
        can still lose here. If anything fails AFTER the authorisation was issued, the decision is closed as ``failed`` (so governance
        state matches reality), the authorisation is discarded and is never reused, nothing is sent to the service, and the caller is
        told to obtain a fresh admission. There is no retry with the same authorisation and no path around ``authorise_dispatch``."""
        if tool not in ia.ECOMMERCE_TOOLS:
            raise DispatchRefused("unknown_tool")
        digest = self._expected_digest(tool, arguments)
        if digest is not None:
            self.store.check_admissible(principal.subject, tool, digest)       # RunConflict: nothing has been spent
        auth = self.governance.authorise_dispatch(principal, decision_id, ia.capability_for_tool(tool), arguments)
        if not auth.ok:
            raise DispatchRefused(auth.reason)
        clean = {k: v for k, v in arguments.items() if v is not None}
        try:
            run = self.store.create(decision_id=decision_id, subject=principal.subject, principal_ref=_ref(principal), tool=tool,
                                    arguments=clean, arg_digest=auth.argument_digest)
        except RunConflict as exc:
            self._close_unrecorded(principal, decision_id)
            exc.authorisation_spent = True                            # lost a race after the pre-check: the admission is consumed
            raise
        except (StoreError, OSError) as exc:
            self._close_unrecorded(principal, decision_id)
            raise RunNotRecorded("run_not_recorded") from exc
        return run, _Dispatch(auth.token, auth.invocation_id, clean)

    @staticmethod
    def _expected_digest(tool: str, arguments: dict[str, Any]) -> str | None:
        """The digest ``authorise_dispatch`` will compute for these arguments, or None when it cannot be derived (it will then refuse)."""
        from app.assistant_gov import registry as reg

        try:
            cap = reg.get(ia.capability_for_tool(tool))
            return reg.argument_digest(reg.validate_args(cap, arguments)) if cap is not None else None
        except Exception:  # noqa: BLE001 - the authoritative check is authorise_dispatch; this is only an early, harmless refusal
            return None

    def _close_unrecorded(self, principal: Principal, decision_id: str) -> None:
        """An authorisation was issued but no run could be recorded. Close the decision as failed; the authorisation itself is simply dropped."""
        failure: list[str] = []

        def close() -> None:                                          # governance.complete drives its own event loop: run it on a plain thread
            try:
                self.governance.complete(principal, decision_id, outcome="failed", result_digest=None, result_bytes=0, duration_ms=0)
            except Exception as exc:  # noqa: BLE001
                failure.append(type(exc).__name__)

        worker = threading.Thread(target=close, name="close-unrecorded-dispatch", daemon=True)
        worker.start()
        worker.join(10.0)
        if failure or worker.is_alive():
            log.warning("unrecorded dispatch not closed (%s)", failure[0] if failure else "timeout")

    def execute(self, run_id: str, principal: Principal, dispatch: "_Dispatch") -> None:
        """The worker. It is accounted for (``live_run_ids``) from the moment it starts until it has fully exited, whatever happens to
        the run record meanwhile (a cancellation request, an expiry pass): nothing marks the worker gone before it is."""
        with self._live_lock:
            self._live.add(run_id)
        try:
            self._execute(run_id, principal, dispatch)
        finally:
            dispatch.token = ""                                       # the authorisation is not kept
            with self._live_lock:
                self._live.discard(run_id)

    def _execute(self, run_id: str, principal: Principal, dispatch: "_Dispatch") -> None:
        run = self.store.get(run_id, principal.subject)
        if run is None or not self.store.mark_running(run_id):        # cancelled (or gone) before it started: nothing is sent
            if run is not None:
                self._close_unrecorded(principal, run["decision_id"])  # the authorisation was issued but never used: close the decision
            return
        started, outcome, digest, size = time.monotonic(), "failed", None, 0
        try:
            reply = self.client.call(run["tool"], dispatch.arguments, dispatch.token, decision_id=run["decision_id"], invocation_id=dispatch.invocation_id)
            try:
                stored = self.store.complete(run_id, reply.result)
            except rc.ResultRejected:
                self.store.fail(run_id, "output_rejected")
            else:
                if stored:
                    outcome, digest, size = "completed", reply.result_digest, reply.result_bytes
        except ServiceError as exc:
            self.store.fail(run_id, exc.kind)
        except Exception as exc:  # noqa: BLE001 - type only; nothing from the service or the driver is logged
            log.warning("diagnostic run failed (%s)", type(exc).__name__)
            self.store.fail(run_id, "tool_error")
        try:
            self.governance.complete(principal, run["decision_id"], outcome=outcome, result_digest=digest, result_bytes=size,
                                     duration_ms=int((time.monotonic() - started) * 1000))
        except Exception as exc:  # noqa: BLE001
            log.warning("diagnostic completion not recorded (%s)", type(exc).__name__)


class _Dispatch:
    __slots__ = ("token", "invocation_id", "arguments")

    def __init__(self, token: str, invocation_id: str, arguments: dict[str, Any]) -> None:
        self.token, self.invocation_id, self.arguments = token, invocation_id, arguments

    def __repr__(self) -> str:                                        # the token must never reach a log or a traceback
        return "<dispatch>"


def _ref(principal: Principal) -> str:
    from app.assistant_gov.service import principal_ref
    return principal_ref(principal.subject)
