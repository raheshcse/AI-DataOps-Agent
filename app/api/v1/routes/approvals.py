"""Approval status and decisions. Decisions are RELAYED to the Phase 7 ApprovalService with the caller's own
credential; the service authenticates it and checks the per-action permission. A body can only say approve/reject:
it cannot name an approver, and the only authority is the verified token."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Path, Query

from app.api.v1.errors import ApiError
from app.api.v1.mappers import approval_out, recovery_out, services_now
from app.api.v1.idempotency import run_idempotent
from app.api.v1.schemas import ApprovalItemOut, ApprovalOut, CancelIn, CancelOut, DecisionIn, DecisionOut, OperationOut, Page, V2DecisionOut
from app.api.v1.security import Caller, get_services, require
from app.recovery import ApprovalDenied
from app.services.approval_api import ApprovalApiService, may_see_values
from app.services.container import Services
from app.services.recoveries import denial_status

router = APIRouter(tags=["approvals"])
RequestId = Path(min_length=1, max_length=64)


def _approvals(services: Services):
    if services.approvals is None:
        raise ApiError(503, "approvals_unavailable", "Approvals are not available in this configuration.")
    return services.approvals


def approval_api(services: Services) -> ApprovalApiService:
    return ApprovalApiService(_approvals(services), services.operations)


def denied(exc: ApprovalDenied) -> ApiError:
    return ApiError(denial_status(exc.code), "approval_denied", "The approval request was refused.", details={"reason": exc.code})


@router.get("/approvals", response_model=Page[ApprovalItemOut])
async def list_approvals(status: str = Query("pending", pattern="^(pending|approved|rejected|expired|cancelled|consumed)$"),
                         risk_class: str | None = Query(None, pattern="^(LOW|MODERATE|HIGH)$"),
                         environment_id: str | None = Query(None, min_length=1, max_length=64),
                         action_type: str | None = Query(None, min_length=1, max_length=64),
                         limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
                         caller: Caller = Depends(require("approval:list")),
                         services: Services = Depends(get_services)) -> Page[ApprovalItemOut]:
    """The approval queue (Phase 6 E05), oldest expiry first. Values are masked unless the caller may decide (OD6-05)."""
    items, total = approval_api(services).queue(full=may_see_values(caller.identity.roles), status=status, risk_class=risk_class,
                                                environment_id=environment_id, action_type=action_type, limit=limit, offset=offset)
    return Page[ApprovalItemOut](items=[ApprovalItemOut(**i) for i in items], total=total, limit=limit, offset=offset)


@router.get("/approvals/{request_id}", response_model=ApprovalOut)
async def get_approval(request_id: str = RequestId, _: Caller = Depends(require("approval:read")),
                       services: Services = Depends(get_services)) -> ApprovalOut:
    record = _approvals(services).store.get(request_id)
    if record is None:
        raise ApiError(404, "approval_not_found", "No such approval request.")
    return approval_out(record.summary(), services_now(services))


@router.post("/approvals/{request_id}/decision", response_model=DecisionOut,
             responses={200: {"description": "DecisionOut for v1 recovery approvals; V2DecisionOut (nothing executed) for v2"}})
async def decide(body: DecisionIn, request_id: str = RequestId, caller: Caller = Depends(require("approval:decide")),
                 services: Services = Depends(get_services),
                 idempotency_key: str | None = Header(None, alias="Idempotency-Key")) -> DecisionOut:
    approvals = _approvals(services)
    if approvals.is_v2(request_id):  # v2: record the decision only; never resumes or executes anything
        return _decide_v2(services, caller, request_id, body, idempotency_key)  # type: ignore[return-value]
    try:  # v1 recovery approvals: unchanged behaviour (D14)
        if services.recoveries is not None:
            summary, recovery = await services.recoveries.decide(request_id=request_id, decision=body.decision,
                                                                 credential=caller.credential, reason=body.reason)
        else:  # approvals exist but recovery is off: record the decision only; nothing can execute
            record = approvals.approve(request_id, caller.credential, body.reason) if body.decision == "approve" \
                else approvals.reject(request_id, caller.credential, body.reason)
            summary, recovery = record.summary(), None
    except ApprovalDenied as exc:
        raise ApiError(denial_status(exc.code), "approval_denied", "The approval decision was refused.", details={"reason": exc.code})
    return DecisionOut(approval=approval_out(summary, services_now(services)), recovery=recovery_out(services, recovery) if recovery else None)


def _decide_v2(services: Services, caller: Caller, request_id: str, body: DecisionIn, key: str | None):
    service = approval_api(services)
    full = may_see_values(caller.identity.roles)

    def act() -> tuple[int, dict]:
        try:
            record, op = service.decide(request_id, body.decision, caller.credential, body.reason)
        except ApprovalDenied as exc:
            raise denied(exc) from exc
        out = V2DecisionOut(approval=ApprovalItemOut(**service.approval_item(record, full=full)),
                            operation=OperationOut(**service.operation_item(op, full=full)) if op else None, executed=False)
        return 200, out.model_dump()

    return run_idempotent(services, caller=caller.subject, route=f"approvals.decision:{request_id}", key=key,
                          payload=body.model_dump(), action=act)


@router.post("/approvals/{request_id}/cancel", response_model=CancelOut)
async def cancel_approval(body: CancelIn, request_id: str = RequestId, caller: Caller = Depends(require("approval:cancel")),
                          services: Services = Depends(get_services),
                          idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    """Withdraw a v2 approval request before any execution claim (Phase 6 E08). v1 recovery approvals are refused (D14)."""
    service = approval_api(services)
    full = may_see_values(caller.identity.roles)

    def act() -> tuple[int, dict]:
        try:
            record, op = service.cancel_approval(request_id, caller.credential, body.reason)
        except ApprovalDenied as exc:
            raise denied(exc) from exc
        return 200, CancelOut(approval=ApprovalItemOut(**service.approval_item(record, full=full)),
                              operation=OperationOut(**service.operation_item(op, full=full)) if op else None).model_dump()

    return run_idempotent(services, caller=caller.subject, route=f"approvals.cancel:{request_id}", key=idempotency_key,
                          payload=body.model_dump(), action=act)

