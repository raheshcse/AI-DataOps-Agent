"""Production wiring of the Gateway (Phase 7 milestones 7.4 to 7.7). Every choice here fails closed:

* registry: ``EnvironmentRegistry.from_environ`` with ``WRITE_TARGET_ALLOWLIST`` (empty by default, D12)
* policy set: ``PSET-000001`` (code-defined, OD-02)
* writer: ``DisabledWriteAdapter`` (never ready: no approved writer identity, grants, target or infrastructure; F1 to F3)
* verifier: ``UnavailableVerifier`` (never ready: no approved verifier identity, F4)
* grant key: ``EXECUTION_GRANT_KEY`` or a random per-process key; never the approval signing key
* ledger: the existing recorder through ``RecorderLedgerPort``; backend as configured (JSONL; immudb only if
  ``LEDGER_BACKEND=immudb`` was already configured). Nothing here enables immudb.

The test doubles in ``app.gateway.doubles`` are never imported here (a static test enforces it).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from app.gateway.environments import EnvironmentRegistry
from app.gateway.execution import GovernedExecutionRunner, GovernedExecutionService, GrantSigner
from app.gateway.gateway import GovernanceGateway
from app.gateway.ledger_service import LedgerService
from app.gateway.policy_set import PSET_000001
from app.gateway.real import DisabledWriteAdapter, RealWritePrerequisites, UnavailableVerifier
from app.gateway.verification import VerificationService
from app.governance.ledger import GovernanceRecorder, ledger_backend
from app.governance.ledger_port import RecorderLedgerPort
from app.governance.policy import build_policy
from app.governance.workflow import GovernedActionService
from app.operations.catalogue import DATABASE_UPDATE_ACTIONS
from app.persistence.database import OperationsDatabase
from app.persistence.governance_store import GrantStore, LedgerModeStore, OutboxStore
from app.persistence.operations import OperationRecordStore
from app.recovery.approvals import ApprovalService


@dataclass
class GatewayServices:
    gateway: GovernanceGateway
    execution: GovernedExecutionService
    ledger: LedgerService
    registry: EnvironmentRegistry
    writer_readiness: tuple[str, ...]
    verifier_readiness: tuple[str, ...]


def build_production_gateway(*, env: Mapping[str, str], recorder: GovernanceRecorder, approvals: ApprovalService,
                             database: OperationsDatabase, operations: OperationRecordStore) -> GatewayServices:
    registry = EnvironmentRegistry.from_environ(env)
    mode, outbox = LedgerModeStore(database), OutboxStore(database)
    port = RecorderLedgerPort(recorder, backend=ledger_backend(env), degraded_flag=mode.is_degraded)
    ledger = LedgerService(port, outbox, mode, authenticator=approvals.auth)
    runner = GovernedExecutionRunner()
    governed = GovernedActionService(recorder, runner, policy=build_policy(frozenset(DATABASE_UPDATE_ACTIONS)))
    gateway = GovernanceGateway(governed=governed, approvals=approvals, operations=operations, ledger=ledger,
                                registry=registry, policy=PSET_000001)
    writer = DisabledWriteAdapter(RealWritePrerequisites.from_environ(env, approved_targets=len(registry.write_targets)))
    verifier = UnavailableVerifier()
    execution = GovernedExecutionService(
        gateway=gateway, governed=governed, runner=runner, approvals=approvals, operations=operations,
        grants=GrantStore(database), ledger=ledger,
        signer=GrantSigner.from_environ(env, approval_key=env.get("APPROVAL_SIGNING_KEY")),
        writer=writer, verification=VerificationService(verifier, attempts=PSET_000001.limits.verification_attempts))
    return GatewayServices(gateway, execution, ledger, registry, writer.readiness(), verifier.readiness())
