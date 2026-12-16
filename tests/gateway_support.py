"""Test support for Phase 7 milestones 7.4 to 7.7: a complete Gateway stack over temporary files.

Everything external is a TEST DOUBLE: the write target is ``SimulatedTargetDatabase`` (in memory), the writer is
``SimulatedWriteAdapter`` and the verifier is ``SimulatedReadOnlyVerifier`` (both from ``app.gateway.doubles``). No SQL
Server, no real write identity, no real verifier identity and no immudb are used. The registry here has ONE approved
simulated target; the production registry (``EnvironmentRegistry.from_environ``) has none (D12).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.agent.models import EvidenceItem, InvestigationReport, RootCause
from app.gateway.contracts import ProposedAction
from app.gateway.doubles import SimulatedReadOnlyVerifier, SimulatedTargetDatabase, SimulatedWriteAdapter
from app.gateway.execution import GovernedExecutionRunner, GovernedExecutionService, GrantSigner
from app.gateway.verification import TargetRef, VerificationService
from app.gateway.environments import BUILTIN_ENVIRONMENTS, Environment, EnvironmentRegistry, WriteTarget
from app.gateway.gateway import GovernanceGateway, Requester
from app.gateway.ledger_service import LedgerService
from app.gateway.policy_set import PSET_000001, PolicySet
from app.governance.ledger_port import RecorderLedgerPort
from app.governance.policy import build_policy
from app.governance.workflow import GovernedActionService
from app.operations.catalogue import DATABASE_UPDATE_ACTIONS
from app.persistence.database import OperationsDatabase
from app.persistence.governance_store import GrantStore, LedgerModeStore, OutboxStore
from app.persistence.operations import OperationRecordStore
from tests.recovery_support import TOKENS, Clock, make_env

ENV_ID, DB, SCHEMA, TABLE, KEY = "sim-nonprod", "dataops_gateway_test", "dbo", "customers", "customer_id"
FIELDS = frozenset({"status", "tier"})
SEED_ROWS = {
    "1": {"customer_id": 1, "status": "on_hold", "tier": "silver", "email_hash": "h1", "region": "nz"},
    "2": {"customer_id": 2, "status": "on_hold", "tier": "gold", "email_hash": "h2", "region": "au"},
    "3": {"customer_id": 3, "status": "active", "tier": "bronze", "email_hash": "h3", "region": "nz"},
}
for i in range(4, 41):
    SEED_ROWS[str(i)] = {"customer_id": i, "status": "on_hold", "tier": "bronze", "email_hash": f"h{i}", "region": "nz"}


def gateway_registry() -> EnvironmentRegistry:
    envs = dict(BUILTIN_ENVIRONMENTS)
    envs[ENV_ID] = Environment(ENV_ID, "non_production", "sim", "TEST DOUBLE: simulated non-production target")
    envs["prod-main"] = Environment("prod-main", "production", "prod", "production (never writable)")
    return EnvironmentRegistry(envs, (WriteTarget(ENV_ID, DB, SCHEMA, TABLE, KEY, FIELDS),))


def params(keys=(1,), new=None, before=None, **over) -> dict[str, Any]:
    new = {"status": "active"} if new is None else new
    if before is None:
        before = {str(k): {f: SEED_ROWS[str(k)][f] for f in new} for k in keys}
    p = {"environment_id": ENV_ID, "database": DB, "db_schema": SCHEMA, "table": TABLE, "key_column": KEY,
         "key_values": list(keys), "new_values": dict(new), "expected_before": before}
    p.update(over)
    return p


def report(clock: Clock, *, status: str = "issue_identified", investigation: str = "INV-GW-1",
           evidence_status: str = "issue_detected", collected_at: str | None = None) -> InvestigationReport:
    when = collected_at if collected_at is not None else clock.now.isoformat()
    ev = [EvidenceItem(evidence_id=e, call_id="c1", tool="check_data_freshness", status=evidence_status, severity="high",
                       summary="s", collected_at=when) for e in ("E1", "E2")]
    return InvestigationReport(
        investigation_id=investigation, incident="customers stuck on hold", status=status, mode="offline", model="m",
        generated_at=when, summary="s", observed_findings=[], hypotheses=[],
        likely_root_cause=RootCause(status="supported", statement="rows stuck", evidence_ids=["E1"], explanation="e"),
        confidence="medium", confidence_explanation="c", recommended_next_steps=[], tools_executed=[], evidence=ev,
        limitations=[], rounds_used=1, tool_calls_used=1, stop_reason="done")


def proposal(p: dict[str, Any] | None = None, **over) -> ProposedAction:
    body = {"action_type": "apply_database_update", "parameters": p if p is not None else params(),
            "incident_id": "INC-GW-1", "investigation_id": "INV-GW-1", "evidence_refs": ["E1"], "reason": "unblock customers"}
    body.update(over)
    return ProposedAction(**body)


@dataclass
class GatewayEnv:
    base: Any                      # tests.recovery_support.Env (recorder, approvals, clock, ...)
    database: OperationsDatabase
    operations: OperationRecordStore
    outbox: OutboxStore
    mode: LedgerModeStore
    grants: GrantStore
    port: RecorderLedgerPort
    ledger: LedgerService
    governed: GovernedActionService
    gateway: GovernanceGateway
    policy: PolicySet
    execution: Any = None
    target: Any = None
    writer: Any = None
    verifier: Any = None

    @property
    def clock(self) -> Clock:
        return self.base.clock

    def propose(self, p: dict[str, Any] | None = None, *, who: str = "agent:dataops", on_behalf_of: str | None = "ops.user",
                rep: InvestigationReport | None = None, **over):
        return asyncio.run(self.gateway.propose(proposal(p, **over), report=rep or report(self.clock),
                                                requester=Requester.from_subject(who, on_behalf_of)))

    def approve(self, request_id: str, who: str = "admin"):
        return self.base.approvals.approve(request_id, TOKENS[who], "checked")

    def op(self, operation_id: str) -> dict[str, Any]:
        record = self.operations.get(operation_id)
        assert record is not None
        return record

    def events(self) -> list[str]:
        """The ledger's governance event codes, in chain order."""
        return [(e.payload or {}).get("event") for e in self.base.recorder._entries() if (e.payload or {}).get("event")]

    def run(self, operation_id: str, who: str = "ops.user"):
        return asyncio.run(self.execution.run(operation_id, triggered_by=who))

    def approved_operation(self, p: dict[str, Any] | None = None, **kw):
        decision = self.propose(p, **kw)
        assert decision.outcome == "REQUIRE_APPROVAL", decision
        self.approve(decision.approval_request_id)
        assert self.op(decision.operation_id)["state"] == "PENDING_APPROVAL"
        self.promote(decision.operation_id)
        return decision

    def promote(self, operation_id: str) -> dict[str, Any]:
        """PENDING_APPROVAL -> APPROVED once the approval store says approved (what the 7.2 decision route and the 7.3
        reconciler do). Tests drive the approval service directly, so they promote explicitly."""
        op = self.op(operation_id)
        return self.operations.transition(operation_id, to_state="APPROVED", reason="approval_granted", actor="test",
                                          expected_state="PENDING_APPROVAL", expected_version=op["version"])


def make_gateway_env(tmp_path: Path, *, registry: EnvironmentRegistry | None = None, policy: PolicySet = PSET_000001,
                     name: str = "g", writer_mode: str = "normal", verifier_mode: str = "normal",
                     writer_identity: str = "svc-dataops-writer-sim", verifier_identity: str = "svc-dataops-verifier-sim",
                     writer: Any = None, verifier: Any = None, delay_seconds: float = 0.0, signer: Any = None) -> GatewayEnv:
    base = make_env(tmp_path, name=name)
    database = OperationsDatabase(tmp_path / f"{name}-operations.sqlite3")
    database.migrate()
    operations = OperationRecordStore(database, clock=lambda: base.clock.now)
    outbox, mode = OutboxStore(database, clock=lambda: base.clock.now), LedgerModeStore(database, clock=lambda: base.clock.now)
    grants = GrantStore(database, clock=lambda: base.clock.now)
    port = RecorderLedgerPort(base.recorder, degraded_flag=mode.is_degraded)
    ledger = LedgerService(port, outbox, mode, authenticator=base.approvals.auth)
    runner = GovernedExecutionRunner()
    governed = GovernedActionService(base.recorder, runner, policy=build_policy(frozenset(DATABASE_UPDATE_ACTIONS)))
    gateway = GovernanceGateway(governed=governed, approvals=base.approvals, operations=operations, ledger=ledger,
                                registry=registry or gateway_registry(), policy=policy)
    target = SimulatedTargetDatabase(TargetRef(ENV_ID, DB, SCHEMA, TABLE), KEY, SEED_ROWS)
    signer = signer or GrantSigner(b"test-grant-key-" + b"g" * 32)
    writer = writer or SimulatedWriteAdapter(target, signer, identity=writer_identity, mode=writer_mode,
                                             delay_seconds=delay_seconds)
    verifier = verifier or SimulatedReadOnlyVerifier(target, identity=verifier_identity, mode=verifier_mode)
    execution = GovernedExecutionService(
        gateway=gateway, governed=governed, runner=runner, approvals=base.approvals, operations=operations, grants=grants,
        ledger=ledger, signer=signer, writer=writer,
        verification=VerificationService(verifier, attempts=policy.limits.verification_attempts))
    return GatewayEnv(base, database, operations, outbox, mode, grants, port, ledger, governed, gateway, policy,
                      execution, target, writer, verifier)


class FailOnEvent:
    """Wraps the ledger store: appending an entry whose payload ``event`` is in ``events`` (or whose outcome is in
    ``outcomes``) fails like a full disk. Everything else, and every read, works. ``heal()`` stops the failures."""

    def __init__(self, inner, *, events=(), outcomes=(), times: int | None = None):
        self.inner, self.events, self.outcomes, self.times = inner, set(events), set(outcomes), times

    def append(self, entry):
        payload = entry.payload or {}
        if (payload.get("event") in self.events or payload.get("outcome") in self.outcomes) and self.times != 0:
            if self.times is not None:
                self.times -= 1
            raise OSError("disk full")
        return self.inner.append(entry)

    def heal(self):
        self.events, self.outcomes = set(), set()

    def __getattr__(self, name):
        return getattr(self.inner, name)


def fail_ledger_on(env: GatewayEnv, **kw) -> FailOnEvent:
    ledger = env.base.recorder.ledger
    wrapper = FailOnEvent(ledger.store, **kw)
    ledger.store = wrapper
    return wrapper


def attach_gateway(services, ops_path: Path, *, registry: EnvironmentRegistry | None = None,
                   policy: PolicySet = PSET_000001, writer_mode: str = "normal", verifier_mode: str = "normal",
                   real_adapters: bool = False):
    """Wire a complete milestone 7.4-7.7 stack onto an existing ``Services`` (the API test harness), with TEST DOUBLES
    behind the write and verify interfaces. Returns ``(GatewayServices, SimulatedTargetDatabase)``.

    Used by the governed-lifecycle tests and by the Phase 7.8 interface tests, so both drive the same real backend.
    ``real_adapters=True`` wires the production fail-closed adapters instead, which is how a deployment actually runs
    today: the writer and the verifier report themselves as not ready and nothing can execute.
    """
    from app.gateway.wiring import GatewayServices
    from app.persistence.idempotency import IdempotencyStore

    clock = services.approvals.clock
    database = OperationsDatabase(ops_path)
    database.migrate()
    if services.operations is None:
        services.operations = OperationRecordStore(database, clock=clock)
    if services.idempotency is None:
        services.idempotency = IdempotencyStore(database, clock=clock)
    mode, outbox = LedgerModeStore(database, clock=clock), OutboxStore(database, clock=clock)
    ledger = LedgerService(RecorderLedgerPort(services.recorder, degraded_flag=mode.is_degraded), outbox, mode,
                           authenticator=services.approvals.auth)
    runner = GovernedExecutionRunner()
    governed = GovernedActionService(services.recorder, runner, policy=build_policy(frozenset(DATABASE_UPDATE_ACTIONS)))
    gateway = GovernanceGateway(governed=governed, approvals=services.approvals, operations=services.operations,
                                ledger=ledger, registry=registry or gateway_registry(), policy=policy)
    target = SimulatedTargetDatabase(TargetRef(ENV_ID, DB, SCHEMA, TABLE), KEY, SEED_ROWS)
    signer = GrantSigner(b"harness-grant-key-" + b"h" * 32)
    if real_adapters:
        from app.gateway.real import DisabledWriteAdapter, RealWritePrerequisites, UnavailableVerifier

        writer = DisabledWriteAdapter(RealWritePrerequisites.from_environ({}, approved_targets=0))
        verifier = UnavailableVerifier()
    else:
        writer = SimulatedWriteAdapter(target, signer, mode=writer_mode)
        verifier = SimulatedReadOnlyVerifier(target, mode=verifier_mode)
    execution = GovernedExecutionService(
        gateway=gateway, governed=governed, runner=runner, approvals=services.approvals, operations=services.operations,
        grants=GrantStore(database, clock=clock), ledger=ledger, signer=signer, writer=writer,
        verification=VerificationService(verifier, attempts=policy.limits.verification_attempts))
    services.gateway = GatewayServices(gateway, execution, ledger, gateway.registry, tuple(writer.readiness()),
                                       tuple(verifier.readiness()))
    return services.gateway, target
