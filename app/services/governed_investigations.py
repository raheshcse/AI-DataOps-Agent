"""The governed ports of the Ecommerce investigation workflow (Phase 9.9).

``app.agent.investigation_workflow`` decides WHAT to run; this module is the only place that turns each step into real, governed calls and
it adds no decision of its own:

    vsl_check  -> the capability must be registered, Class A, read-only, no side effect, and the dispatcher must exist
    admit      -> ``AssistantGovernance.admit`` (the existing VSL gates and durable decision), exact capability, empty arguments
    run        -> ``EcommerceDiagnostics.start`` (signed one-shot Invocation Authorisation, run record) then ``execute`` on a worker thread

There is no other way here to reach the service: no direct client call, no SQL, no token handling. If the capabilities are not registered
(the production state until the owner approves the Phase 9.6 proposal) every tool is refused at the VSL check and nothing is admitted."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from app.agent.investigation_workflow import RunCancelled, RunFailed, RunUncertain
from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from app.assistant_gov.service import AssistantGovernance, Principal
from app.persistence.diagnostic_runs import RunConflict
from app.services.ecommerce_diagnostics import DispatchRefused, EcommerceDiagnostics, RunNotRecorded

TERMINAL = {"completed", "failed"}


class GovernedPorts:
    """Implements the workflow's ``Gateway`` and ``Runner`` for ONE principal. Create one per investigation."""

    def __init__(self, governance: AssistantGovernance, diagnostics: EcommerceDiagnostics, principal: Principal, *,
                 registry_digest: str | None = None, wait_seconds: float = 70.0, poll_seconds: float = 0.25,
                 cancelled: Callable[[], bool] = lambda: False, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.governance, self.diagnostics, self.principal = governance, diagnostics, principal
        self.registry_digest = registry_digest or reg.APPROVED_REGISTRY_DIGEST
        self.wait_seconds, self.poll_seconds, self.cancelled, self.clock, self.sleep = wait_seconds, poll_seconds, cancelled, clock, sleep
        self.run_ids: list[str] = []

    # -- Gateway
    def vsl_check(self, tool: str) -> tuple[bool, str]:
        if tool not in ia.ECOMMERCE_TOOLS:
            return False, "not_a_governed_tool"
        cap = reg.get(ia.capability_for_tool(tool))
        if cap is None:
            return False, "capability_not_registered"
        if cap.cls is not reg.AutonomyClass.A or cap.side_effect != "none":
            return False, "not_class_a_read_only"
        return True, "class_a_read_only"

    def admit(self, tool: str) -> tuple[bool, str, Any]:
        result = self.governance.admit(self.principal, ia.capability_for_tool(tool), {}, self.registry_digest).public()
        if result.get("allowed") is True and isinstance(result.get("decision_id"), str):
            return True, "admitted", result["decision_id"]
        return False, str(result.get("denied_by") or result.get("outcome") or "denied"), None

    # -- Runner
    def run(self, tool: str, decision_id: str) -> dict[str, Any]:
        try:
            run, dispatch = self.diagnostics.start(self.principal, tool, decision_id, {})
        except DispatchRefused as exc:
            raise RunFailed("dispatch_refused:" + exc.reason) from None
        except RunConflict:
            raise RunFailed("another_run_active") from None
        except RunNotRecorded:
            raise RunFailed("run_not_recorded") from None
        run_id = run["run_id"]
        self.run_ids.append(run_id)
        worker = threading.Thread(target=self.diagnostics.execute, args=(run_id, self.principal, dispatch), name="governed-investigation-run", daemon=True)
        worker.start()
        started, store = self.clock(), self.diagnostics.store
        while worker.is_alive():
            worker.join(self.poll_seconds)
            if not worker.is_alive():
                break
            if self.cancelled():
                outcome = store.cancel(run_id, self.principal.subject)
                raise RunCancelled() if outcome == "cancelled" else RunUncertain("cancel_requested")
            if self.clock() - started > self.wait_seconds:
                raise RunUncertain("wait_elapsed")
        row = store.get(run_id, self.principal.subject)
        if row is None:
            raise RunUncertain("run_record_missing")
        if row["status"] == "completed" and isinstance(row["result"], dict):
            return row["result"]
        if row["status"] == "failed":
            if row["error_kind"] == "cancelled":
                raise RunCancelled()
            raise RunFailed(str(row["error_kind"] or "failed"))
        raise RunUncertain("not_terminal:" + str(row["status"]))
