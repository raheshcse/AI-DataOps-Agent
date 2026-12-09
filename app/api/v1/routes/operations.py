"""Operation records (Phase 6 E02, E03, E04, E09). Read routes show the STORED state and reason, never a better one
(LIFE-007). Parameters are masked unless the caller may decide approvals (OD6-05). Cancellation is possible only before
any execution claim; nothing here starts, resumes or executes an operation."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Path, Query

from app.api.v1.errors import ApiError
from app.api.v1.idempotency import run_idempotent
from app.api.v1.schemas import ApprovalItemOut, CancelIn, CancelOut, OperationOut, Page, RecoveryOperationViewOut
from app.api.v1.security import Caller, get_services, require
from app.governance.ledger import GovernanceLedgerError
from app.operations.recovery_mapping import operation_state_for_recovery
from app.operations.states import STATES, InvalidTransition
from app.persistence.operations import OperationNotFound, OperationRecordStore, StaleOperation
from app.recovery import ApprovalDenied
from app.services.approval_api import ApprovalApiService, OperationCannotBeCancelled, may_see_values
from app.services.container import Services
from app.services.recoveries import denial_status

router = APIRouter(tags=["operations"])
OperationId = Path(pattern=r"^op-[0-9a-f]{32}$")
_STATE_PATTERN = "^(" + "|".join(STATES) + ")$"


def _service(services: Services) -> tuple[ApprovalApiService, OperationRecordStore]:
    if services.operations is None or services.approvals is None:
        raise ApiError(503, "operations_unavailable", "Operation records are not available in this configuration.")
    return ApprovalApiService(services.approvals, services.operations), services.operations


def _get(ops: OperationRecordStore, operation_id: str) -> dict:
    op = ops.get(operation_id)
    if op is None:
        raise ApiError(404, "operation_not_found", "No such operation.")
    return op


@router.get("/operations", response_model=Page[OperationOut])
async def list_operations(state: str | None = Query(None, pattern=_STATE_PATTERN),
                          incident_id: str | None = Query(None, min_length=1, max_length=64),
                          limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=10000),
                          caller: Caller = Depends(require("operation:read")),
                          services: Services = Depends(get_services)) -> Page[OperationOut]:
    service, ops = _service(services)
    full = may_see_values(caller.identity.roles)
    rows = ops.list(state=state, incident_id=incident_id, limit=limit, offset=offset)
    return Page[OperationOut](items=[OperationOut(**service.operation_item(r, full=full)) for r in rows],
                              total=ops.count(state=state, incident_id=incident_id), limit=limit, offset=offset)


@router.get("/operations/recoveries/{recovery_id}", response_model=RecoveryOperationViewOut)
async def recovery_operation_view(recovery_id: str = Path(min_length=1, max_length=64),
                                  _: Caller = Depends(require("operation:read")),
                                  services: Services = Depends(get_services)) -> RecoveryOperationViewOut:
    """A v1 recovery shown in the operation states (OD6-12: a read-only mapping; no operation row exists for it)."""
    row = services.store.get_recovery(recovery_id)
    if row is None:
        raise ApiError(404, "recovery_not_found", "No such recovery.")
    approval = None
    if row["approval_request_id"] and services.approvals is not None:
        record = services.approvals.store.get(row["approval_request_id"])
        approval = record.summary() if record else None
    now = services.approvals.clock() if services.approvals is not None else None
    view = operation_state_for_recovery(row, approval, now)
    return RecoveryOperationViewOut(recovery_id=recovery_id, stored_status=row["status"], **view)


@router.get("/operations/{operation_id}", response_model=OperationOut)
async def get_operation(operation_id: str = OperationId, caller: Caller = Depends(require("operation:read")),
                        services: Services = Depends(get_services)) -> OperationOut:
    service, ops = _service(services)
    return OperationOut(**service.operation_item(_get(ops, operation_id), full=may_see_values(caller.identity.roles)))


@router.get("/operations/{operation_id}/approval", response_model=ApprovalItemOut)
async def get_operation_approval(operation_id: str = OperationId, caller: Caller = Depends(require("approval:read")),
                                 services: Services = Depends(get_services)) -> ApprovalItemOut:
    service, ops = _service(services)
    op = _get(ops, operation_id)
    record = services.approvals.store.get(op["approval_request_id"]) if op["approval_request_id"] else None
    if record is None:
        raise ApiError(404, "approval_not_found", "This operation has no approval request.")
    return ApprovalItemOut(**service.approval_item(record, full=may_see_values(caller.identity.roles)))


@router.post("/operations/{operation_id}/cancel", response_model=CancelOut)
async def cancel_operation(body: CancelIn, operation_id: str = OperationId, caller: Caller = Depends(require("approval:cancel")),
                           services: Services = Depends(get_services),
                           idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    service, ops = _service(services)
    full = may_see_values(caller.identity.roles)

    def act() -> tuple[int, dict]:
        try:
            record, op = service.cancel_operation(operation_id, subject=caller.subject, credential=caller.credential,
                                                  reason=body.reason)
        except OperationNotFound as exc:
            raise ApiError(404, "operation_not_found", "No such operation.") from exc
        except (OperationCannotBeCancelled, StaleOperation, InvalidTransition) as exc:
            raise ApiError(409, "invalid_state", "The operation can no longer be cancelled.") from exc
        except ApprovalDenied as exc:
            raise ApiError(denial_status(exc.code), "approval_denied", "The cancellation was refused.",
                           details={"reason": exc.code}) from exc
        except GovernanceLedgerError as exc:  # not recorded, so not cancelled (fail closed)
            raise ApiError(503, "ledger_unavailable", "The cancellation could not be recorded; nothing was changed.") from exc
        return 200, CancelOut(approval=ApprovalItemOut(**service.approval_item(record, full=full)) if record else None,
                              operation=OperationOut(**service.operation_item(op, full=full))).model_dump()

    return run_idempotent(services, caller=caller.subject, route=f"operations.cancel:{operation_id}", key=idempotency_key,
                          payload=body.model_dump(), action=act)
