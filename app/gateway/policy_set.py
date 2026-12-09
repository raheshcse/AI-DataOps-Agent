"""Policy set ``PSET-000001``: the code-defined, versioned policy of the Governance Gateway (owner decisions OD-02, OD-03).

Two layers (D25). The mandatory invariants are the compiled VSL gates (suspension, action allow-list, the evidence and
approval PreNode) plus the Gateway's fixed rules below; nothing in this module can relax them. The configurable layer is
this policy set: limits and which classes need approval. Its digest covers every value, so an approval bound to one set
cannot be used under another (INV-010, PADM-007).

Decision rules (deterministic; deny overrides; every failing condition is reported, not only the first):

| Condition | Outcome | Reason |
|---|---|---|
| ledger degraded or unhealthy | BLOCK | ``ledger_degraded`` (FAIL-003: no new authorisations) |
| automation suspended (open TerminalState) | BLOCK | ``automation_suspended`` |
| action not on the compiled allow-list | BLOCK | ``action_not_allowlisted`` |
| class CRITICAL or UNKNOWN | BLOCK | ``risk_critical`` / ``risk_unknown`` (no approval request can be created) |
| target not ``non_production_approved``, or a field/key outside the allow-list entry | BLOCK | the registry's reasons |
| any PreNode precondition other than the missing approval fails | BLOCK | the precondition names (evidence, report status) |
| class in ``autonomous_classes`` and nothing else fails | ALLOW_AUTONOMOUS | never in PSET-000001 (the set is empty, D15) |
| otherwise (MODERATE, HIGH, or LOW without autonomy) | REQUIRE_APPROVAL | ``human_approval_required`` |

An error anywhere in evaluation is never an approval: the Gateway turns it into BLOCK (``governance_error``).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import timedelta

from app.gateway.risk import CRITICAL, HIGH, LOW, MODERATE, RISK_POLICY_VERSION, UNKNOWN
from app.governance.policy import EVIDENCE_POLICY_VERSION

ALLOW_AUTONOMOUS, REQUIRE_APPROVAL, BLOCK = "ALLOW_AUTONOMOUS", "REQUIRE_APPROVAL", "BLOCK"
OUTCOMES = (ALLOW_AUTONOMOUS, REQUIRE_APPROVAL, BLOCK)


@dataclass(frozen=True)
class Limits:
    """D21 (approved): MODERATE 1-5 keys, hard cap 25, 30 s execution budget, 5 s lock timeout. Plus OD-03 defaults."""
    moderate_max_keys: int = 5
    hard_cap_keys: int = 25
    execution_budget_seconds: int = 30
    lock_timeout_seconds: int = 5
    grant_ttl_seconds: int = 60              # Phase 6 document 5 §7 default (OD6-09)
    approval_ttl_minutes: int = 60           # within the approval service's 24 h maximum
    verification_attempts: int = 3           # verification is read-only and may be retried; execution never is


@dataclass(frozen=True)
class PolicySet:
    version: str = "PSET-000001"
    limits: Limits = field(default_factory=Limits)
    risk_policy_version: str = RISK_POLICY_VERSION
    evidence_policy_version: str = EVIDENCE_POLICY_VERSION
    approval_required_classes: frozenset[str] = frozenset({LOW, MODERATE, HIGH})
    autonomous_classes: frozenset[str] = frozenset()        # LOW automatic authorisation is OFF (D15)
    blocked_classes: frozenset[str] = frozenset({CRITICAL, UNKNOWN})
    executable_environment_class: str = "non_production_approved"

    def canonical(self) -> str:
        body = asdict(self)
        for key in ("approval_required_classes", "autonomous_classes", "blocked_classes"):
            body[key] = sorted(body[key])
        return json.dumps(body, sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(b"vsl.policy_set\n" + self.canonical().encode("utf-8")).hexdigest()

    @property
    def active(self) -> tuple[str, str]:
        return self.version, self.digest

    @property
    def approval_ttl(self) -> timedelta:
        return timedelta(minutes=self.limits.approval_ttl_minutes)

    def decide(self, *, risk_class: str, environment_class: str, target_reasons: tuple[str, ...], suspended: bool,
               allowlisted: bool, failed_preconditions: tuple[str, ...], ledger_healthy: bool) -> "PolicyOutcome":
        reasons: list[str] = []
        if not ledger_healthy:
            reasons.append("ledger_degraded")
        if suspended:
            reasons.append("automation_suspended")
        if not allowlisted and not suspended:
            reasons.append("action_not_allowlisted")
        if risk_class in self.blocked_classes or risk_class not in (LOW, MODERATE, HIGH, CRITICAL, UNKNOWN):
            reasons.append("risk_critical" if risk_class == CRITICAL else "risk_unknown")
        if environment_class != self.executable_environment_class:
            reasons.append("environment_not_approved")
        reasons.extend(r for r in target_reasons if r not in reasons)
        reasons.extend(p for p in failed_preconditions if p != "approval_missing_or_mismatched")
        if reasons:
            return PolicyOutcome(BLOCK, tuple(dict.fromkeys(reasons)), self.version)
        if risk_class in self.autonomous_classes:
            return PolicyOutcome(ALLOW_AUTONOMOUS, ("autonomous_rule",), self.version)
        if risk_class in self.approval_required_classes:
            return PolicyOutcome(REQUIRE_APPROVAL, ("human_approval_required",), self.version)
        return PolicyOutcome(BLOCK, ("no_rule_matched",), self.version)  # default deny


@dataclass(frozen=True)
class PolicyOutcome:
    outcome: str
    reasons: tuple[str, ...]
    policy_set_version: str


PSET_000001 = PolicySet()
