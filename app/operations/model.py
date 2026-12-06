"""The input shape of a new operation record (Phase 6 document 4 §3) and its validation.

Every field here is computed by trusted backend code (the Governance Gateway from milestone 7.4). Nothing is taken from
agent input without validation, and risk, environment class and policy version are never model-supplied (RISK-001).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping

from app.recovery.approval_integrity import has_reserved_prefix, normalise_subject

KINDS = frozenset({"recovery_action", "database_update"})
REQUESTER_KINDS = frozenset({"human", "agent"})
ENVIRONMENT_CLASSES = frozenset({"production", "non_production_approved", "non_production_unapproved", "unknown"})
RISK_CLASSES = frozenset({"LOW", "MODERATE", "HIGH", "CRITICAL", "UNKNOWN"})

_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_EVIDENCE_DIGEST = re.compile(r"^evd-[0-9a-f]{40}$")
_IDEMPOTENCY = re.compile(r"^idem-[0-9a-f]{40}$")
_POLICY_SET = re.compile(r"^PSET-[0-9]{6}$")
_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,40}$")
_SUBJECT = re.compile(r"^[^\x00-\x1f\x7f]{1,64}$")
_OPERATION_ID = re.compile(r"^op-[0-9a-f]{32}$")


class InvalidOperation(ValueError):
    def __init__(self, field_name: str) -> None:
        super().__init__(f"invalid_operation:{field_name}")
        self.field = field_name


def new_operation_id() -> str:
    """Server-generated, never derived from caller input (Phase 6 document 4 §3)."""
    return "op-" + uuid.uuid4().hex


def is_operation_id(value: object) -> bool:
    return isinstance(value, str) and bool(_OPERATION_ID.match(value))


@dataclass(frozen=True)
class NewOperation:
    kind: str
    action_type: str
    proposal_digest: str
    evidence_refs: tuple[str, ...]
    evidence_set_digest: str
    report_status: str
    requested_by: str
    requester_kind: str
    environment_id: str
    environment_class: str
    target: Mapping[str, Any]
    risk_class: str
    risk_rule: str
    risk_policy_version: str
    policy_set_version: str
    policy_set_digest: str
    idempotency_key: str
    scope: Mapping[str, Any] = field(default_factory=dict)
    parameters: Mapping[str, Any] = field(default_factory=dict)
    on_behalf_of: str | None = None
    reason_text: str | None = None
    incident_id: str | None = None
    investigation_id: str | None = None
    recovery_id: str | None = None
    conversation_id: str | None = None
    turn_id: str | None = None
    agent_id: str | None = None
    expected_before_digest: str | None = None
    before_image: Mapping[str, Any] | None = None
    expires_at: str | None = None

    def validate(self) -> None:
        checks: list[tuple[str, bool]] = [
            ("kind", self.kind in KINDS),
            ("action_type", _str(self.action_type, _NAME)),
            ("proposal_digest", _str(self.proposal_digest, _HEX64)),
            ("evidence_refs", len(self.evidence_refs) <= 20 and all(_str(r, _REF) for r in self.evidence_refs)),
            ("evidence_set_digest", _str(self.evidence_set_digest, _EVIDENCE_DIGEST)),
            ("report_status", _str(self.report_status, _ID)),
            ("requester_kind", self.requester_kind in REQUESTER_KINDS),
            ("requested_by", _str(self.requested_by, _SUBJECT) and _requester_ok(self.requested_by, self.requester_kind)),
            ("on_behalf_of", self.on_behalf_of is None or (_str(self.on_behalf_of, _SUBJECT) and not has_reserved_prefix(self.on_behalf_of))),
            ("environment_id", _str(self.environment_id, _ID)),
            ("environment_class", self.environment_class in ENVIRONMENT_CLASSES),
            ("target", isinstance(self.target, Mapping)),
            ("scope", isinstance(self.scope, Mapping)),
            ("parameters", isinstance(self.parameters, Mapping)),
            ("risk_class", self.risk_class in RISK_CLASSES),
            ("risk_rule", _str(self.risk_rule, _ID)),
            ("risk_policy_version", _str(self.risk_policy_version, _ID)),
            ("policy_set_version", _str(self.policy_set_version, _POLICY_SET)),
            ("policy_set_digest", _str(self.policy_set_digest, _HEX64)),
            ("idempotency_key", _str(self.idempotency_key, _IDEMPOTENCY)),
            ("expected_before_digest", self.expected_before_digest is None or _str(self.expected_before_digest, _HEX64)),
            ("reason_text", self.reason_text is None or (isinstance(self.reason_text, str) and len(self.reason_text) <= 500)),
        ]
        for name in ("incident_id", "investigation_id", "recovery_id", "conversation_id", "turn_id", "agent_id"):
            value = getattr(self, name)
            checks.append((name, value is None or _str(value, _ID)))
        for name, ok in checks:
            if not ok:
                raise InvalidOperation(name)


def _str(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and bool(pattern.match(value))


def _requester_ok(subject: str, kind: str) -> bool:
    if kind == "agent":
        return normalise_subject(subject).startswith("agent:")
    return not has_reserved_prefix(subject)
