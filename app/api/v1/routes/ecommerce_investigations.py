"""Governed Ecommerce investigations (Phase 9.9): one question in, one deterministic LangGraph workflow, one counts-only answer out.

Requires ``investigation:run`` AND exactly the ``investigation_runner`` role, like the diagnostic routes. The route grants nothing: every
diagnostic still needs its own admission by the existing governance service, a signed one-shot Invocation Authorisation, the isolated
service and result validation (see app/services/governed_investigations.py). It proposes, approves and remediates nothing. With the
Ecommerce capabilities unregistered (the production state) the answer is ``not_available`` and nothing is admitted or run."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.agent import investigation_workflow as wf
from app.api.v1.errors import ApiError
from app.api.v1.routes.ecommerce import _principal, exact_runner_role
from app.api.v1.security import Caller, get_services, require
from app.services.container import Services
from app.services.governed_investigations import GovernedPorts

router = APIRouter(tags=["ecommerce-investigations"], prefix="/ecommerce/investigations")
DEADLINE_SECONDS = 240.0


class InvestigationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=wf.MAX_QUESTION)


@router.post("")
async def investigate(body: InvestigationBody, request: Request, caller: Caller = Depends(require("investigation:run")),
                      services: Services = Depends(get_services)) -> dict[str, Any]:
    exact_runner_role(caller)
    governance, diagnostics = services.assistant_governance, getattr(services, "ecommerce_diagnostics", None)
    if governance is None or diagnostics is None:
        raise ApiError(503, "ecommerce_diagnostics_not_configured", "Ecommerce diagnostics are not enabled in this configuration.")
    loop = asyncio.get_running_loop()

    def disconnected() -> bool:                  # the caller went away: stop starting new diagnostics (a running one is only asked to cancel)
        try:
            return asyncio.run_coroutine_threadsafe(request.is_disconnected(), loop).result(1.0)
        except Exception:  # noqa: BLE001
            return False

    ports = GovernedPorts(governance, diagnostics, _principal(caller), cancelled=disconnected)
    inv = await run_in_threadpool(lambda: wf.investigate(body.question, ports, ports, cancelled=disconnected, deadline_seconds=DEADLINE_SECONDS))
    return {**inv.to_dict(), "run_ids": list(ports.run_ids)}
