"""Gateway contracts (Phase 6 document 5 §5, document 9 E01). One closed input, one explicit output.

``ProposedAction`` is everything a proposer may supply. It has no field for a risk class, environment class, policy,
approval, identity, permission, expiry, idempotency key, operation id, SQL text or connection: an attempt to send one is
refused with ``invalid_proposal`` (extra fields forbidden), never silently stripped, so the attempt is visible.

``GatewayDecision`` is the explainable result: the outcome, every reason code, and the facts the Gateway computed itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

_ID = r"^[A-Za-z0-9_.:-]{1,64}$"
_REF = r"^[A-Za-z0-9_.:-]{1,40}$"


class ProposedAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action_type: str = Field(min_length=1, max_length=64)
    parameters: dict[str, Any]
    incident_id: str = Field(pattern=_ID)
    investigation_id: str = Field(pattern=_ID)
    evidence_refs: list[str] = Field(default_factory=list, max_length=20)
    reason: str = Field(default="", max_length=500)

    def cited(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(self.evidence_refs))


class InvalidProposal(Exception):
    """G1 refused the proposal before any operation existed. ``code`` and ``fields`` are safe to show (no values)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class GatewayDecision:
    outcome: str                         # ALLOW_AUTONOMOUS | REQUIRE_APPROVAL | BLOCK
    decision_id: str
    operation_id: str | None
    state: str
    reasons: tuple[str, ...]
    risk_class: str
    risk_rule: str
    environment_class: str
    policy_set_version: str
    approval_request_id: str | None = None
    created: bool = True                 # False: an identical open operation already existed and is returned unchanged
    ledger_entry_ids: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {"outcome": self.outcome, "decision_id": self.decision_id, "operation_id": self.operation_id,
                "state": self.state, "reasons": list(self.reasons), "risk_class": self.risk_class,
                "risk_rule": self.risk_rule, "environment_class": self.environment_class,
                "policy_set_version": self.policy_set_version, "approval_request_id": self.approval_request_id,
                "created": self.created}
