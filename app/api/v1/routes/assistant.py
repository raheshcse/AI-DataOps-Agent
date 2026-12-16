"""Governed assistant invocations (Phase 8.6): admit BEFORE the dashboard dispatches a capability, complete AFTER.

These routes grant no permission. The caller must present a valid token; the capability's own backend permission is then checked
against that caller's OWN roles, and the backend route the dashboard calls next checks it again (it stays authoritative). Admission
does not perform the capability: it runs the VSL gates and durably records the decision. There is no route here that executes,
approves, proposes or edits anything, and none that writes to the ledger except through the governed, code-only event vocabulary.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api.v1.errors import ApiError
from app.api.v1.security import Caller, authenticated, get_services
from app.assistant_gov.service import AssistantGovernance, Principal
from app.identity import principal_from_identity
from app.services.container import Services

router = APIRouter(tags=["assistant-governance"], prefix="/assistant")
DecisionId = Path(..., min_length=5, max_length=64, pattern=r"^agd-[a-f0-9]{32}$")


class AdmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capability_id: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    registry_digest: str = Field(min_length=1, max_length=100)


class CompleteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(pattern=r"^(completed|failed|timeout|rejected_by_backend)$")
    result_digest: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9_.:@-]+$")
    result_bytes: int = Field(default=0, ge=0, le=100_000_000)
    duration_ms: int = Field(default=0, ge=0, le=3_600_000)
    evidence_refs: list[Annotated[str, Field(max_length=80, pattern=r"^[A-Za-z0-9_.:@-]+$")]] = Field(default_factory=list, max_length=20)
    http_status_class: str | None = Field(default=None, pattern=r"^[1-5]xx$")


def _governance(services: Services) -> AssistantGovernance:
    gov = services.assistant_governance
    if gov is None:
        raise ApiError(503, "assistant_governance_unavailable", "Assistant governance is not available in this configuration.")
    return gov


def _principal(caller: Caller) -> Principal:
    ap = principal_from_identity(caller.identity)          # Phase 8.0: permissions come only from the verified roles; never a human
    return Principal(ap.subject, ap.permissions)


@router.post("/invocations/admit")
async def admit(body: AdmitBody, caller: Caller = Depends(authenticated()), services: Services = Depends(get_services)) -> dict[str, Any]:
    gov = _governance(services)
    result = await run_in_threadpool(gov.admit, _principal(caller), body.capability_id, body.arguments, body.registry_digest)
    return result.public()


@router.post("/invocations/{decision_id}/complete")
async def complete(body: CompleteBody, decision_id: str = DecisionId, caller: Caller = Depends(authenticated()),
                   services: Services = Depends(get_services)) -> dict[str, Any]:
    gov = _governance(services)
    result = await run_in_threadpool(lambda: gov.complete(_principal(caller), decision_id, outcome=body.outcome, result_digest=body.result_digest,
                                                          result_bytes=body.result_bytes, duration_ms=body.duration_ms,
                                                          evidence_refs=body.evidence_refs, http_status_class=body.http_status_class))
    return result.public()
