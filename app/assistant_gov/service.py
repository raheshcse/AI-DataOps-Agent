"""The backend governance service for assistant tool invocations (Phase 8.6). One instance per process.

``admit`` is called BEFORE the dashboard dispatches a capability; ``complete`` is called AFTER, with the outcome. Between them the
dashboard (and only its single dispatcher) performs the backend call with the SAME token, so the backend's own permission check
remains authoritative. What this service adds, in order:

1. compute the facts about the request (registry, schema, the caller's own permissions, budgets, resource state, evidence readiness);
2. run the AGT gates through the compiled VSL graph (``gates.py``). Any gate that denies, or raises, denies (AGT-INV-07);
3. durably record the decision: Class A decisions go to the transactional outbox (the SQLite transaction must commit BEFORE the
   dispatcher is told to proceed); a failed write denies;
4. at completion, re-evaluate the continuity Invariants, record the outcome and drain the outbox (idempotent by event id).

Honest limits (documented in the Phase 8.5-8.6 report): the backend cannot force the dashboard to call ``admit`` first, because
the dashboard is a separate process. The controls that make the dispatcher the only path are static tests and the dispatcher's
design; the backend permission check is what still holds if the dashboard is bypassed. The decision registry here is in memory
(one process); a restart forgets open decisions, and a completion for an unknown decision is refused and recorded.

Nothing here records free text, raw arguments, prompts, model output, row values or secrets: events carry codes, ids, digests
and counts only (``LedgerEvent.validate`` enforces it).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence

from vsl_core.ledger import LedgerEntryType

from app.assistant_gov import registry as reg
from app.assistant_gov.gates import Admission, Completion, build_admission_graph, build_completion_graph
from app.gateway.ledger_service import LedgerService, outbox_event
from app.governance.ledger import GovernanceLedgerError, GovernanceRecorder
from app.governance.ledger_port import LedgerEvent, LedgerEventInvalid, assistant_events_active, new_event_id
from app.persistence.database import StoreError
from app.recovery.approval_integrity import has_reserved_prefix

logger = logging.getLogger("app.assistant_gov")

APPROVAL_FAMILY = frozenset({"approval.decide", "operation.execute"})
REVIEWED_EXCEPTIONS = frozenset({"investigation.start"})     # the only Class A capability with a state effect (an investigation record)
SUSPICIOUS_REASONS = frozenset({"capability_not_registered", "class_d_prohibited", "approval_or_execution_not_available_to_the_agent"})
ALARM_THRESHOLD, ALARM_WINDOW = 5, 600.0                   # repeated suspicious attempts raise an operator-visible signal (never a terminal)


class ResourceProbe(Protocol):
    def incident_exists(self, incident_id: str) -> bool: ...
    def investigation_active(self, incident_id: str) -> bool: ...


class StoreProbe:
    """Resource facts from the operations store (read-only). An unreadable store is reported as "does not exist": a denial."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def incident_exists(self, incident_id: str) -> bool:
        try:
            return self.store.get_incident(incident_id) is not None
        except Exception:  # noqa: BLE001
            return False

    def investigation_active(self, incident_id: str) -> bool:
        try:
            return any(str(i.get("status")) in ("pending", "running") for i in self.store.list_investigations(incident_id))
        except Exception:  # noqa: BLE001
            return True      # cannot tell: treat as conflicting (fail closed)


@dataclass(frozen=True)
class Principal:
    subject: str
    permissions: frozenset[str]


@dataclass(frozen=True)
class AdmitResult:
    allowed: bool
    decision_id: str
    capability_id: str
    capability_class: str | None
    outcome: str                         # admitted | denied | handoff | prohibited
    denied_by: str | None = None
    reasons: tuple[str, ...] = ()
    passed: tuple[str, ...] = ()
    evidence: str = "recorded"           # recorded | not_recorded
    registry_digest: str = reg.APPROVED_REGISTRY_DIGEST
    handoff: str = ""

    def public(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "decision_id": self.decision_id, "capability_id": self.capability_id,
                "capability_class": self.capability_class, "outcome": self.outcome, "denied_by": self.denied_by,
                "reasons": list(self.reasons), "gates_passed": list(self.passed), "evidence": self.evidence,
                "registry_digest": self.registry_digest, "handoff": self.handoff}


@dataclass(frozen=True)
class CompleteResult:
    accepted: bool
    decision_id: str
    reasons: tuple[str, ...] = ()
    denied_by: str | None = None
    evidence_status: str = "pending"     # pending | complete | not_recorded
    terminal: bool = False

    def public(self) -> dict[str, Any]:
        return {"accepted": self.accepted, "decision_id": self.decision_id, "reasons": list(self.reasons), "denied_by": self.denied_by,
                "evidence_status": self.evidence_status, "terminal": self.terminal}


@dataclass
class _Open:
    subject: str
    capability_id: str
    admit_event_id: str
    started: float
    completed: bool = False
    # Phase 9.3: what exactly was admitted, kept in memory only so a later dispatch authorisation can be checked against it.
    arguments: dict[str, Any] | None = None
    argument_digest: str = ""
    registry_version: str = ""
    registry_digest: str = ""
    principal_reference: str = ""
    expires_at: float = 0.0            # on ``clock`` (monotonic): the admission can be dispatched until then
    dispatched: bool = False


@dataclass(frozen=True)
class DispatchAuthorisation:
    ok: bool
    reason: str = ""
    token: str = ""                    # the signed Invocation Authorisation (never logged, never stored)
    tool: str = ""
    argument_digest: str = ""
    invocation_id: str = ""            # the IA's jti
    expires_at_ms: int = 0


ADMISSION_TTL_SECONDS = 60.0


def principal_ref(subject: str) -> str:
    return "sub-" + hashlib.sha256((subject or "").encode("utf-8")).hexdigest()[:16]


def _code(text: Any, limit: int = 120) -> str:
    out = "".join(ch if (ch.isalnum() or ch in "_.:@-") else "_" for ch in str(text))[:limit]
    return out or "unknown"


class AssistantGovernance:
    def __init__(self, ledger: LedgerService, probe: ResourceProbe, *, recorder: GovernanceRecorder | None = None,
                 clock: Callable[[], float] = time.monotonic, events_active: Callable[[], bool] = assistant_events_active,
                 adapter: Any = None, per_subject_per_minute: int = 120, ia_signer: Any = None,
                 wall_clock: Callable[[], float] = time.time, admission_ttl_seconds: float = ADMISSION_TTL_SECONDS) -> None:
        self.ledger, self.probe, self.recorder, self.clock = ledger, probe, recorder, clock
        self._ia_signer, self._wall_clock, self._admission_ttl = ia_signer, wall_clock, admission_ttl_seconds   # no signer: no IA is ever issued
        self._events_active = events_active
        self._lock = threading.RLock()
        self._open: dict[str, _Open] = {}
        self._rate: dict[tuple[str, str], deque[float]] = {}
        self._subject_rate: dict[str, deque[float]] = {}
        self._cooldown: dict[tuple[str, str, str], float] = {}
        self._suspicious: dict[str, deque[float]] = {}
        self._per_subject = per_subject_per_minute
        self.security_signals: list[dict[str, Any]] = []
        self._admission_graph = build_admission_graph(adapter)
        self._completion_graph = build_completion_graph(adapter)

    def record_sync(self, event: LedgerEvent, *, as_action: str | None = None) -> Any:
        """Protected-work durability (Class B and protected operations): a VERIFIED synchronous ledger commit. A failure puts the service
        in ledger-degraded mode and raises ``LedgerUnavailable``; the caller denies. (Class B is disabled in this phase; the rule is
        implemented and tested so enabling it later cannot weaken it.)"""
        return self.ledger.commit(event, as_action=as_action)

    # ------------------------------------------------------------------------------------------------ admission
    def admit(self, principal: Principal, capability_id: str, arguments: Mapping[str, Any] | None,
              presented_digest: str | None) -> AdmitResult:
        decision_id = "agd-" + uuid.uuid4().hex
        cid = capability_id if isinstance(capability_id, str) else ""
        cap = reg.get(cid)
        den = reg.denied(cid)
        try:
            facts, args = self._facts(principal, cid, cap, den, arguments, presented_digest)
            state = asyncio.run(self._admission_graph.ainvoke({"candidate": facts, "passed": []}))
        except Exception as exc:  # noqa: BLE001 - AGT-INV-07: an error in any gate or fact is a denial, never an approval
            logger.warning("assistant governance error (%s); denying", type(exc).__name__)
            return self._deny(principal, decision_id, cid, cap, den, "governance_error", ("governance_error",), (), None)
        if state.get("denied_by"):
            return self._deny(principal, decision_id, cid, cap, den, state["denied_by"], tuple(state.get("reasons") or ("gate_denied",)),
                              tuple(state.get("passed") or ()), arguments)
        assert cap is not None
        event_id = new_event_id()
        fields = {"capability_id": _code(cid), "capability_class": cap.cls.value, "principal_ref": principal_ref(principal.subject),
                  "required_permission": _code(cap.permission), "registry_version": reg.REGISTRY_VERSION,
                  "registry_digest": reg.APPROVED_REGISTRY_DIGEST, "argument_digest": reg.argument_digest(args),
                  "argument_count": len(args), "gates_passed": list(state.get("passed") or ()), "gamma_basis": "binary_preconditions",
                  "durability": "outbox"}
        try:
            self.ledger.outbox.add([outbox_event(LedgerEvent("EV-A01", decision_id, None, fields, None, event_id))])
        except (StoreError, LedgerEventInvalid):                     # the barrier did not hold: never dispatch
            return self._deny(principal, decision_id, cid, cap, den, "AGT-PN-05", ("outbox_unavailable",), tuple(state.get("passed") or ()),
                              arguments, record=False)
        with self._lock:
            now = self.clock()
            self._open[decision_id] = _Open(principal.subject, cid, event_id, now, arguments=dict(args), argument_digest=reg.argument_digest(args),
                                            registry_version=reg.REGISTRY_VERSION, registry_digest=reg.APPROVED_REGISTRY_DIGEST,
                                            principal_reference=principal_ref(principal.subject), expires_at=now + self._admission_ttl)
            self._rate.setdefault((principal.subject, cid), deque()).append(now)
            self._subject_rate.setdefault(principal.subject, deque()).append(now)
            if cap.cooldown_seconds and "incident_id" in args:
                self._cooldown[(principal.subject, cid, args["incident_id"])] = now
        return AdmitResult(True, decision_id, cid, cap.cls.value, "admitted", None, (), tuple(state.get("passed") or ()))

    def _facts(self, principal: Principal, cid: str, cap: reg.Capability | None, den: reg.Denied | None,
               arguments: Mapping[str, Any] | None, presented: str | None) -> tuple[Admission, dict[str, Any]]:
        digest_ok = reg.digest() == reg.APPROVED_REGISTRY_DIGEST and presented == reg.APPROVED_REGISTRY_DIGEST
        base: dict[str, Any] = {"capability_id": cid, "registered": cap is not None, "registry_digest_ok": digest_ok,
                                "prohibited_class": den.cls.value if den else None,
                                "approval_family": cid in APPROVAL_FAMILY,
                                "subject_trusted": bool(principal.subject) and not has_reserved_prefix(principal.subject)}
        if cap is None:
            return Admission(**base), {}
        schema_error, args = None, {}
        try:
            args = reg.validate_args(cap, arguments)
        except reg.ArgumentError as exc:
            schema_error = exc.code
        base.update(declared_class=cap.cls.value, schema_error=schema_error, permission_held=cap.permission in principal.permissions,
                    classification_ok=reg.classification_ok(cap), class_b=cap.cls is reg.AutonomyClass.B,
                    enabled=cap.enabled and cap.cls is not reg.AutonomyClass.B and (cap.cls is not reg.AutonomyClass.B or reg.CLASS_B_ENABLED),
                    state_change_ok=cap.cls is not reg.AutonomyClass.A or cap.side_effect == "none" or cap.id in REVIEWED_EXCEPTIONS)
        if schema_error is None:
            base["budget_failure"] = self._budget(principal.subject, cap, args)
            base["resource_failure"] = self._resource(cap, args)
        base["evidence_failure"] = self._evidence_failure()
        return Admission(**base), args

    def _budget(self, subject: str, cap: reg.Capability, args: Mapping[str, Any]) -> str | None:
        with self._lock:
            now = self.clock()
            window = self._rate.setdefault((subject, cap.id), deque())
            while window and now - window[0] > 60:
                window.popleft()
            if len(window) >= cap.max_per_minute:
                return "rate_exceeded"
            overall = self._subject_rate.setdefault(subject, deque())
            while overall and now - overall[0] > 60:
                overall.popleft()
            if len(overall) >= self._per_subject:
                return "principal_rate_exceeded"
            if cap.cooldown_seconds and "incident_id" in args:
                last = self._cooldown.get((subject, cap.id, args["incident_id"]))
                if last is not None and now - last < cap.cooldown_seconds:
                    return "cooldown_active"
            stale = [d for d, o in self._open.items() if not o.completed and now - o.started > cap.timeout_seconds + 120]
            for d in stale:
                self._open[d].completed = True                       # an abandoned decision frees its slot; its outcome is "unknown"
            in_flight = sum(1 for o in self._open.values() if o.capability_id == cap.id and not o.completed)
            if in_flight >= cap.max_concurrent:
                return "concurrency_exceeded"
        return None

    def _resource(self, cap: reg.Capability, args: Mapping[str, Any]) -> str | None:
        if cap.side_effect == "none" or cap.resource_kind != "incident":   # reads keep the backend's own 404; only state creation is pre-checked
            return None
        if not self.probe.incident_exists(args["incident_id"]):
            return "target_not_found"
        if cap.id == "investigation.start" and self.probe.investigation_active(args["incident_id"]):
            return "conflicting_investigation"
        return None

    def _evidence_failure(self) -> str | None:
        if not self._events_active():
            return "event_vocabulary_not_ratified"
        try:
            if self.ledger.degraded():
                return "ledger_degraded"
            self.ledger.outbox.counts()
        except StoreError:
            return "outbox_unavailable"
        return None

    # ------------------------------------------------------------------------------------------------ denial
    def _deny(self, principal: Principal, decision_id: str, cid: str, cap: reg.Capability | None, den: reg.Denied | None,
              denied_by: str, reasons: tuple[str, ...], passed: tuple[str, ...], arguments: Any, *, record: bool = True) -> AdmitResult:
        klass = cap.cls.value if cap else (den.cls.value if den else None)
        class_d = klass == "D" or "class_d_prohibited" in reasons
        outcome = "prohibited" if class_d else ("handoff" if klass == "C" else "denied")
        self._note_suspicious(principal.subject, reasons, cid)
        evidence = "not_recorded"
        if record:
            try:
                code = "EV-A06" if class_d else "EV-A02"
                fields = {"capability_id": _code(cid), "capability_class": klass or "unregistered", "principal_ref": principal_ref(principal.subject),
                          "denied_by": _code(denied_by), "reason_codes": [_code(r) for r in reasons][:10],
                          "gates_passed": list(passed), "registry_digest": reg.APPROVED_REGISTRY_DIGEST, "durability": "outbox"}
                self.ledger.outbox.add([outbox_event(LedgerEvent(code, decision_id, None, fields))])
                evidence = "recorded"
            except (StoreError, LedgerEventInvalid):
                evidence = "not_recorded"            # still denied; the caller is told the denial itself was not recorded
        handoff = den.handoff if den and den.cls is reg.AutonomyClass.C else ""
        return AdmitResult(False, decision_id, cid if len(cid) <= 80 else cid[:80], klass, outcome, denied_by, reasons, passed, evidence,
                           handoff=handoff)

    def _note_suspicious(self, subject: str, reasons: Sequence[str], cid: str) -> None:
        if not (set(reasons) & SUSPICIOUS_REASONS):
            return
        with self._lock:
            now = self.clock()
            window = self._suspicious.setdefault(subject, deque())
            window.append(now)
            while window and now - window[0] > ALARM_WINDOW:
                window.popleft()
            if len(window) >= ALARM_THRESHOLD and not (self.security_signals and self.security_signals[-1].get("principal_ref") == principal_ref(subject)
                                                       and now - self.security_signals[-1]["at"] < ALARM_WINDOW):
                signal = {"kind": "repeated_prohibited_capability_attempts", "principal_ref": principal_ref(subject), "count": len(window),
                          "at": now}
                self.security_signals.append(signal)
                logger.warning("security signal: %s (principal %s, %d attempts)", signal["kind"], signal["principal_ref"], signal["count"])

    # ------------------------------------------------------------------------------------------------ completion
    def complete(self, principal: Principal, decision_id: str, *, outcome: str, result_digest: str | None = None, result_bytes: int = 0,
                 duration_ms: int = 0, evidence_refs: Sequence[str] = (), http_status_class: str | None = None) -> CompleteResult:
        with self._lock:
            rec = self._open.get(decision_id) if isinstance(decision_id, str) else None
        try:
            allow_event = self.ledger.outbox.get(rec.admit_event_id) if rec else None
            ordering = "BEFORE_ACTION" if allow_event is not None else ("AFTER_ACTION" if rec else "NOT_OBSERVED")
            cand = Completion(decision_known=rec is not None, admitted_allow=rec is not None, already_completed=bool(rec and rec.completed),
                              same_subject=bool(rec and rec.subject == principal.subject), same_capability=rec is not None,
                              ordering=ordering, outcome_recordable=self._events_active() and not self.ledger.degraded())
            state = asyncio.run(self._completion_graph.ainvoke({"candidate": cand, "passed": []}))
        except Exception as exc:  # noqa: BLE001 - AGT-INV-07
            logger.warning("assistant completion error (%s); not accepted", type(exc).__name__)
            return CompleteResult(False, decision_id if isinstance(decision_id, str) else "", ("governance_error",), None, "not_recorded")
        if state.get("denied_by"):
            terminal = bool(state.get("terminal"))
            if terminal:
                self._enter_terminal(decision_id, state["denied_by"])
            return CompleteResult(False, decision_id, tuple(state.get("reasons") or ()), state["denied_by"], "not_recorded", terminal)
        assert rec is not None
        ok = outcome == "completed"
        code = "EV-A03" if ok else "EV-A04"
        fields = {"capability_id": _code(rec.capability_id), "principal_ref": principal_ref(principal.subject),
                  "outcome_code": _code(outcome, 40), "duration_ms": max(0, int(duration_ms)), "result_bytes": max(0, int(result_bytes)),
                  "evidence_ref_count": len(evidence_refs), "durability": "outbox"}
        if result_digest:
            fields["result_digest"] = _code(result_digest)
        if http_status_class:
            fields["http_status_class"] = _code(http_status_class, 8)
        if evidence_refs:
            fields["evidence_refs"] = [_code(e) for e in list(evidence_refs)[:20]]
        try:
            self.ledger.outbox.add([outbox_event(LedgerEvent(code, decision_id, None, fields, rec.admit_event_id))])
        except (StoreError, LedgerEventInvalid):
            return CompleteResult(False, decision_id, ("outcome_evidence_not_recordable",), "AGT-INV-08", "not_recorded")
        with self._lock:
            rec.completed = True
        status = self._drain_and_status(rec.admit_event_id)
        return CompleteResult(True, decision_id, (), None, status)

    # ------------------------------------------------------------------------------------------------ dispatch authorisation (9.3)
    def enable_dispatch_authorisation(self, signer: Any) -> None:
        """Give this authority the dedicated Ed25519 signer (done once at start-up, only when Ecommerce diagnostics are enabled)."""
        self._ia_signer = signer

    def authorise_dispatch(self, principal: Principal, decision_id: str, route_capability_id: str,
                           arguments: Mapping[str, Any] | None) -> DispatchAuthorisation:
        """Issue ONE signed Invocation Authorisation for an admitted Ecommerce diagnostic, or refuse with a fixed reason.

        Every identity field of the token comes from the stored admission, never from the HTTP request. The check-and-mark is one
        atomic step under the service lock, so of any number of concurrent calls for one decision exactly one can succeed.
        Nothing here changes admission: with the event vocabulary unratified no admission exists, so nothing can be authorised."""
        from app.assistant_gov import invocation_auth as ia

        def no(reason: str) -> DispatchAuthorisation:
            return DispatchAuthorisation(False, reason)

        if self._ia_signer is None:
            return no("authorisation_not_configured")
        with self._lock:
            rec = self._open.get(decision_id) if isinstance(decision_id, str) else None
            if rec is None or rec.arguments is None:
                return no("unknown_decision")
            if rec.completed:
                return no("decision_completed")
            if rec.subject != principal.subject:
                return no("principal_mismatch")
            if not isinstance(route_capability_id, str) or route_capability_id != rec.capability_id:
                return no("capability_mismatch")
            cap = reg.get(rec.capability_id)
            if cap is None:
                return no("capability_not_registered")
            tool = ia.tool_for_capability(cap.id, cap.path)
            if tool is None:
                return no("capability_not_dispatchable")
            try:
                clean = reg.validate_args(cap, arguments)
            except reg.ArgumentError:
                return no("argument_mismatch")
            if reg.argument_digest(clean) != rec.argument_digest or clean != rec.arguments:
                return no("argument_mismatch")
            if rec.registry_digest != reg.APPROVED_REGISTRY_DIGEST or reg.digest() != reg.APPROVED_REGISTRY_DIGEST \
                    or rec.registry_version != reg.REGISTRY_VERSION:
                return no("registry_drift")
            if cap.permission not in principal.permissions:
                return no("permission_not_held")
            if self.clock() > rec.expires_at:
                return no("admission_expired")
            if rec.dispatched:
                return no("already_dispatched")
            now = self._wall_clock()
            try:
                token, payload = self._ia_signer.sign(decision_id=decision_id, capability_id=rec.capability_id, tool=tool,
                                                      arg_digest=rec.argument_digest, registry_version=rec.registry_version,
                                                      registry_digest=rec.registry_digest, principal_ref=rec.principal_reference, now=now)
            except ia.IAError:
                return no("authorisation_unissuable")
            rec.dispatched = True                       # marked in the same critical section as the signing: one decision, one IA
        return DispatchAuthorisation(True, "", token, tool, rec.argument_digest, payload["jti"], payload["exp_ms"])

    def _drain_and_status(self, admit_event_id: str) -> str:
        try:
            self.ledger.drain(limit=50)
        except Exception:  # noqa: BLE001 - the outbox is durable; a delivery problem leaves the evidence pending, never "complete"
            return "pending"
        row = self.ledger.outbox.get(admit_event_id)
        return "complete" if row and row.get("state") == "delivered" and self.ledger.outbox.counts()["pending"] == 0 else "pending"

    def _enter_terminal(self, decision_id: str, invariant: str) -> None:
        """Integrity-critical breach observed by the backend itself: reuse the existing human-authorised terminal state."""
        if self.recorder is None:
            return
        try:
            self.recorder.mark_suspended_locally()
            gate = self.recorder.gate_decision(primitive_name=invariant, decision_id=decision_id, allowed=False,
                                               outcome="invariant_violated", invariant=invariant)
            self.recorder.entry(LedgerEntryType.TERMINAL, decision_id=decision_id, caused_by=gate.entry_id,
                                terminal_state="automation_suspended", invariant=invariant)
        except GovernanceLedgerError:
            logger.error("could not record the terminal state for %s; suspended locally", invariant)
