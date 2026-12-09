"""The production write and verification adapters: fail closed until every prerequisite is approved.

Real database writes need ALL of: an approved dedicated writer identity (D11, F1), its exact SQL grants (F2), an approved
non-production write target on ``WRITE_TARGET_ALLOWLIST`` (D12), and the infrastructure approval (F3). Real verification
needs an approved read-only verifier identity (F4). None of these exists, and no real SQL writer is implemented in this
milestone. So:

* ``DisabledWriteAdapter.readiness()`` is never empty: it lists every missing prerequisite plus
  ``real_writer_not_implemented``. The Gateway blocks at stage G7, before any claim, consumption or grant.
  ``apply`` refuses outright if it is ever reached.
* ``UnavailableVerifier`` always reports itself not ready and raises ``VerifierUnavailable``: verification can never pass.
* The read-only ``dq_reader``, the application login ``dataops_app`` and administrator identities can never be the
  writer (ENV-008). Naming one is reported as a forbidden identity, not accepted.

Nothing here reads a password, connects anywhere, or grants anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from app.gateway.execution import ExecutionBudget, ExecutorResult, StatementPlan, WriterUnavailable
from app.gateway.verification import TargetRef, VerificationRequest, VerifierReport, VerifierUnavailable

FORBIDDEN_WRITER_IDENTITIES = frozenset({"dq_reader", "dataops_app", "sa", "administrator", "admin", "dbo", "sysadmin"})


@dataclass(frozen=True)
class RealWritePrerequisites:
    writer_identity: str
    sql_grants_approval: str
    infrastructure_approval: str
    approved_targets: int

    @classmethod
    def from_environ(cls, environ: Mapping[str, str], *, approved_targets: int) -> "RealWritePrerequisites":
        return cls((environ.get("WRITER_IDENTITY") or "").strip(), (environ.get("WRITER_SQL_GRANTS_APPROVAL") or "").strip(),
                   (environ.get("WRITE_INFRASTRUCTURE_APPROVAL") or "").strip(), approved_targets)

    def missing(self) -> tuple[str, ...]:
        out: list[str] = []
        who = self.writer_identity.split("\\")[-1].casefold()
        if not who:
            out.append("writer_identity_not_approved")
        elif who in FORBIDDEN_WRITER_IDENTITIES:
            out.append("writer_identity_forbidden")
        if not self.sql_grants_approval:
            out.append("writer_sql_grants_not_approved")
        if not self.infrastructure_approval:
            out.append("write_infrastructure_not_approved")
        if self.approved_targets <= 0:
            out.append("write_target_not_approved")
        return tuple(out)


class DisabledWriteAdapter:
    identity = "writer-disabled"

    def __init__(self, prerequisites: RealWritePrerequisites) -> None:
        self.prerequisites = prerequisites

    def readiness(self) -> tuple[str, ...]:
        return self.prerequisites.missing() + ("real_writer_not_implemented",)

    def apply(self, grant: Mapping[str, Any], plan: StatementPlan, *, redeem: Callable[[str], bool],
              budget: ExecutionBudget) -> ExecutorResult:
        raise WriterUnavailable("real_writer_not_implemented")  # never redeems: provably no effect


class UnavailableVerifier:
    identity = "verifier-disabled"

    def readiness(self) -> tuple[str, ...]:
        return ("verifier_identity_not_approved", "real_verifier_not_implemented")

    def probe(self, target: TargetRef, key_column: str, keys: tuple[str, ...], permitted: frozenset[str]) -> dict[str, str]:
        raise VerifierUnavailable("verifier_identity_not_approved")

    def check(self, request: VerificationRequest) -> VerifierReport:
        raise VerifierUnavailable("verifier_identity_not_approved")
