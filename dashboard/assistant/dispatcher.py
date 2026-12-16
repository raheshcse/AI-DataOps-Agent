"""The governed dispatcher (Phase 8.5-8.6): the ONE application path from an assistant request to a backend capability.

Order (assessment section 4.2 / 6.3). For every invocation:

 1. look the capability id up in the code-defined registry (unknown, Class C and Class D have no route metadata at all);
 2. validate the arguments strictly (unknown fields refused, identifiers full-matched);
 3. ask the BACKEND to admit it (``POST /assistant/invocations/admit``, with the identity the capability will use): the backend
    checks the caller's own permission, evaluates the AGT PreNodes and Invariants through VSL, enforces budgets, and durably
    records the decision (transactional outbox) BEFORE answering;
 4. only if the backend admitted AND the local checks agree: perform the registry-built request with that identity;
 5. validate and bound the result (shape, size) and mark whether it may go to a model (data-handling);
 6. report the outcome (``.../complete``), where the continuity Invariants run again.

Every failure along the way is a refusal, never a dispatch. If the backend cannot be asked or cannot record, nothing is dispatched
(fail closed). A 401/403 from the backend is final: no other credential is tried. The dispatcher is the only module that touches the
platform client for an assistant request; a static test enforces that.

The model never reaches this class: the deterministic router and handlers choose a capability id and arguments from the user's
literal request and the backend's own listings.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from app.assistant_gov import registry as reg
from dashboard.http_core import Problem, Result

GOVERNANCE_UNAVAILABLE = "governance_unavailable"
HANDOFF_TEXT = {reg.AutonomyClass.C: "This needs the existing human approval workflow. I can explain it or help you prepare it, but I cannot submit it."}


@dataclass(frozen=True)
class Dispatch:
    result: Result
    capability_id: str
    allowed: bool
    outcome: str                              # completed | denied | handoff | prohibited | failed
    decision_id: str | None = None
    reasons: tuple[str, ...] = ()
    denied_by: str | None = None
    handoff: str = ""
    evidence: str = "unknown"
    model_safe: bool = False


def _refuse(capability_id: str, message: str, code: str, *, kind: str = "forbidden") -> Result:
    return Result(problem=Problem(kind=kind, code=code, message=message))


class GovernedDispatcher:
    def __init__(self, platform: Any, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._platform = platform
        self._clock = clock

    # ----------------------------------------------------------------------------------------------------
    def invoke(self, capability_id: str, arguments: Mapping[str, Any] | None = None) -> Dispatch:
        cid = capability_id if isinstance(capability_id, str) and len(capability_id) <= 64 else ""
        cap = reg.get(cid)
        den = reg.denied(cid)
        # --- local, deterministic pre-checks. A local refusal is still SENT to admit so the denial is recorded server-side.
        local_reasons: list[str] = []
        args: dict[str, Any] = {}
        if cap is None:
            local_reasons.append("capability_not_registered" if den is None else ("class_c_handoff_only" if den.cls is reg.AutonomyClass.C else "class_d_prohibited"))
        else:
            try:
                args = reg.validate_args(cap, arguments)
            except reg.ArgumentError as exc:
                local_reasons.append(exc.code)
            if cap.cls is not reg.AutonomyClass.A or not cap.enabled or not reg.classification_ok(cap):
                local_reasons.append("class_b_disabled" if cap.cls is reg.AutonomyClass.B else "not_executable")
            if reg.digest() != reg.APPROVED_REGISTRY_DIGEST:
                local_reasons.append("registry_digest_mismatch")
        role = cap.token_role if cap else "viewer"
        admission = self._platform.governance_admit(
            {"capability_id": cid or "invalid", "arguments": dict(arguments) if isinstance(arguments, Mapping) else {},
             "registry_digest": reg.APPROVED_REGISTRY_DIGEST}, role=role)
        if (not admission.ok and admission.problem is not None and admission.problem.kind == "not_configured"):
            # the named identity is not configured: nothing was sent anywhere (no fallback to another token); keep the specific reason
            return Dispatch(admission, cid, False, "denied", None, (str(admission.problem.code or "not_configured")[:60],), None,
                            evidence="not_recorded")
        if not admission.ok or not isinstance(admission.data, dict) or "allowed" not in admission.data:
            reason = (admission.problem.code if admission.problem and admission.problem.code else GOVERNANCE_UNAVAILABLE)
            return Dispatch(_refuse(cid, "Governance could not be consulted, so nothing was run.", GOVERNANCE_UNAVAILABLE, kind="unavailable"),
                            cid, False, "denied", None, (GOVERNANCE_UNAVAILABLE, str(reason)[:60]), None, evidence="not_recorded")
        a = admission.data
        decision_id = str(a.get("decision_id") or "") or None
        reasons = tuple(str(x) for x in (a.get("reasons") or ())) or tuple(local_reasons)
        if a.get("allowed") and (local_reasons or cap is None) and decision_id:
            # the backend admitted it but this side disagrees (version skew): close the decision so its slot and evidence are released
            self._platform.governance_complete(decision_id, {"outcome": "failed"}, role=role)
        if not a.get("allowed") or local_reasons or cap is None:
            outcome = str(a.get("outcome") or "denied")
            if outcome not in ("denied", "handoff", "prohibited"):
                outcome = "denied"
            handoff = str(a.get("handoff") or "")
            msg = {"handoff": handoff or HANDOFF_TEXT[reg.AutonomyClass.C], "prohibited": "That capability is not available to the assistant.",
                   "denied": "Governance did not admit that request, so nothing was run."}[outcome]
            if "permission_missing" in reasons:
                msg = ("Permission refused by the backend: this identity does not hold the permission that capability needs, so nothing was run.")
            return Dispatch(_refuse(cid, msg, (reasons[0] if reasons else "denied")[:80]), cid, False, outcome, decision_id,
                            reasons or ("denied",), a.get("denied_by"), handoff, str(a.get("evidence") or "unknown"))
        # --- admitted by the backend and agreed locally: perform exactly the registered request, with the named identity
        started = self._clock()
        try:
            result = self._platform.invoke(cap, args)
        except Exception as exc:  # noqa: BLE001 - a client error is a failed invocation, recorded as such
            result = _refuse(cid, "The request could not be performed.", type(exc).__name__[:40], kind="client_error")
        duration = int((self._clock() - started) * 1000)
        data_ok = True
        digest = None
        size = 0
        if result.ok:
            bounded, error = reg.bound_result(cap, result.data)
            if error:
                result, data_ok = _refuse(cid, "The backend's answer was larger or different than the registry allows, so it is not used.", error,
                                          kind="bad_response"), False
            else:
                import json as _json
                text = _json.dumps(bounded, default=str, sort_keys=True)
                size, digest = len(text), reg.argument_digest({"r": text})
        outcome = "completed" if result.ok and data_ok else ("timeout" if (result.problem and result.problem.kind == "timeout")
                                                              else "rejected_by_backend" if (result.problem and result.problem.kind in ("forbidden", "unauthenticated", "not_found", "validation", "client_error") and result.problem.status)
                                                              else "failed")
        status_class = f"{int(result.problem.status) // 100}xx" if (result.problem and result.problem.status) else ("2xx" if result.ok else None)
        done = self._platform.governance_complete(
            decision_id,
            {"outcome": outcome, "result_digest": digest, "result_bytes": size, "duration_ms": duration, "evidence_refs": [],
             **({"http_status_class": status_class} if status_class else {})}, role=role) if decision_id else None
        evidence = "unknown"
        if done is not None and done.ok and isinstance(done.data, dict):
            evidence = str(done.data.get("evidence_status") or "unknown")
            if not done.data.get("accepted"):
                evidence = "not_recorded"
        return Dispatch(result, cid, True, "completed" if outcome == "completed" else "failed", decision_id, (), None, "", evidence,
                        model_safe=bool(cap.llm_permitted and result.ok and data_ok))


def governed_client(client: Any) -> Any:
    """Wrap a platform client for the assistant. Anything that is not a platform client (the test fakes) is returned unchanged; a
    platform client is NEVER handed to the engine raw."""
    return GovernedClient(GovernedDispatcher(client)) if getattr(type(client), "IS_PLATFORM_CLIENT", False) else client


class GovernedClient:
    """The ONLY client object the assistant engine receives. Same method names as the Phase 7.8 reads, each one a registered
    capability routed through :class:`GovernedDispatcher`. It has no method for any other capability and no attribute that exposes
    the platform client. ``calls`` records what happened for the reply's "tools used" panel."""

    def __init__(self, dispatcher: GovernedDispatcher) -> None:
        self._d = dispatcher
        self.dispatches: list[Dispatch] = []

    def _go(self, capability_id: str, **args: Any) -> Result:
        d = self._d.invoke(capability_id, {k: v for k, v in args.items() if v is not None})
        self.dispatches.append(d)
        return d.result

    def pipelines(self) -> Result: return self._go("pipeline.list")
    def runs(self, *, pipeline_id=None, status=None, limit=50) -> Result: return self._go("pipeline.runs.read", pipeline_id=pipeline_id, status=status, limit=limit)
    def dashboard_summary(self) -> Result: return self._go("quality.summary.read")
    def incidents(self, *, limit=50, offset=0) -> Result: return self._go("incident.list", limit=limit, offset=offset)
    def incident(self, incident_id: str) -> Result: return self._go("incident.read", incident_id=incident_id)
    def incident_status(self, incident_id: str) -> Result: return self._go("incident.status.read", incident_id=incident_id)
    def incident_report(self, incident_id: str) -> Result: return self._go("investigation.report.read", incident_id=incident_id)
    def investigation(self, investigation_id: str) -> Result: return self._go("investigation.status.read", investigation_id=investigation_id)
    def start_investigation(self, incident_id: str, **_: Any) -> Result: return self._go("investigation.start", incident_id=incident_id)
    def operations(self, *, state=None, limit=50, **_: Any) -> Result: return self._go("operation.list", state=state, limit=limit)
    def operation(self, operation_id: str) -> Result: return self._go("operation.status.read", operation_id=operation_id)
    def operation_evidence(self, operation_id: str) -> Result: return self._go("ledger.evidence.read", operation_id=operation_id)
    def approvals(self, *, status=None, limit=50, **_: Any) -> Result: return self._go("approval.list", status=status, limit=limit)
    def approval(self, request_id: str) -> Result: return self._go("approval.status.read", request_id=request_id)
    def governance_status(self) -> Result: return self._go("governance.health.read")
    def ledger_summary(self) -> Result: return self._go("ledger.summary.read")
    def databases(self) -> Result: return self._go("database.list")
    def database_tables(self, key: str) -> Result: return self._go("database.metadata.read", database_key=key)
