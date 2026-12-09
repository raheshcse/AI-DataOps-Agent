"""The Governance Gateway (Phase 7 milestone 7.4; Phase 6 document 5 §4, stages G1 to G5).

The single entry point for a proposed database update:

    G1 validate (closed schema, catalogue)  ->  G3 resolve the target (environment registry)  ->  G2 classify (risk-policy-v2)
    ->  G4 the compiled VSL gates (GovernedActionService.evaluate)  ->  policy set PSET-000001 decides
    ->  G5 REQUIRE_APPROVAL: a digest-v2 approval request  |  BLOCK: the operation ends BLOCKED

Nothing here executes anything. Execution is a separate, later step (``app.gateway.execution``) that re-checks every one
of these facts at the time of use. Each stage writes its evidence to the VerbaLedger before the next one starts (CP-1);
if the ledger cannot record, the proposal ends BLOCKED and no approval request is shown. Any unexpected error ends the
operation BLOCKED with ``governance_error``: an error is never an approval.

Trusted facts (risk class, environment class, policy set, requester, expiry, idempotency key, operation id) are always
computed here, never taken from the proposer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from vsl_core.exceptions import AutomationDeniedException

from app.agent.models import InvestigationReport
from app.gateway.contracts import GatewayDecision, InvalidProposal, ProposedAction
from app.gateway.environments import EnvironmentRegistry, Resolution
from app.gateway.ledger_service import LedgerService, LedgerUnavailable
from app.gateway.policy_set import ALLOW_AUTONOMOUS, BLOCK, REQUIRE_APPROVAL, PolicySet
from app.gateway.risk import RiskClassification, classify_database_update
from app.governance.ledger import GovernanceLedgerError
from app.governance.ledger_port import LedgerEvent
from app.governance.policy import EvidenceMeta, GateInput
from app.governance.workflow import GovernedActionService
from app.operations.catalogue import KIND, key_text, validate_database_update
from app.operations.model import NewOperation
from app.operations.states import BLOCKED, PENDING_APPROVAL, PROPOSED, VALIDATING
from app.persistence.database import StoreError
from app.persistence.operations import OperationRecordStore
from app.recovery.actions import ActionRejected, ValidatedAction
from app.recovery.approval_integrity import has_reserved_prefix, normalise_subject
from app.recovery.approvals import ApprovalDenied, ApprovalService, evidence_digest, idempotency_key
from app.recovery.workflow import default_evidence_policy

log = logging.getLogger("app.gateway")
ACTOR = "gateway"


def new_decision_id() -> str:
    return "gwd-" + uuid.uuid4().hex


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(domain: bytes, value: Any) -> str:
    return hashlib.sha256(domain + canonical(value).encode("utf-8")).hexdigest()


def expected_before_digest(params: Mapping[str, Any]) -> str:
    return sha256_hex(b"vsl.expected_before.v1\n", params["expected_before"])


def binding_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Requester:
    subject: str
    kind: str                      # human | agent
    on_behalf_of: str | None = None

    @classmethod
    def from_subject(cls, subject: str, on_behalf_of: str | None = None) -> "Requester":
        who = normalise_subject(subject)
        if who.startswith(("policy:", "service:")) or not who:
            raise InvalidProposal("invalid_requester")
        kind = "agent" if who.startswith("agent:") else "human"
        if on_behalf_of is not None and has_reserved_prefix(on_behalf_of):
            raise InvalidProposal("invalid_requester")
        return cls(subject, kind, on_behalf_of)


def evidence_from_report(report: InvestigationReport) -> tuple[EvidenceMeta, ...]:
    return tuple(EvidenceMeta(e.evidence_id, e.tool, e.status, e.collected_at or "", report.investigation_id)
                 for e in report.evidence)


def build_binding(*, operation_id: str, action: ValidatedAction, resolution: Resolution, classification: RiskClassification,
                  policy: PolicySet, requester: Mapping[str, Any], evidence_refs: list[str], evidence_set_digest: str,
                  report_status: str, expires_at: str, idem_key: str) -> dict[str, Any]:
    """The digest-v2 binding of a database update (Phase 6 document 3). Built only from validated, trusted values; the same
    function rebuilds it from current server state at the time of use (G6/G7)."""
    p = action.parameters
    return {
        "v": 2, "operation_id": operation_id, "kind": KIND, "action_type": action.action_type,
        "environment": {"id": resolution.environment_id, "class": resolution.environment_class},
        "target": {"server_ref": resolution.server_ref, "database": p["database"], "schema": p["db_schema"], "table": p["table"]},
        "scope": {"permitted_fields": sorted(p["new_values"]), "key_columns": [p["key_column"]],
                  "key_values": list(p["key_values"])},
        "parameters": dict(p), "expected_before_digest": expected_before_digest(p),
        "evidence_refs": sorted(evidence_refs), "evidence_set_digest": evidence_set_digest, "report_status": report_status,
        "risk_class": classification.risk_class, "risk_rule": classification.rule,
        "risk_policy_version": classification.version, "policy_set_version": policy.version,
        "policy_set_digest": policy.digest, "requester": dict(requester), "expires_at": expires_at,
        "idempotency_key": idem_key,
    }


class GovernanceGateway:
    def __init__(self, *, governed: GovernedActionService, approvals: ApprovalService, operations: OperationRecordStore,
                 ledger: LedgerService, registry: EnvironmentRegistry, policy: PolicySet,
                 clock: Callable[[], datetime] | None = None) -> None:
        self.governed, self.approvals, self.operations = governed, approvals, operations
        self.ledger, self.registry, self.policy = ledger, registry, policy
        self.clock = clock or approvals.clock
        self.evidence_policy = default_evidence_policy()

    # ------------------------------------------------------------------------------------------ G1
    def validate(self, proposal: ProposedAction) -> ValidatedAction:
        try:
            return validate_database_update(proposal.action_type, proposal.parameters)
        except ActionRejected as exc:
            code = "unknown_action" if "unknown" in str(exc) else "invalid_parameters"
            raise InvalidProposal(code, str(exc)) from None

    def resolve(self, action: ValidatedAction) -> Resolution:
        p = action.parameters
        return self.registry.resolve(environment_id=p["environment_id"], database=p["database"], schema=p["db_schema"],
                                     table=p["table"], key_column=p["key_column"], fields=frozenset(p["new_values"]))

    def classify(self, action: ValidatedAction, resolution: Resolution) -> RiskClassification:
        limits = self.policy.limits
        return classify_database_update(action.action_type, action.parameters, resolution,
                                        moderate_max_keys=limits.moderate_max_keys, hard_cap_keys=limits.hard_cap_keys)

    # ------------------------------------------------------------------------------------------ entry point
    async def propose(self, proposal: ProposedAction, *, report: InvestigationReport, requester: Requester,
                      link_records: bool = False) -> GatewayDecision:
        """Govern one proposed database update. Returns the decision; never executes. ``link_records``: the caller has
        verified that the incident and investigation exist in the operations database, so the record may reference them."""
        decision_id = new_decision_id()
        if report.investigation_id != proposal.investigation_id:
            await self._refuse(decision_id, "investigation_mismatch", requester)
        try:
            action = self.validate(proposal)
        except InvalidProposal as exc:
            await self._refuse(decision_id, exc.code, requester, action_type=proposal.action_type)
            raise
        resolution = self.resolve(action)
        classification = self.classify(action, resolution)
        meta = evidence_from_report(report)
        refs = list(proposal.cited())
        evd = evidence_digest(meta)
        idem = idempotency_key(proposal.incident_id, action.action_type, action.parameters, action.target)
        expires = self.clock() + self.policy.approval_ttl
        p = action.parameters
        new = NewOperation(
            kind=KIND, action_type=action.action_type,
            proposal_digest=sha256_hex(b"vsl.proposal.v1\n", proposal.model_dump()),
            evidence_refs=tuple(refs), evidence_set_digest=evd, report_status=report.status,
            requested_by=requester.subject, requester_kind=requester.kind, on_behalf_of=requester.on_behalf_of,
            environment_id=resolution.environment_id, environment_class=resolution.environment_class,
            target={"server_ref": resolution.server_ref, "database": p["database"], "schema": p["db_schema"], "table": p["table"]},
            scope={"permitted_fields": sorted(p["new_values"]), "key_columns": [p["key_column"]],
                   "key_values": sorted(key_text(k) for k in p["key_values"])},
            parameters=dict(p), risk_class=classification.risk_class, risk_rule=classification.rule,
            risk_policy_version=classification.version, policy_set_version=self.policy.version,
            policy_set_digest=self.policy.digest, idempotency_key=idem, reason_text=proposal.reason or None,
            incident_id=proposal.incident_id if link_records else None,
            investigation_id=proposal.investigation_id if link_records else None, expected_before_digest=expected_before_digest(p),
            expires_at=binding_time(expires))
        op, created = self.operations.create(new, actor=ACTOR)
        if not created:  # duplicate-request protection: the open operation for the same request is returned unchanged
            return self._decision_of(op, created=False)
        operation_id = op["operation_id"]
        entries: list[str] = []
        try:
            receipt = self.ledger.commit(LedgerEvent("EV-01", decision_id, operation_id, {
                "action_type": action.action_type, "requested_by": _code(requester.subject), "requester_kind": requester.kind,
                "incident_id": proposal.incident_id, "investigation_id": proposal.investigation_id,
                "proposal_digest": op["proposal_digest"], "idempotency_key": idem}))
            entries.append(receipt.entry_id)
            op = self.operations.transition(operation_id, to_state=VALIDATING, reason="validation_started", actor=ACTOR,
                                            expected_state=PROPOSED, expected_version=op["version"])
            receipt = self.ledger.commit(LedgerEvent("EV-03", decision_id, operation_id, {
                "risk_class": classification.risk_class, "risk_rule": classification.rule,
                "risk_policy_version": classification.version, "keys": len(p["key_values"]),
                "fields": len(p["new_values"])}, caused_by=receipt.entry_id))
            entries.append(receipt.entry_id)
            receipt = self.ledger.commit(LedgerEvent("EV-04", decision_id, operation_id, {
                "environment_id": resolution.environment_id, "environment_class": resolution.environment_class,
                "target_reasons": list(resolution.reasons), "protected_database": resolution.protected_database},
                caused_by=receipt.entry_id))
            entries.append(receipt.entry_id)
            gates = await self.governed.evaluate(GateInput(
                action=action.action_type, report_status=report.status, cited_evidence_ids=tuple(refs),
                known_evidence_ids=tuple(m.evidence_id for m in meta), approval=None, evidence=meta,
                evidence_policy=self.evidence_policy, investigation_id=report.investigation_id,
                evaluated_at=self.clock()), decision_id=decision_id, caused_by=receipt.entry_id)
            entries.extend(gates.entry_ids)
            outcome = self.policy.decide(
                risk_class=classification.risk_class, environment_class=resolution.environment_class,
                target_reasons=resolution.reasons, suspended=gates.suspended, allowlisted=gates.allowlisted,
                failed_preconditions=gates.failed_preconditions, ledger_healthy=self.ledger.healthy())
            final = outcome.outcome
            reasons = outcome.reasons
            if final == ALLOW_AUTONOMOUS:  # no autonomous rule exists in PSET-000001; a set that has one needs D15 enablement
                final, reasons = BLOCK, ("autonomous_execution_not_enabled",)
            receipt = self.ledger.commit(LedgerEvent("EV-05", decision_id, operation_id, {
                "policy_set_version": self.policy.version, "policy_set_digest": self.policy.digest,
                "policy_outcome": final, "reasons": list(reasons)[:25], "suspended": gates.suspended,
                "allowlisted": gates.allowlisted, "failed_preconditions": list(gates.failed_preconditions)},
                caused_by=entries[-1]))
            entries.append(receipt.entry_id)
            receipt = self.ledger.commit(LedgerEvent("EV-08", decision_id, operation_id, {
                "authorisation_outcome": final, "reasons": list(reasons)[:25]}, caused_by=receipt.entry_id))
            entries.append(receipt.entry_id)
            invariants = canonical({"suspended": gates.suspended, "allowlisted": gates.allowlisted,
                                    "failed_preconditions": list(gates.failed_preconditions), "reasons": list(reasons)})
            if final == BLOCK:
                op = self.operations.transition(operation_id, to_state=BLOCKED, reason=_code(reasons[0]), actor=ACTOR,
                                                expected_state=VALIDATING, expected_version=op["version"],
                                                details={"authorisation_outcome": BLOCK, "authorisation_decision_id": decision_id,
                                                         "invariant_result_json": invariants, "failure_code": _code(reasons[0])})
                return self._result(final, decision_id, op, reasons, classification, resolution, entries)
            # G5: REQUIRE_APPROVAL -> a digest-v2 request, recorded in the ledger by the approval service before it exists
            binding = build_binding(operation_id=operation_id, action=action, resolution=resolution,
                                    classification=classification, policy=self.policy,
                                    requester={"subject": requester.subject, "kind": requester.kind,
                                               "on_behalf_of": requester.on_behalf_of},
                                    evidence_refs=refs, evidence_set_digest=evd, report_status=report.status,
                                    expires_at=binding_time(expires), idem_key=idem)
            record = self.approvals.create_request_v2(
                binding=binding, incident_id=proposal.incident_id, action=action, reason=proposal.reason or "database update",
                governance_state="active", caused_by=receipt.entry_id, decision_id=decision_id, evidence_meta=meta,
                investigation_id=report.investigation_id)
            op = self.operations.attach_approval(operation_id, approval_request_id=record.request_id, digest_version=2,
                                                 expected_version=op["version"])
            op = self.operations.transition(operation_id, to_state=PENDING_APPROVAL, reason="approval_required",
                                            actor=ACTOR, expected_state=VALIDATING, expected_version=op["version"],
                                            details={"authorisation_outcome": REQUIRE_APPROVAL,
                                                     "authorisation_decision_id": decision_id,
                                                     "invariant_result_json": invariants})
            return self._result(final, decision_id, op, reasons, classification, resolution, entries, record.request_id)
        except AutomationDeniedException:
            return self._block_after_error(operation_id, decision_id, "unexpected_denial", classification, resolution, entries)
        except (LedgerUnavailable, GovernanceLedgerError):
            return self._block_after_error(operation_id, decision_id, "ledger_commit_failed", classification, resolution, entries)
        except ApprovalDenied as exc:
            return self._block_after_error(operation_id, decision_id, "approval_request_refused:" + _code(exc.code)[:40],
                                           classification, resolution, entries)
        except Exception as exc:  # noqa: BLE001 - fail closed: an error is never an approval
            log.warning("gateway error", extra={"operation_id": operation_id, "error": type(exc).__name__})
            return self._block_after_error(operation_id, decision_id, "governance_error", classification, resolution, entries)

    # ------------------------------------------------------------------------------------------ helpers
    async def _refuse(self, decision_id: str, code: str, requester: Requester, *, action_type: str | None = None) -> None:
        """Record a G1 refusal (EV-02, no operation exists) and raise InvalidProposal. A ledger failure does not turn a
        refusal into anything else: the proposal is refused either way."""
        fields: dict[str, Any] = {"refusal": _code(code), "requested_by": _code(requester.subject)}
        if action_type and _code(action_type) == action_type:
            fields["action_type"] = action_type
        try:
            self.ledger.commit(LedgerEvent("EV-02", decision_id, None, fields))
        except (LedgerUnavailable, GovernanceLedgerError):
            pass
        raise InvalidProposal(code)

    def _block_after_error(self, operation_id: str, decision_id: str, reason: str, classification: RiskClassification,
                           resolution: Resolution, entries: list[str]) -> GatewayDecision:
        op = self.operations.get(operation_id)
        try:
            if op is not None and op["state"] == PROPOSED:
                op = self.operations.transition(operation_id, to_state=VALIDATING, reason="validation_started", actor=ACTOR,
                                                expected_state=PROPOSED, expected_version=op["version"])
            if op is not None and op["state"] == VALIDATING:
                op = self.operations.transition(operation_id, to_state=BLOCKED, reason=_code(reason), actor=ACTOR,
                                                expected_state=VALIDATING, expected_version=op["version"],
                                                details={"authorisation_outcome": BLOCK,
                                                         "authorisation_decision_id": decision_id,
                                                         "failure_code": _code(reason),
                                                         "ledger_commit_state": "degraded" if "ledger" in reason else "not_recorded"})
        except StoreError:
            op = self.operations.get(operation_id)
        state = op["state"] if op else BLOCKED
        return GatewayDecision(BLOCK, decision_id, operation_id, state, (reason,), classification.risk_class,
                               classification.rule, resolution.environment_class, self.policy.version, None, True,
                               tuple(entries))

    def _result(self, outcome: str, decision_id: str, op: Mapping[str, Any], reasons: tuple[str, ...],
                classification: RiskClassification, resolution: Resolution, entries: list[str],
                request_id: str | None = None) -> GatewayDecision:
        return GatewayDecision(outcome, decision_id, op["operation_id"], op["state"], tuple(reasons),
                               classification.risk_class, classification.rule, resolution.environment_class,
                               self.policy.version, request_id or op.get("approval_request_id"), True, tuple(entries))

    def _decision_of(self, op: Mapping[str, Any], *, created: bool) -> GatewayDecision:
        outcome = op.get("authorisation_outcome") or ("REQUIRE_APPROVAL" if op["state"] == PENDING_APPROVAL else "BLOCK")
        return GatewayDecision(outcome, op.get("authorisation_decision_id") or "", op["operation_id"], op["state"],
                               ("duplicate_of_open_operation",), op["risk_class"], op["risk_rule"], op["environment_class"],
                               op["policy_set_version"], op.get("approval_request_id"), created)


def _code(value: object) -> str:
    text = re.sub(r"[^A-Za-z0-9_.:@-]", "_", str(value))[:64]
    return text or "unknown"
