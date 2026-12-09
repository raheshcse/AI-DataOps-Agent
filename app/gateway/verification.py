"""Independent verification (Phase 7 milestone 7.6; Phase 6 document 6 §5 to §8).

Verification is separate from execution:

* The verifier is a different component with a different identity and a read-only interface. It never receives the
  executor's connection or result; it receives the EXPECTED state from the Gateway (the approved plan) and the before-image
  digest of the non-permitted columns it took itself before the write.
* What it checks, for every key: the key exists exactly once, every permitted field holds the approved new value, and the
  digest of every other column is unchanged. It cannot show that no row outside the key set changed; that is guarded by the
  statement predicate and the row-count check, and is stated, not claimed (PC-12).
* Its answer is ``passed``, ``failed`` or ``inconclusive``. If it cannot run, the answer is ``unavailable``: never a pass.
  Verification is read-only, so it is retried a bounded number of times (policy limit, default 3). Execution never is.
* An executor's own success claim is never verification. ``committed`` from the writer without ``passed`` from the
  verifier can never become ``SUCCEEDED`` (SC-1 to SC-8), and a verifier with the writer's identity is not independent
  (SC-5).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from vsl_core.exceptions import AutomationDeniedException

PASSED, FAILED, INCONCLUSIVE, UNAVAILABLE = "passed", "failed", "inconclusive", "unavailable"


@dataclass(frozen=True)
class TargetRef:
    environment_id: str
    database: str
    schema: str
    table: str


@dataclass(frozen=True)
class VerificationRequest:
    operation_id: str
    target: TargetRef
    key_column: str
    keys: tuple[str, ...]
    expected_after: Mapping[str, Any]                 # field -> approved new value
    expected_before: Mapping[str, Mapping[str, Any]]  # key -> field -> value before (from the approved plan)
    other_digest_before: Mapping[str, str]            # key -> digest of non-permitted columns, taken by the verifier itself


@dataclass(frozen=True)
class VerifierReport:
    status: str                       # passed | failed | inconclusive
    findings: tuple[str, ...]
    after_image_digest: str
    rows_checked: int
    identity: str
    effect: str                       # applied | absent | partial | other
    checked_at: str = ""


class VerifierUnavailable(Exception):
    """The verifier could not run (identity, connection, timeout). ``code`` is safe to show. Never a pass."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Verifier(Protocol):
    identity: str

    def readiness(self) -> tuple[str, ...]: ...

    def probe(self, target: TargetRef, key_column: str, keys: tuple[str, ...],
              permitted: frozenset[str]) -> dict[str, str]: ...

    def check(self, request: VerificationRequest) -> VerifierReport: ...


@dataclass(frozen=True)
class VerificationOutcome:
    status: str                       # passed | failed | inconclusive | unavailable
    report: VerifierReport | None
    attempts: int
    reason: str
    independent: bool = True
    findings: tuple[str, ...] = field(default_factory=tuple)


def row_digest(values: Mapping[str, Any]) -> str:
    text = json.dumps(dict(values), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(b"vsl.row.v1\n" + text.encode("utf-8")).hexdigest()


class VerificationService:
    def __init__(self, verifier: Verifier, *, attempts: int = 3) -> None:
        if attempts < 1:
            raise ValueError("at least one verification attempt is required")
        self.verifier, self.attempts = verifier, attempts

    def verify(self, request: VerificationRequest, *, executor_identity: str) -> VerificationOutcome:
        if not executor_identity or self.verifier.identity == executor_identity:
            return VerificationOutcome(INCONCLUSIVE, None, 0, "verifier_not_independent", independent=False)
        last = "verifier_unavailable"
        for attempt in range(1, self.attempts + 1):
            try:
                report = self.verifier.check(request)
            except AutomationDeniedException:
                raise
            except VerifierUnavailable as exc:
                last = exc.code
                continue
            except Exception as exc:  # noqa: BLE001 - a verifier fault is "unavailable", never a pass
                last = "verifier_error:" + type(exc).__name__
                continue
            if report.identity != self.verifier.identity or report.identity == executor_identity:
                return VerificationOutcome(INCONCLUSIVE, report, attempt, "verifier_identity_mismatch", independent=False)
            if report.status not in (PASSED, FAILED, INCONCLUSIVE):
                return VerificationOutcome(INCONCLUSIVE, report, attempt, "unknown_verifier_status")
            return VerificationOutcome(report.status, report, attempt, report.status, findings=report.findings)
        return VerificationOutcome(UNAVAILABLE, None, self.attempts, last)


def settle(executor_status: str, verification: VerificationOutcome | None) -> tuple[str, str | None, str]:
    """(state, uncertain_kind, reason) for an executor result and a verification outcome (Phase 6 document 6 §7)."""
    if executor_status == "rolled_back":
        return "FAILED", None, "rolled_back"
    if executor_status != "committed":
        return "UNCERTAIN", "interrupted", "executor_result_unknown"
    if verification is None:
        return "UNCERTAIN", "verification_unavailable", "verification_not_run"
    if verification.status == PASSED and verification.independent:
        return "SUCCEEDED", None, "verified"
    if verification.status == FAILED:
        effect = verification.report.effect if verification.report else "other"
        return "UNCERTAIN", "verification_mismatch", ("effect_absent_after_commit" if effect == "absent"
                                                      else "verification_mismatch")
    return "UNCERTAIN", "verification_unavailable", verification.reason if verification.reason else "verification_unavailable"
