"""Production wiring of the Gateway (Phase 7 milestones 7.4 to 7.7). Every choice here fails closed:

* registry: ``EnvironmentRegistry.from_environ`` with ``WRITE_TARGET_ALLOWLIST`` (empty by default, D12)
* policy set: ``PSET-000001`` (code-defined, OD-02)
* writer: ``DisabledWriteAdapter`` (never ready: no approved writer identity, grants, target or infrastructure; F1 to F3), unless
  ``GATEWAY_SQL_SERVER`` names a local SQL Server, in which case the restricted ``SqlServerWriteAdapter`` is wired. It still
  reports itself NOT ready (so nothing is spent and nothing is written) until the writer identity, grants approval,
  infrastructure approval, an approved target and ``WRITER_ACTIVATION_APPROVAL`` are all configured by the owner
* verifier: ``UnavailableVerifier`` (never ready: no approved verifier identity, F4), unless ``GATEWAY_SQL_SERVER`` is set, in which
  case a ``SubprocessVerifier`` is wired that runs the read-only ``SqlServerVerifier`` in a separate process under its own
  identity (``GATEWAY_VERIFIER_COMMAND``, ``VERIFIER_IDENTITY``, ``VERIFIER_IDENTITY_APPROVAL``); not ready until all are present
* grant key: ``EXECUTION_GRANT_KEY`` or a random per-process key; never the approval signing key
* ledger: the existing recorder through ``RecorderLedgerPort``; backend as configured (JSONL; immudb only if
  ``LEDGER_BACKEND=immudb`` was already configured). Nothing here enables immudb.

The test doubles in ``app.gateway.doubles`` are never imported here (a static test enforces it).
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any, Mapping

from app.gateway.environments import EnvironmentRegistry
from app.gateway.execution import GovernedExecutionRunner, GovernedExecutionService, build_signer
from app.gateway.gateway import GovernanceGateway
from app.gateway.ledger_service import LedgerService
from app.gateway.policy_set import PSET_000001
from app.gateway.execution import WriterUnavailable
from app.gateway.real import DisabledWriteAdapter, RealWritePrerequisites, UnavailableVerifier
from app.writer.executor_client import ExecutorProcessAdapter
from app.writer.sqlserver import ACTIVATION_ENV, SqlServerSettings, SubprocessVerifier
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


def _json_command(raw: str | None) -> list[str]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError:
        return []
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


def _adapters(env: Mapping[str, str], registry: EnvironmentRegistry, signer: Any) -> tuple[Any, Any]:
    prerequisites = RealWritePrerequisites.from_environ(env, approved_targets=len(registry.write_targets))
    settings = SqlServerSettings.from_environ(env)
    if settings is None:  # nothing configured: the fail-closed placeholders (the production default)
        return DisabledWriteAdapter(prerequisites), UnavailableVerifier()
    # The worker never writes to SQL Server itself: the only real writer is the separate executor process, which holds the
    # grant PUBLIC key only. Without an Ed25519 signer or an executor command the adapter reports itself not ready.
    public = getattr(signer, "public_key", None)
    executor = _json_command(env.get("GATEWAY_WRITER_EXECUTOR_COMMAND"))
    writer = ExecutorProcessAdapter(command=executor, prerequisites=prerequisites, targets=registry.write_targets, child_env=env,
                                    activation=env.get(ACTIVATION_ENV, ""),
                                    public_key=base64.b64encode(public).decode("ascii") if public else "")
    command = _json_command(env.get("GATEWAY_VERIFIER_COMMAND"))
    verifier = SubprocessVerifier(command, identity=env.get("VERIFIER_IDENTITY", ""), writer_identity=prerequisites.writer_identity,
                                  approval=env.get("VERIFIER_IDENTITY_APPROVAL", ""), targets=registry.write_targets)
    return writer, verifier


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
    signer = build_signer(env, approval_key=env.get("APPROVAL_SIGNING_KEY"))
    writer, verifier = _adapters(env, registry, signer)
    execution = GovernedExecutionService(
        gateway=gateway, governed=governed, runner=runner, approvals=approvals, operations=operations,
        grants=GrantStore(database), ledger=ledger,
        signer=signer, writer=writer, verification=VerificationService(verifier, attempts=PSET_000001.limits.verification_attempts))
    return GatewayServices(gateway, execution, ledger, registry, writer.readiness(), verifier.readiness())
