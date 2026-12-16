"""Ecommerce diagnostic runs (Phase 9.3). Requires ``investigation:run`` AND exactly the ``investigation_runner`` role; grants nothing.

The route can only START a run for a decision that was already admitted by the existing governance service, with exactly the
admitted arguments. ``database:read`` is neither required nor granted. The service credential and the authorisation never appear
in a response. Reads and cancellation are limited to the caller's own runs. Until the Ecommerce capabilities are registered
(Phase 9.6) and the event vocabulary is ratified, no decision can be admitted and every start is refused here."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.errors import ApiError
from app.api.v1.idempotency import run_idempotent
from app.api.v1.security import Caller, get_services, require
from app.assistant_gov import invocation_auth as ia
from app.assistant_gov.service import Principal
from app.identity import principal_from_identity
from app.persistence.diagnostic_runs import RunConflict
from app.services.container import Services
from app.services.ecommerce_diagnostics import DispatchRefused, RunNotRecorded
from app.services.ecommerce_messages import EXPLANATIONS, result_explanation  # noqa: F401  (EXPLANATIONS re-exported)

router = APIRouter(tags=["ecommerce-diagnostics"], prefix="/ecommerce/diagnostics")
REQUIRED_ROLES = {"investigation_runner"}
RunId = Path(..., min_length=5, max_length=64, pattern=r"^dgr-[a-f0-9]{32}$")
ToolName = Path(..., min_length=1, max_length=64, pattern=r"^[a-z_]+$")


class StartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: str = Field(pattern=r"^agd-[a-f0-9]{32}$")
    arguments: dict[str, Any] = Field(default_factory=dict)


def exact_runner_role(caller: Caller) -> Caller:
    """The exact role, not merely the permission: the operator and investigator roles also hold ``database:read`` and are refused.
    Called first in every route, after ``require("investigation:run")`` has authenticated the caller."""
    if set(caller.identity.roles) != REQUIRED_ROLES:
        raise ApiError(403, "forbidden", "You do not have permission for this operation.")
    return caller


def _principal(caller: Caller) -> Principal:
    ap = principal_from_identity(caller.identity)
    return Principal(ap.subject, ap.permissions)


def _service(services: Services):
    svc = getattr(services, "ecommerce_diagnostics", None)
    if svc is None:
        raise ApiError(503, "ecommerce_diagnostics_not_configured", "Ecommerce diagnostics are not enabled in this configuration.")
    return svc


def _public(run: dict[str, Any]) -> dict[str, Any]:
    keys = ("run_id", "decision_id", "tool", "arguments", "status", "error_kind", "result", "result_digest", "result_bytes", "created_at",
            "started_at", "completed_at", "deadline_at", "cancel_requested_at")
    out = {k: run[k] for k in keys}
    if run["error_kind"] in EXPLANATIONS:
        out["error_message"] = EXPLANATIONS[run["error_kind"]]
    diagnostic_message = result_explanation(run.get("result"))
    if diagnostic_message:
        out["diagnostic_message"] = diagnostic_message           # the run completed, but the diagnostic itself reported an error code
    if run["cancel_requested_at"] and run["status"] == "running":
        out["cancellation"] = "requested"       # NOT confirmed: the worker is still running and accounted for
    elif run["cancel_requested_at"] and run["status"] == "completed":
        out["cancellation"] = "not_effective"    # the diagnostic finished before the request could take effect
    elif run["cancel_requested_at"]:
        out["cancellation"] = "worker_exited"    # the worker is gone; the service-side read ran to its own limit
    elif run["error_kind"] == "cancelled":
        out["cancellation"] = "confirmed_before_start"
    return out


@router.post("/runs/{run_id}/cancel")
async def cancel_run(response: Response, run_id: str = RunId, caller: Caller = Depends(require("investigation:run")),
                     services: Services = Depends(get_services)) -> dict[str, Any]:
    """A pending run is cancelled for certain (nothing was sent): 200. A RUNNING run only records the request: 202, the run stays
    ``running`` and ``cancellation`` says ``requested`` until the worker has exited. The database operation is never claimed stopped."""
    exact_runner_role(caller)
    svc = _service(services)
    outcome = svc.store.cancel(run_id, caller.subject)
    if outcome is None:
        raise ApiError(404, "run_not_found", "No active run of yours has that id.")
    response.status_code = 200 if outcome == "cancelled" else 202
    return _public(svc.store.get(run_id, caller.subject))


@router.get("/runs/{run_id}")
async def get_run(run_id: str = RunId, caller: Caller = Depends(require("investigation:run")), services: Services = Depends(get_services)) -> dict[str, Any]:
    exact_runner_role(caller)
    run = _service(services).store.get(run_id, caller.subject)
    if run is None:
        raise ApiError(404, "run_not_found", "No run of yours has that id.")
    return _public(run)


@router.get("/runs")
async def list_runs(caller: Caller = Depends(require("investigation:run")), services: Services = Depends(get_services)) -> list[dict[str, Any]]:
    exact_runner_role(caller)
    return [_public(r) for r in _service(services).store.list_own(caller.subject)]


@router.post("/{tool}", status_code=202)
async def start_run(body: StartBody, background: BackgroundTasks, tool: str = ToolName, caller: Caller = Depends(require("investigation:run")),
                    services: Services = Depends(get_services), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    exact_runner_role(caller)
    if tool not in ia.ECOMMERCE_TOOLS:
        raise ApiError(404, "unknown_tool", "No such diagnostic tool.")
    svc = _service(services)
    principal = _principal(caller)

    def action() -> tuple[int, Any]:
        try:
            run, dispatch = svc.start(principal, tool, body.decision_id, body.arguments)
        except DispatchRefused as exc:
            raise ApiError(403, "dispatch_refused", "This invocation is not authorised.", details={"reason": exc.reason})
        except RunConflict as exc:
            raise ApiError(409, "diagnostic_run_conflict", "A run of yours is already active.",
                           details={"reason": exc.code, "authorisation_consumed": exc.authorisation_spent,
                                    **({"run_id": exc.existing["run_id"]} if exc.existing else {})})
        except RunNotRecorded:
            raise ApiError(503, "diagnostic_run_not_recorded", "The run could not be recorded. The admission is consumed and nothing was run; "
                           "admit a new decision to try again.", details={"authorisation_consumed": True})
        background.add_task(svc.execute, run["run_id"], principal, dispatch)
        return 202, _public(run)

    return run_idempotent(services, caller=caller.subject, route=f"POST /ecommerce/diagnostics/{tool}", key=idempotency_key,
                          payload={"decision_id": body.decision_id, "arguments": body.arguments}, action=action)
