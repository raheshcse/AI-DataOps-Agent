"""The Governance Gateway over HTTP (Phase 6 E01, E10, E12; Phase 7 milestones 7.4 to 7.7).

* ``POST /operations``: propose a typed database update. The Gateway computes every trusted fact; the response says what
  it decided and why. Proposing is not authority: an approvable update still needs a ``recovery_admin`` approval. The
  ``operation:propose`` permission is held by no role until the owner decides OD6-03 / OD6-04, so today every caller gets
  403. There is deliberately no HTTP route that starts execution: approved operations are driven by the Gateway worker
  (``GovernedExecutionService.run_approved``, Phase 6 document 5 §6 X1), which re-checks everything at the time of use.
* ``GET /operations/{id}/evidence``: the correlated ledger trail of one operation, with an honest audit status.
* ``GET /ledger/governance-status``: ledger mode (normal or degraded), chain verification and outbox depth.

Deliberately NOT over HTTP: starting execution, ending ledger-degraded mode (a governance-authority act, like
re-enablement; see ``python -m app.gateway.cli``), and any route that names SQL, a connection, a risk class or an approval.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Path

from app.agent.models import InvestigationReport
from app.api.v1.errors import ApiError
from app.api.v1.idempotency import run_idempotent_async
from app.api.v1.security import Caller, get_services, require
from app.gateway.contracts import InvalidProposal, ProposedAction
from app.gateway.gateway import Requester
from app.services.container import Services

router = APIRouter(tags=["governance-gateway"])
OperationId = Path(pattern=r"^op-[0-9a-f]{32}$")


def _gateway(services: Services) -> Any:
    if services.gateway is None:
        raise ApiError(503, "gateway_unavailable", "The Governance Gateway is not available in this configuration.",
                       details={"reason": services.notes.get("gateway") or services.recovery_unavailable or "not_configured"})
    return services.gateway


@router.post("/operations", status_code=201)
async def propose_operation(body: ProposedAction, caller: Caller = Depends(require("operation:propose")),
                            services: Services = Depends(get_services),
                            idempotency_key: str | None = Header(None, alias="Idempotency-Key")):
    gw = _gateway(services)
    incident = services.store.get_incident(body.incident_id)
    investigation = services.store.get_investigation(body.investigation_id)
    if incident is None:
        raise ApiError(404, "incident_not_found", "No such incident.")
    if investigation is None or investigation.get("incident_id") != body.incident_id:
        raise ApiError(404, "investigation_not_found", "No such investigation for this incident.")
    if not investigation.get("report"):
        raise ApiError(409, "investigation_not_completed", "The investigation has no report yet.")
    report = InvestigationReport.model_validate(investigation["report"])

    async def act() -> tuple[int, dict]:
        try:
            requester = Requester.from_subject(caller.subject)
            decision = await gw.gateway.propose(body, report=report, requester=requester, link_records=True)
        except InvalidProposal as exc:
            raise ApiError(422, "invalid_proposal", "The proposal was refused.", details={"reason": exc.code}) from exc
        return (201 if decision.created else 200), decision.as_dict()

    return await run_idempotent_async(services, caller=caller.subject, route="operations.propose", key=idempotency_key,
                                      payload=body.model_dump(), action=act)


@router.get("/operations/{operation_id}/evidence")
async def operation_evidence(operation_id: str = OperationId, caller: Caller = Depends(require("operation:read")),
                             services: Services = Depends(get_services)) -> dict:
    gw = _gateway(services)
    op = services.operations.get(operation_id) if services.operations is not None else None
    if op is None:
        raise ApiError(404, "operation_not_found", "No such operation.")
    evidence = gw.ledger.evidence_for(operation_id)
    grant = gw.execution.grants.for_operation(operation_id)
    evidence.update({
        "state": op["state"], "state_reason": op["state_reason"], "ledger_commit_state": op["ledger_commit_state"],
        "execution_status": op["execution_status"], "verification_status": op["verification_status"],
        "uncertain_kind": op.get("uncertain_kind"), "authorisation_decision_id": op.get("authorisation_decision_id"),
        "approval_request_id": op.get("approval_request_id"),
        "grant": None if grant is None else {"grant_id": grant["grant_id"], "state": grant["state"],
                                             "issued_at": grant["issued_at"], "expires_at": grant["expires_at"]},
        "transitions": [{"from": e["from_state"], "to": e["to_state"], "reason": e["reason_code"], "at": e["occurred_at"]}
                        for e in services.operations.events(operation_id)],
    })
    return evidence


@router.get("/ledger/governance-status")
async def ledger_governance_status(caller: Caller = Depends(require("ledger:read")),
                                   services: Services = Depends(get_services)) -> dict:
    gw = _gateway(services)
    status = gw.ledger.status()
    status.update({"write_targets_approved": len(gw.registry.write_targets),
                   "writer_ready": not gw.writer_readiness, "writer_reasons": list(gw.writer_readiness),
                   "verifier_ready": not gw.verifier_readiness, "verifier_reasons": list(gw.verifier_readiness),
                   "policy_set_version": gw.gateway.policy.version})
    return status
