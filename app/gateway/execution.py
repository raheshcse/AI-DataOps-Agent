"""Governed execution (Phase 7 milestone 7.5; Phase 6 document 5 §6 to §10, document 6, document 7 §4).

``GovernedExecutionService.run(operation_id)`` is the only way an approved database update can take effect:

    G6  the approval is checked (seal, digest v2, separation of duties, approver still permitted, not expired)
    G7  everything is re-validated at the time of use: ledger healthy, policy set unchanged, risk class unchanged, target
        still approved, writer and verifier ready. Any failure: BLOCKED, nothing spent
    VSL the request passes through the SAME compiled gates as every protected action (``GovernedActionService.govern``):
        suspension, allow-list, and the PreNode with the evidence policy and the approval. Only the gated node can reach
        ``GovernedExecutionRunner.execute``; there is no other route to the write adapter
    G8  claim (one open claim per idempotency key)          G9  commit the execution intent and read it back (CP-3),
        THEN consume the approval atomically (consume_v2 with the operation rebuilt from current server state), THEN
        issue a sealed single-use grant bound to the plan digest
    G10 the adapter redeems the grant and applies the plan within the D21 budget; its typed result is recorded
    G11 the independent verifier checks the result            G12 final state, evidence committed before SUCCEEDED

Execution is never retried (INV-016). Anything that might have had an effect and cannot be proven is UNCERTAIN, never
SUCCEEDED and never silently FAILED. Real writes are impossible while the writer prerequisites are missing: the production
adapter (``app.gateway.real.DisabledWriteAdapter``) always reports itself not ready, so G7 blocks before anything is spent.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Protocol

from vsl_core.exceptions import AutomationDeniedException

from app.gateway.gateway import GovernanceGateway, build_binding, canonical
from app.gateway.ledger_service import LedgerService, LedgerUnavailable, outbox_event
from app.gateway.verification import (PASSED, TargetRef, VerificationOutcome, VerificationRequest, VerificationService,
                                      VerifierUnavailable, settle)
from app.governance.actions import UnauthorisedExecution
from app.governance.ledger import GovernanceLedgerError
from app.governance.ledger_port import LedgerEvent
from app.governance.policy import ApprovalContext, GateInput
from app.governance.workflow import GovernedActionService
from app.operations.catalogue import APPLY_DATABASE_UPDATE, KIND, key_text, validate_database_update
from app.operations.states import APPROVED, BLOCKED, EXECUTING, EXPIRED, FAILED, SUCCEEDED, UNCERTAIN, VERIFYING
from app.persistence.database import StoreError
from app.persistence.governance_store import GrantStore
from app.persistence.operations import OperationNotFound, OperationRecordStore, StaleOperation, TargetBusy
from app.recovery.actions import ActionRejected
from app.recovery.approval_integrity import has_reserved_prefix
from app.recovery.approvals import CONSUMED, ApprovalDenied, ApprovalService
from app.recovery.auth import is_permitted
from app.recovery.risk_policy import POLICY_PRINCIPAL_PREFIX

log = logging.getLogger("app.gateway.execution")
ACTOR = "gateway"
GRANT_DOMAIN = b"vsl.execution.grant.v1\n"
PLAN_DOMAIN = b"vsl.statement.plan.v1\n"
TEMPLATE_ID = "update_keyed_rows_with_expected_before_v1"
GRANT_FIELDS = ("grant_id", "operation_id", "approval_request_id", "claim_ref", "binding_digest", "plan_digest", "nonce",
                "key_id", "issued_at", "expires_at")


class GatewayConfigError(Exception):
    pass


def _ts(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ============================================================================================ grant
class GrantSigner:
    """HMAC over every grant field with the GRANT key: a different key from the approval signing key (F6-05). Held by the
    Gateway and the write adapter only. With no configured key, a random per-process key is used: grants live 60 seconds
    and are redeemed by the in-process adapter, so they never need to survive a restart."""

    def __init__(self, key: bytes) -> None:
        if not isinstance(key, bytes) or len(key) < 32:
            raise GatewayConfigError("the execution grant key must be at least 32 bytes")
        self._key = key
        self.key_id = "g-" + hashlib.sha256(b"vsl.grant.kid\n" + key).hexdigest()[:16]

    @classmethod
    def from_environ(cls, environ: Mapping[str, str], *, approval_key: str | bytes | None) -> "GrantSigner":
        configured = (environ.get("EXECUTION_GRANT_KEY") or "").encode("utf-8")
        key = configured if configured else secrets.token_bytes(32)
        approval = approval_key.encode("utf-8") if isinstance(approval_key, str) else approval_key
        if approval and hmac.compare_digest(key, approval):
            raise GatewayConfigError("EXECUTION_GRANT_KEY must differ from the approval signing key")
        return cls(key)

    def seal(self, fields: Mapping[str, Any]) -> str:
        body = {name: fields[name] for name in GRANT_FIELDS}
        return hmac.new(self._key, GRANT_DOMAIN + canonical(body).encode("utf-8"), hashlib.sha256).hexdigest()

    def verify(self, grant: Mapping[str, Any]) -> bool:
        try:
            expected = self.seal(grant)
        except KeyError:
            return False
        return grant.get("key_id") == self.key_id and hmac.compare_digest(expected, str(grant.get("seal", "")))


def _grant_message(fields: Mapping[str, Any]) -> bytes:
    body = {name: fields[name] for name in GRANT_FIELDS}
    return GRANT_DOMAIN + canonical(body).encode("utf-8")


def _public_key_id(raw: bytes) -> str:
    return "ed-" + hashlib.sha256(b"vsl.grant.ed25519.kid\n" + raw).hexdigest()[:16]


class Ed25519GrantSigner:
    """Asymmetric grant signing. The Gateway worker holds the PRIVATE key and signs; the writer executor holds only the PUBLIC
    key (:class:`GrantVerifier`) and can verify a grant but never mint one. Same ``seal``/``verify``/``key_id`` surface as
    :class:`GrantSigner`, so the Gateway is unchanged."""

    def __init__(self, seed: bytes) -> None:
        if not isinstance(seed, bytes) or len(seed) != 32:
            raise GatewayConfigError("the Ed25519 grant signing seed must be exactly 32 bytes")
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self._private = Ed25519PrivateKey.from_private_bytes(seed)
        self.public_key = self._private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.key_id = _public_key_id(self.public_key)

    @classmethod
    def generate(cls) -> "Ed25519GrantSigner":
        return cls(secrets.token_bytes(32))

    def seal(self, fields: Mapping[str, Any]) -> str:
        return base64.urlsafe_b64encode(self._private.sign(_grant_message(fields))).decode("ascii")

    def verify(self, grant: Mapping[str, Any]) -> bool:
        return GrantVerifier(self.public_key).verify(grant)

    def __repr__(self) -> str:        # never shows key material
        return f"Ed25519GrantSigner(key_id={self.key_id})"


class GrantVerifier:
    """Verification only: constructed from a PUBLIC key. It has no ``seal``, so a process that holds only this cannot mint grants."""

    def __init__(self, public_key: bytes) -> None:
        if not isinstance(public_key, bytes) or len(public_key) != 32:
            raise GatewayConfigError("the Ed25519 grant public key must be exactly 32 bytes")
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        self._public = Ed25519PublicKey.from_public_bytes(public_key)
        self.key_id = _public_key_id(public_key)

    def verify(self, grant: Mapping[str, Any]) -> bool:
        from cryptography.exceptions import InvalidSignature

        try:
            message = _grant_message(grant)
            signature = base64.urlsafe_b64decode(str(grant.get("seal", "")).encode("ascii"))
        except (KeyError, ValueError):
            return False
        if grant.get("key_id") != self.key_id:
            return False
        try:
            self._public.verify(signature, message)
        except InvalidSignature:
            return False
        return True


def build_signer(environ: Mapping[str, str], *, approval_key: str | bytes | None):
    """The Ed25519 signer when ``EXECUTION_GRANT_SIGNING_KEY_FILE`` names a file holding the base64 32-byte seed, otherwise the
    legacy HMAC signer (used by in-process test doubles only; a real database writer needs the Ed25519 arrangement)."""
    path = (environ.get("EXECUTION_GRANT_SIGNING_KEY_FILE") or "").strip()
    if not path:
        return GrantSigner.from_environ(environ, approval_key=approval_key)
    try:
        with open(path, "rb") as handle:
            seed = base64.b64decode(handle.read().strip(), validate=True)
    except (OSError, ValueError) as exc:
        raise GatewayConfigError("the grant signing key file could not be read") from exc
    return Ed25519GrantSigner(seed)


@dataclass(frozen=True)
class StatementPlan:
    """What the writer is allowed to do, built by the Gateway from the validated operation. The writer fills a fixed
    template from it; it never receives SQL text (INV-006)."""
    template_id: str
    environment_id: str
    database: str
    schema: str
    table: str
    key_column: str
    key_values: tuple[str, ...]
    new_values: Mapping[str, Any]
    expected_before: Mapping[str, Mapping[str, Any]]

    @classmethod
    def from_parameters(cls, p: Mapping[str, Any]) -> "StatementPlan":
        return cls(TEMPLATE_ID, p["environment_id"], p["database"], p["db_schema"], p["table"], p["key_column"],
                   tuple(key_text(k) for k in p["key_values"]), dict(p["new_values"]),
                   {k: dict(v) for k, v in p["expected_before"].items()})

    @property
    def target(self) -> TargetRef:
        return TargetRef(self.environment_id, self.database, self.schema, self.table)

    @property
    def digest(self) -> str:
        body = asdict(self)
        body["key_values"] = list(self.key_values)
        return hashlib.sha256(PLAN_DOMAIN + canonical(body).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ExecutionBudget:
    total_seconds: float
    lock_timeout_seconds: float
    # Late-commit fencing: set by the Gateway the moment it gives up waiting. A real writer must check it immediately before
    # COMMIT and roll back instead. It cannot recall a COMMIT already sent, which is why that case is UNCERTAIN, not FAILED.
    cancel: threading.Event = field(default_factory=threading.Event, compare=False, repr=False)


@dataclass(frozen=True)
class ExecutorResult:
    status: str                    # committed | rolled_back | unknown
    rows_affected: int
    reason: str                    # closed code
    identity: str
    started_at: str = ""
    finished_at: str = ""

    def as_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


class GrantRejected(Exception):
    """The adapter refused the grant BEFORE redeeming it (seal, plan digest, target identity, expiry). Nothing ran."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ResolutionRefused(Exception):
    """A person's attempt to close an UNCERTAIN operation was refused. Nothing changed. ``code`` is closed and safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class WriterUnavailable(Exception):
    """The writer cannot run at all (no approved identity, grants or target). Raised before any redemption."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class WriteAdapter(Protocol):
    identity: str

    def readiness(self) -> tuple[str, ...]: ...

    def apply(self, grant: Mapping[str, Any], plan: StatementPlan, *, redeem: Callable[[str], bool],
              budget: ExecutionBudget) -> ExecutorResult: ...


@dataclass(frozen=True)
class ExecutionContext:
    operation_id: str
    request_id: str
    decision_id: str
    binding_digest_v2: str
    current_binding: Mapping[str, Any]
    plan: StatementPlan
    triggered_by: str


@dataclass(frozen=True)
class ExecutionOutcome:
    operation_id: str
    state: str
    outcome: str                   # succeeded | failed | uncertain | blocked | expired | refused
    reasons: tuple[str, ...]
    effect_possible: bool
    verification_status: str = "not_run"
    audit_status: str = "unknown"
    decision_id: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"operation_id": self.operation_id, "state": self.state, "outcome": self.outcome,
                "reasons": list(self.reasons), "effect_possible": self.effect_possible,
                "verification_status": self.verification_status, "audit_status": self.audit_status,
                "decision_id": self.decision_id}


# ============================================================================================ runner (behind the VSL gates)
class GovernedExecutionRunner:
    """The protected action behind ``GovernedActionService``'s gated ``execute_action`` node. It is reachable only along
    the approved edge, and only with the authorisation record that node writes."""

    def __init__(self) -> None:
        self.service: "GovernedExecutionService | None" = None

    def execute(self, action: str, authorisation_entry_id: str, context: ExecutionContext | None = None) -> dict[str, Any]:
        if not authorisation_entry_id or not isinstance(context, ExecutionContext) or self.service is None:
            raise UnauthorisedExecution("governed execution reached without an authorisation record and context")
        if action != APPLY_DATABASE_UPDATE:
            raise UnauthorisedExecution("governed execution reached for an action it does not perform")
        return self.service._protected_path(context, authorisation_entry_id)


# ============================================================================================ service
class GovernedExecutionService:
    def __init__(self, *, gateway: GovernanceGateway, governed: GovernedActionService, runner: GovernedExecutionRunner,
                 approvals: ApprovalService, operations: OperationRecordStore, grants: GrantStore, ledger: LedgerService,
                 signer: GrantSigner, writer: WriteAdapter, verification: VerificationService,
                 clock: Callable[[], datetime] | None = None) -> None:
        if governed.runner is not runner:
            raise GatewayConfigError("the governed action service must run this execution runner")
        self.gateway, self.governed, self.runner = gateway, governed, runner
        self.approvals, self.operations, self.grants, self.ledger = approvals, operations, grants, ledger
        self.signer, self.writer, self.verification = signer, writer, verification
        self.policy = gateway.policy
        self.clock = clock or approvals.clock
        self._lock = threading.Lock()
        runner.service = self

    # ------------------------------------------------------------------------------------------ entry point
    async def run(self, operation_id: str, *, triggered_by: str) -> ExecutionOutcome:
        """Run one APPROVED database update through the full protected path. An unexpected error before the protected path
        is a refusal with no state change (nothing was spent); errors inside it are settled honestly by the path itself."""
        try:
            return await self._run(operation_id, triggered_by=triggered_by)
        except (OperationNotFound, AutomationDeniedException):
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed: an error is never an authorisation
            log.warning("governed execution error", extra={"operation_id": operation_id, "error": type(exc).__name__})
            op = self.operations.get(operation_id)
            if op is None:
                raise OperationNotFound(operation_id) from exc
            return ExecutionOutcome(operation_id, op["state"], "refused", ("governance_error:" + type(exc).__name__,), False,
                                    op.get("verification_status") or "not_run", "unknown")

    async def _run(self, operation_id: str, *, triggered_by: str) -> ExecutionOutcome:
        op = self.operations.get(operation_id)
        if op is None:
            raise OperationNotFound(operation_id)
        if op["kind"] != KIND:
            return self._refused(op, "not_a_database_update")
        if op["state"] != APPROVED:
            return self._refused(op, "not_executable_in_state:" + op["state"])
        rid = op.get("approval_request_id")
        if not rid:
            return self._block(op, "approval_missing")
        # ---- G6: the approval
        verdict = self.approvals.check(rid)
        if verdict.state == "expired":
            moved = self._move(op, EXPIRED, "approval_expired")
            return self._outcome(moved, "expired", ("approval_expired",), False)
        if verdict.state != "approved_valid" or verdict.record is None:
            return self._block(op, "approval_" + _code(verdict.reason or verdict.state))
        record = verdict.record
        bound = self.approvals.store.get_binding_v2(rid)
        if bound is None:
            return self._block(op, "approval_not_digest_v2")
        try:
            action = validate_database_update(op["action_type"], op["parameters"])
        except ActionRejected:
            return self._block(op, "action_no_longer_valid")
        # ---- G7: revalidation at the time of use (nothing is spent before this passes)
        if not self.ledger.healthy():
            return self._refused(op, "ledger_degraded")  # FAIL-003: no new claim; the approval stays unspent and expires
        resolution = self.gateway.resolve(action)
        classification = self.gateway.classify(action, resolution)
        reasons: list[str] = []
        if (self.policy.version, self.policy.digest) != (bound.policy_set_version, bound.policy_set_digest):
            reasons.append("policy_set_changed")
        if classification.risk_class != bound.risk_class:
            reasons.append("risk_class_changed")
        if not resolution.approved:
            reasons.extend(resolution.reasons or ("target_no_longer_approved",))
        if self._target_busy(op):
            reasons.append("target_busy")  # INV-016 barrier: another operation is in flight or UNCERTAIN on this target
        writer_reasons = tuple(self.writer.readiness())
        if writer_reasons:
            reasons.append("writer_unavailable")
        verifier_reasons = tuple(self.verification.verifier.readiness())
        if verifier_reasons:
            reasons.append("verifier_unavailable")
        decision_id = "exd-" + uuid.uuid4().hex
        try:
            ev14 = self.ledger.commit(LedgerEvent("EV-14", decision_id, operation_id, {
                "approval_request_id": rid, "policy_set_version": self.policy.version,
                "risk_class": classification.risk_class, "revalidation": "failed" if reasons else "passed",
                "reasons": [_code(r) for r in reasons][:25], "writer_reasons": [_code(r) for r in writer_reasons][:10],
                "verifier_reasons": [_code(r) for r in verifier_reasons][:10], "triggered_by": _code(triggered_by)}))
        except LedgerUnavailable:
            return self._refused(op, "ledger_degraded")
        if reasons:
            return self._block(op, reasons[0], all_reasons=tuple(reasons))
        meta_row = self.approvals.store.get_evidence(rid)
        investigation_id, meta = meta_row if meta_row else ("", ())
        current_binding = build_binding(
            operation_id=operation_id, action=action, resolution=resolution, classification=classification,
            policy=self.policy, requester=bound.binding["requester"], evidence_refs=list(op["evidence_refs"]),
            evidence_set_digest=op["evidence_set_digest"], report_status=op["report_status"],
            expires_at=bound.binding["expires_at"], idem_key=op["idempotency_key"])
        context = ExecutionContext(operation_id, rid, decision_id, bound.binding_digest_v2, current_binding,
                                   StatementPlan.from_parameters(action.parameters), triggered_by)
        gate_input = GateInput(
            action=action.action_type, report_status=op["report_status"], cited_evidence_ids=tuple(op["evidence_refs"]),
            known_evidence_ids=tuple(m.evidence_id for m in meta),
            approval=ApprovalContext(approved_by=record.decided_by or "", approved_action=action.action_type, reference=rid),
            evidence=tuple(meta), evidence_policy=self.gateway.evidence_policy, investigation_id=investigation_id or None,
            evaluated_at=self.clock(), context=context)
        # ---- the compiled VSL gates, then (only on the approved edge) the protected path
        result = await self.governed.govern(gate_input, decision_id=decision_id, caused_by=ev14.entry_id)
        current = self.operations.get(operation_id) or op
        for mine in ("already_claimed", "operation_state_changed"):
            if mine in result.reasons:  # another trigger of THIS operation ran it; this trigger did nothing
                return self._refused(current, mine)
        if current["state"] == APPROVED:  # the gates refused (or failed) before the protected path started
            reason = "gate_" + _code(result.outcome) if not result.reasons else "gate_" + _code(result.reasons[0])
            return self._block(current, reason[:64], all_reasons=tuple(result.reasons) or (result.outcome,),
                               decision_id=decision_id)
        return self._final(current, decision_id)

    async def run_approved(self, *, triggered_by: str = "gateway-worker", limit: int = 50) -> list[ExecutionOutcome]:
        """One Gateway worker pass (Phase 6 document 5 §6, X1): drive every APPROVED database update, oldest first. Each is
        re-checked in full by ``run``; nothing is retried, and an operation that cannot run is BLOCKED or left for expiry."""
        due = [op for op in self.operations.open_operations(limit=500) if op["state"] == APPROVED and op["kind"] == KIND]
        outcomes: list[ExecutionOutcome] = []
        for op in due[:limit]:
            try:
                outcomes.append(await self.run(op["operation_id"], triggered_by=triggered_by))
            except OperationNotFound:
                continue
        return outcomes

    # ------------------------------------------------------------------------------------------ G8 to G12
    def _protected_path(self, ctx: ExecutionContext, authorisation_entry_id: str) -> dict[str, Any]:
        with self._lock:
            try:
                return self._protected_path_locked(ctx, authorisation_entry_id)
            except AutomationDeniedException:
                raise
            except Exception as exc:  # noqa: BLE001 - settle honestly, never report success on an unexpected error
                log.warning("protected path error", extra={"operation_id": ctx.operation_id, "error": type(exc).__name__})
                return self._settle_unexpected(ctx, "protected_path_error:" + type(exc).__name__)

    def _protected_path_locked(self, ctx: ExecutionContext, auth_entry: str) -> dict[str, Any]:
        op = self.operations.get(ctx.operation_id)
        if op is None or op["state"] != APPROVED:
            return {"status": "blocked", "reasons": ["operation_state_changed"]}
        rid, store, now = ctx.request_id, self.approvals.store, _ts(self.clock())
        # ---- G8 claim
        if not store.claim_execution(op["idempotency_key"], rid, ctx.decision_id, now):
            if store.claim_state(rid) is not None:
                return {"status": "blocked", "reasons": ["already_claimed"]}  # a concurrent run of THIS operation: no change
            self._block(op, "duplicate_or_unreconciled_operation")
            return {"status": "blocked", "reasons": ["duplicate_or_unreconciled_operation"]}
        try:
            ev15 = self.ledger.commit(LedgerEvent("EV-15", ctx.decision_id, ctx.operation_id,
                                                  {"approval_request_id": rid, "claim_ref": ctx.decision_id},
                                                  caused_by=auth_entry))
            # before-image of the columns the update may not touch, taken by the verifier on its own read path
            plan = ctx.plan
            try:
                before = self.verification.verifier.probe(plan.target, plan.key_column, plan.key_values,
                                                          frozenset(plan.new_values))
            except AutomationDeniedException:
                raise
            except (VerifierUnavailable, Exception) as exc:  # noqa: BLE001 - no probe, no execution
                return self._release_and_block(op, rid, "verifier_unavailable_before_execution", exc)
            # ---- G9 (CP-3): the intent is durable and read back BEFORE the approval is spent
            ev16 = self.ledger.commit(LedgerEvent("EV-16", ctx.decision_id, ctx.operation_id, {
                "approval_request_id": rid, "binding_digest_v2": ctx.binding_digest_v2, "plan_digest": plan.digest,
                "template_id": plan.template_id, "keys": len(plan.key_values),
                "before_digest": hashlib.sha256(canonical(sorted(before.items())).encode()).hexdigest(),
                "writer_identity": _code(self.writer.identity), "verifier_identity": _code(self.verification.verifier.identity)},
                caused_by=ev15.entry_id))
        except (LedgerUnavailable, GovernanceLedgerError) as exc:
            return self._release_and_block(op, rid, "ledger_commit_failed", exc)
        try:
            self.approvals.consume_v2(rid, ctx.decision_id, expected_digest_v2=ctx.binding_digest_v2,
                                      operation_id=ctx.operation_id, active_policy=self.policy.active,
                                      current_binding=ctx.current_binding)
        except ApprovalDenied as exc:
            return self._release_and_block(op, rid, "approval_" + _code(exc.code), exc)
        # ---- the approval is spent from here on. Issue the single-use grant, then hand it to the writer
        issued = self.clock()
        grant = {"grant_id": "grt-" + uuid.uuid4().hex, "operation_id": ctx.operation_id, "approval_request_id": rid,
                 "claim_ref": ctx.decision_id, "binding_digest": ctx.binding_digest_v2, "plan_digest": plan.digest,
                 "nonce": secrets.token_hex(16), "key_id": self.signer.key_id, "issued_at": _ts(issued),
                 "expires_at": _ts(issued + timedelta(seconds=self.policy.limits.grant_ttl_seconds))}
        grant["seal"] = self.signer.seal(grant)
        try:
            self.grants.insert(grant)
            op = self.operations.transition(ctx.operation_id, to_state=EXECUTING, reason="grant_issued", actor=ACTOR,
                                            expected_state=APPROVED, expected_version=op["version"],
                                            details={"claim_id": ctx.decision_id, "grant_id": grant["grant_id"],
                                                     "execution_status": "granted", "execution_started_at": _ts(issued)})
        except (StoreError, TargetBusy, StaleOperation) as exc:
            self._void_grant(grant["grant_id"])
            store.finish_claim(rid, "failed", _ts(self.clock()))
            reason = "target_busy" if isinstance(exc, TargetBusy) else "interrupted_before_grant"
            current = self.operations.get(ctx.operation_id)
            if current and current["state"] == APPROVED:
                self._move(current, BLOCKED, reason)
            return {"status": "blocked", "reasons": [reason]}
        # ---- G10: delivery and result capture
        result, error = self._deliver(grant, plan)
        if error is not None and error[0] == "rejected":  # refused before redemption: provably no effect
            return self._finish_without_effect(op, ctx, grant, ev16.entry_id, error[1])
        if result is None or result.status not in ("committed", "rolled_back"):
            return self._uncertain_after_delivery(op, ctx, grant, ev16.entry_id, result,
                                                  error[1] if error else "executor_result_unknown", before)
        if result.status == "rolled_back":
            return self._failed(op, ctx, ev16.entry_id, result)
        return self._verify_and_finish(op, ctx, ev16.entry_id, result, before)

    # ------------------------------------------------------------------------------------------ delivery
    def _deliver(self, grant: Mapping[str, Any], plan: StatementPlan) -> tuple[ExecutorResult | None, tuple[str, str] | None]:
        budget = ExecutionBudget(float(self.policy.limits.execution_budget_seconds), float(self.policy.limits.lock_timeout_seconds))

        def redeem(grant_id: str) -> bool:
            return self.grants.redeem(grant_id, by=self.writer.identity, now=_ts(self.clock()))

        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="governed-write")
        future = pool.submit(self.writer.apply, dict(grant), plan, redeem=redeem, budget=budget)
        try:
            return future.result(timeout=budget.total_seconds), None
        except FutureTimeout:
            budget.cancel.set()  # fence: a writer that has not yet committed must now roll back
            return None, ("unknown", "execution_budget_exceeded")
        except GrantRejected as exc:
            return None, ("rejected", "grant_rejected:" + _code(exc.code))
        except WriterUnavailable as exc:
            return None, ("rejected", "writer_unavailable:" + _code(exc.code))
        except AutomationDeniedException:
            raise
        except Exception as exc:  # noqa: BLE001 - after redemption anything else means the effect is unknown
            return None, ("unknown", "executor_interrupted:" + type(exc).__name__)
        finally:
            pool.shutdown(wait=False)

    # ------------------------------------------------------------------------------------------ settlements
    def _finish_without_effect(self, op: Mapping[str, Any], ctx: ExecutionContext, grant: Mapping[str, Any], cause: str,
                               reason: str) -> dict[str, Any]:
        stored = self.grants.get(grant["grant_id"])
        if stored and stored["state"] == "redeemed":  # it was redeemed after all: cannot prove no effect
            return self._uncertain_after_delivery(op, ctx, grant, cause, None, reason, None)
        self._void_grant(grant["grant_id"])
        self.approvals.store.finish_claim(ctx.request_id, "failed", _ts(self.clock()))
        events = [self._event("EV-17", ctx, {"execution_status": "not_run", "reason": _code(reason)}, cause),
                  self._event("EV-19", ctx, {"final_state": FAILED, "reason": _code(reason)}, cause)]
        self._transition(op, FAILED, "no_effect:" + _code(reason)[:50], {"execution_status": "not_run",
                         "failure_code": _code(reason), "execution_finished_at": _ts(self.clock())}, events)
        return {"status": "failed", "reasons": [reason]}

    def _failed(self, op: Mapping[str, Any], ctx: ExecutionContext, cause: str, result: ExecutorResult) -> dict[str, Any]:
        self.approvals.store.finish_claim(ctx.request_id, "failed", _ts(self.clock()))
        events = [self._event("EV-17", ctx, {"execution_status": "rolled_back", "reason": _code(result.reason),
                                             "rows_affected": result.rows_affected,
                                             "writer_identity": _code(result.identity)}, cause, as_action=None),
                  self._event("EV-19", ctx, {"final_state": FAILED, "reason": _code(result.reason)}, cause)]
        self._transition(op, FAILED, "rolled_back:" + _code(result.reason)[:50],
                         {"execution_status": "rolled_back", "failure_code": _code(result.reason),
                          "executor_result_json": result.as_json(), "execution_finished_at": result.finished_at or _ts(self.clock())},
                         events)
        return {"status": "failed", "reasons": [result.reason]}

    def _uncertain_after_delivery(self, op: Mapping[str, Any], ctx: ExecutionContext, grant: Mapping[str, Any], cause: str,
                                  result: ExecutorResult | None, reason: str, before: Mapping[str, str] | None) -> dict[str, Any]:
        self.approvals.store.mark_claim_uncertain(ctx.request_id, _ts(self.clock()))
        probe = "not_run"
        if before is not None:  # a read-only probe is attached as evidence only; it never changes the state (§9)
            outcome = self._run_verification(ctx, before, executor_identity=self.writer.identity)
            probe = outcome.report.effect if outcome.report else outcome.status
        events = [self._event("EV-17", ctx, {"execution_status": "unknown", "reason": _code(reason)}, cause),
                  self._event("EV-20", ctx, {"uncertain_kind": "interrupted", "reason": _code(reason), "probe": _code(probe)},
                              cause)]
        details = {"execution_status": "unknown", "uncertain_kind": "interrupted", "failure_code": _code(reason)}
        if result is not None:
            details["executor_result_json"] = result.as_json()
        self._transition(op, UNCERTAIN, "interrupted", details, events)
        return {"status": "uncertain", "reasons": [reason]}

    def _verify_and_finish(self, op: Mapping[str, Any], ctx: ExecutionContext, cause: str, result: ExecutorResult,
                           before: Mapping[str, str]) -> dict[str, Any]:
        # EV-17 is the effect itself: vsl-core's action record, under the decision id of the gate records
        ev17 = self._event("EV-17", ctx, {"execution_status": "committed", "rows_affected": result.rows_affected,
                                          "reason": _code(result.reason), "writer_identity": _code(result.identity)}, cause)
        op = self._transition(op, VERIFYING, "executor_committed",
                              {"execution_status": "committed", "executor_result_json": result.as_json(),
                               "execution_finished_at": result.finished_at or _ts(self.clock())},
                              [outbox_event(ev17, as_action=APPLY_DATABASE_UPDATE)], raw=True)
        self.ledger.drain()
        # ---- G11: independent verification
        verification = self._run_verification(ctx, before, executor_identity=result.identity)
        state, kind, reason = settle(result.status, verification)
        if result.rows_affected != len(ctx.plan.key_values) and state == SUCCEEDED:
            state, kind, reason = UNCERTAIN, "verification_mismatch", "row_count_mismatch"  # SC-1
        report = verification.report
        ev18 = self._event("EV-18", ctx, {"verification_status": verification.status, "reason": _code(verification.reason),
                                          "findings": [_code(f) for f in verification.findings][:25],
                                          "verifier_identity": _code(report.identity if report else self.verification.verifier.identity),
                                          "independent": verification.independent, "attempts": verification.attempts,
                                          "after_image_digest": report.after_image_digest if report else None}, cause)
        vdetails = {"verification_status": verification.status if verification.status in
                    ("passed", "failed", "inconclusive", "unavailable") else "inconclusive"}
        if report is not None:
            vdetails["after_image_digest"] = report.after_image_digest
            vdetails["verification_digest"] = hashlib.sha256(canonical(asdict(report)).encode()).hexdigest()
        if state == SUCCEEDED:
            # ---- G12: the result events are committed and read back BEFORE the state may say SUCCEEDED (SC-6, SC-8)
            try:
                self.ledger.drain()
                if self.ledger.pending_for(ctx.operation_id):
                    raise LedgerUnavailable("evidence_pending")
                self.ledger.commit(ev18)
                ev19 = self._event("EV-19", ctx, {"final_state": SUCCEEDED, "verification_status": PASSED}, cause)
                self.ledger.commit(ev19)
            except (LedgerUnavailable, GovernanceLedgerError):
                self.approvals.store.mark_claim_uncertain(ctx.request_id, _ts(self.clock()))
                pending = [e for e in (ev18, self._event("EV-20", ctx, {"uncertain_kind": "unrecorded_success"}, cause))
                           if self.ledger.port.find_event(e.event_id) is None]
                self._transition(op, UNCERTAIN, "unrecorded_success",
                                 {**vdetails, "uncertain_kind": "unrecorded_success"}, pending)
                return {"status": "uncertain", "reasons": ["unrecorded_success"]}
            self.approvals.store.finish_claim(ctx.request_id, "succeeded", _ts(self.clock()))
            self._transition(op, SUCCEEDED, "verified", {**vdetails, "ledger_commit_state": "committed"}, [], drain=False)
            return {"status": "executed", "reasons": []}
        self.approvals.store.mark_claim_uncertain(ctx.request_id, _ts(self.clock()))
        ev20 = self._event("EV-20", ctx, {"uncertain_kind": kind or "verification_unavailable", "reason": _code(reason)}, cause)
        self._transition(op, UNCERTAIN, _code(reason), {**vdetails, "uncertain_kind": kind or "verification_unavailable",
                                                        "failure_code": _code(reason)}, [ev18, ev20])
        return {"status": "verification_failed" if kind == "verification_mismatch" else "uncertain", "reasons": [reason]}

    def _run_verification(self, ctx: ExecutionContext, before: Mapping[str, str], *, executor_identity: str) -> VerificationOutcome:
        plan = ctx.plan
        request = VerificationRequest(ctx.operation_id, plan.target, plan.key_column, plan.key_values,
                                      dict(plan.new_values), {k: dict(v) for k, v in plan.expected_before.items()},
                                      dict(before))
        return self.verification.verify(request, executor_identity=executor_identity)

    def _settle_unexpected(self, ctx: ExecutionContext, reason: str) -> dict[str, Any]:
        op = self.operations.get(ctx.operation_id)
        if op is None:
            return {"status": "uncertain", "reasons": [reason]}
        if op["state"] == APPROVED:
            grant = self.grants.for_operation(ctx.operation_id)
            approval = self.approvals.store.get(ctx.request_id)
            if grant is None and approval is not None and approval.status != CONSUMED:
                self.approvals.store.finish_claim(ctx.request_id, "released", _ts(self.clock()))
                self._move(op, BLOCKED, _code(reason))
                return {"status": "blocked", "reasons": [reason]}
            self._move(op, BLOCKED, "interrupted_before_grant")
            return {"status": "blocked", "reasons": ["interrupted_before_grant"]}
        if op["state"] in (EXECUTING, VERIFYING):
            self.approvals.store.mark_claim_uncertain(ctx.request_id, _ts(self.clock()))
            self._transition(op, UNCERTAIN, "interrupted", {"uncertain_kind": "interrupted", "failure_code": _code(reason)},
                             [self._event("EV-20", ctx, {"uncertain_kind": "interrupted", "reason": _code(reason)}, None)])
        return {"status": "uncertain", "reasons": [reason]}

    def _release_and_block(self, op: Mapping[str, Any], rid: str, reason: str, exc: Exception) -> dict[str, Any]:
        """Before the approval is spent: release the claim and block. Nothing ran and the approval is unspent."""
        self.approvals.store.finish_claim(rid, "released", _ts(self.clock()))
        current = self.operations.get(op["operation_id"]) or op
        if current["state"] == APPROVED:
            self._move(current, BLOCKED, _code(reason))
        log.info("protected path stopped before consumption", extra={"operation_id": op["operation_id"], "reason": reason,
                                                                       "error": type(exc).__name__})
        return {"status": "blocked", "reasons": [reason]}


    # ------------------------------------------------------------------------------------------ human resolution (HUM-006)
    def resolve_uncertain(self, operation_id: str, *, credential: object, outcome: str, note: str = "") -> dict[str, Any]:
        """Close an UNCERTAIN operation. Only a person who may approve database updates (``recovery_admin``) can do it, and
        the person's claim is checked against a FRESH independent read-only verification: ``failed`` ("the change did not
        happen") needs the verifier to find every row unchanged, ``succeeded`` needs it to find the approved values. If the
        verifier cannot run or disagrees, nothing changes and the operation stays UNCERTAIN. Nothing here writes to the target
        database, retries the execution or consumes anything; the target barrier is released only by the state change."""
        if outcome not in ("failed", "succeeded"):
            raise ResolutionRefused("outcome_invalid")
        identity = self.approvals.auth.authenticate(credential)
        if identity is None:
            raise ResolutionRefused("unauthenticated")
        if identity.subject.startswith(POLICY_PRINCIPAL_PREFIX) or has_reserved_prefix(identity.subject) or not is_permitted(
                identity.roles, f"recovery:approve:{APPLY_DATABASE_UPDATE}"):
            raise ResolutionRefused("not_permitted")
        op = self.operations.get(operation_id)
        if op is None or op["kind"] != KIND:
            raise ResolutionRefused("not_found")
        if op["state"] != UNCERTAIN:
            raise ResolutionRefused("not_uncertain")
        try:
            action = validate_database_update(op["action_type"], op["parameters"])
        except ActionRejected as exc:
            raise ResolutionRefused("action_no_longer_valid") from exc
        plan = StatementPlan.from_parameters(action.parameters)
        try:
            now_image = self.verification.verifier.probe(plan.target, plan.key_column, plan.key_values, frozenset(plan.new_values))
        except VerifierUnavailable as exc:  # no evidence, no resolution
            raise ResolutionRefused("verifier_unavailable") from exc
        request = VerificationRequest(operation_id, plan.target, plan.key_column, plan.key_values, dict(plan.new_values),
                                      {k: dict(v) for k, v in plan.expected_before.items()}, dict(now_image))
        verification = self.verification.verify(request, executor_identity=self.writer.identity)
        effect = verification.report.effect if verification.report else "unknown"
        if verification.status == "unavailable" or not verification.independent or verification.report is None:
            raise ResolutionRefused("verifier_unavailable")
        if outcome == "succeeded" and not (verification.status == PASSED and effect == "applied"):
            raise ResolutionRefused("evidence_does_not_show_success")
        if outcome == "failed" and effect != "absent":
            raise ResolutionRefused("evidence_does_not_show_no_effect")
        to_state = SUCCEEDED if outcome == "succeeded" else FAILED
        decision_id = "exd-" + uuid.uuid4().hex
        rid = op.get("approval_request_id") or ""
        ev = LedgerEvent("EV-19", decision_id, operation_id, {
            "final_state": to_state, "resolution": "human_reconciled", "resolved_by": _code(identity.subject),
            "verifier_effect": _code(effect), "verification_status": _code(verification.status),
            "other_columns_check": "not_repeated", "after_image_digest": verification.report.after_image_digest,
            "note_present": bool((note or "").strip())})
        details = {"verification_status": verification.status if verification.status in ("passed", "failed", "inconclusive") else "inconclusive",
                   "after_image_digest": verification.report.after_image_digest, "failure_code": "human_reconciled"}
        moved = self._transition(op, to_state, "human_reconciled", details, [ev])
        if rid:
            self.approvals.store.release_uncertain(op["idempotency_key"], _ts(self.clock()))
        return {"operation_id": operation_id, "state": moved["state"], "resolution": outcome, "verifier_effect": effect,
                "resolved_by": identity.subject, "decision_id": decision_id}

    # ------------------------------------------------------------------------------------------ helpers
    def _event(self, code: str, ctx: ExecutionContext, fields: Mapping[str, Any], cause: str | None, *,
               as_action: str | None = None) -> LedgerEvent:
        clean = {k: v for k, v in fields.items() if v is not None}
        return LedgerEvent(code, ctx.decision_id, ctx.operation_id, clean, caused_by=cause)

    def _transition(self, op: Mapping[str, Any], to_state: str, reason: str, details: Mapping[str, Any],
                    events: list[Any], *, raw: bool = False, drain: bool = True) -> dict[str, Any]:
        """One state change with its evidence in the same transaction (transactional outbox), then an attempt to publish."""
        rows = list(events) if raw else [outbox_event(e) for e in events]
        current = self.operations.get(op["operation_id"]) or op
        pending_state = "pending_outbox" if rows else None
        det = {k: v for k, v in details.items()}
        if pending_state and "ledger_commit_state" not in det:
            det["ledger_commit_state"] = pending_state
        moved = self.operations.transition(op["operation_id"], to_state=to_state, reason=reason[:64], actor=ACTOR,
                                           expected_state=current["state"], expected_version=current["version"],
                                           details=det, outbox=rows)
        if drain and rows:
            report = self.ledger.drain()
            if report.remaining == 0 and self.ledger.pending_for(op["operation_id"]) == 0:
                moved = self.operations.annotate(op["operation_id"], expected_version=moved["version"],
                                                 details={"ledger_commit_state": "committed"})
            elif not self.ledger.degraded():
                self.ledger.enter_degraded("outbox_delivery_failed")
        return moved

    def _move(self, op: Mapping[str, Any], to_state: str, reason: str) -> dict[str, Any]:
        return self.operations.transition(op["operation_id"], to_state=to_state, reason=_code(reason)[:64], actor=ACTOR,
                                          expected_state=op["state"], expected_version=op["version"],
                                          details={"failure_code": _code(reason)} if to_state == BLOCKED else None)

    def _target_busy(self, op: Mapping[str, Any]) -> bool:
        return any(other["operation_id"] != op["operation_id"] and other["state"] in (EXECUTING, VERIFYING, UNCERTAIN)
                   and other["environment_id"] == op["environment_id"] and other["target"] == op["target"]
                   for other in self.operations.open_operations())

    def _void_grant(self, grant_id: str) -> None:
        try:
            self.grants.settle(grant_id, "void")
        except StoreError:
            pass

    def _block(self, op: Mapping[str, Any], reason: str, *, all_reasons: tuple[str, ...] = (),
               decision_id: str | None = None) -> ExecutionOutcome:
        moved = self._move(op, BLOCKED, reason)
        return self._outcome(moved, "blocked", all_reasons or (reason,), False, decision_id)

    def _refused(self, op: Mapping[str, Any], reason: str) -> ExecutionOutcome:
        return self._outcome(op, "refused", (reason,), False)

    def _final(self, op: Mapping[str, Any], decision_id: str) -> ExecutionOutcome:
        state = op["state"]
        outcome = {SUCCEEDED: "succeeded", FAILED: "failed", UNCERTAIN: "uncertain", BLOCKED: "blocked"}.get(state, "uncertain")
        reasons = tuple(r for r in (op.get("failure_code") or op.get("uncertain_kind") or op.get("state_reason"),) if r)
        effect = op.get("execution_status") in ("committed", "unknown")
        return self._outcome(op, outcome, reasons, effect, decision_id)

    def _outcome(self, op: Mapping[str, Any], outcome: str, reasons: tuple[str, ...], effect: bool,
                 decision_id: str | None = None) -> ExecutionOutcome:
        audit = self.ledger.evidence_for(op["operation_id"])["audit_status"]
        return ExecutionOutcome(op["operation_id"], op["state"], outcome, tuple(reasons), effect,
                                op.get("verification_status") or "not_run", audit, decision_id)


def _code(value: object) -> str:
    text = re.sub(r"[^A-Za-z0-9_.:@-]", "_", str(value))[:64]
    return text or "unknown"
