"""The one API client for the VSL Governed DataOps Platform (Phase 7.8).

It speaks only to the authenticated ``/api/v1`` surface over HTTP, through the shared :class:`dashboard.http_core.HttpCore`:
allow-listed path prefixes, allow-listed methods, no redirects, no retries, token never logged or displayed.

**What it can change.** Four state-changing calls, all of them existing, governed, authenticated endpoints:

* ``POST /approvals/{id}/decision`` - a human approve or reject (milestone 7.2);
* ``POST /approvals/{id}/cancel``   - withdraw a v2 request before any execution claim;
* ``POST /operations/{id}/cancel``  - withdraw an operation before any execution claim;
* ``POST /incidents/{id}/investigations`` - start the existing READ-ONLY investigation agent (permission
  ``investigation:run``, answers 202 and runs in the background). It runs diagnostics only; it proposes and executes
  nothing. Sent with its OWN token (``investigate_token``, role ``investigation_runner``: ``investigation:run`` and
  nothing else), never the viewer token. If that token is not configured the call FAILS CLOSED: nothing is sent and
  there is no fallback to the viewer token. A token without the permission is refused by the server (403). Polling the
  investigation afterwards is a GET and uses the viewer token.

The first three are sent with the operator's OWN token so the server applies the permission check.

**What it cannot do.** There is no execution call, because the backend deliberately exposes no HTTP route that starts
execution: approved operations are driven by the Gateway worker (Phase 6 document 5 §6 X1). There is no proposal call
either, because ``operation:propose`` is held by no role until the owner decides OD6-03/OD6-04. ``PROPOSE_PATH`` and
``_EXECUTION_PATHS`` below exist only so the test suite can assert that this client refuses them.
"""

from __future__ import annotations

import uuid
import httpx

from app.assistant_gov import registry as _registry
from dashboard.http_core import HttpCore, Problem, Result, seg

# ``Problem.code`` when start_investigation is called without a configured investigation token (fail closed).
INVESTIGATE_TOKEN_MISSING = "investigation_token_not_configured"

# Every prefix the platform reads. ``/operations`` also carries the two cancel routes; nothing here starts execution.
PREFIXES = ("/health", "/ready", "/dashboard", "/incidents", "/investigations", "/recoveries", "/approvals",
            "/operations", "/ledger", "/simulator", "/demo", "/reviews", "/databases")
METHODS = ("GET", "POST")

# Guard rails the tests assert against (see tests/test_p7_8_frontend.py).
PROPOSE_PATH = "/operations"
_EXECUTION_PATHS = ("/operations/run", "/operations/execute")


def new_idempotency_key() -> str:
    """A fresh key for one confirmed action. The API requires 16-64 of [A-Za-z0-9_-]; a uuid4 hex is 32."""
    return uuid.uuid4().hex


class PlatformClient:
    IS_PLATFORM_CLIENT = True   # a class attribute (not an instance lookup), so duck-typed fakes are never mistaken for it

    def __init__(self, base_url: str, token: str | None, *, http: httpx.Client | None = None, timeout: float = 10.0,
                 investigate_token: str | None = None) -> None:
        self._core = HttpCore(base_url, token, prefixes=PREFIXES, methods=METHODS, http=http, timeout=timeout)
        self._investigate_token = investigate_token or None  # private; used only by start_investigation
        # Phase 8.5-8.6: a second core that can reach ONLY the governance routes, sharing the same tokens and HTTP client.
        self._gov_core = HttpCore(base_url, token, prefixes=("/assistant/invocations",), methods=("POST",), http=self._core._http,
                                  timeout=timeout)
        # Phase 10.1: a third core that can reach ONLY the central assistant service's conversation routes (the server owns the intelligence).
        self._conv_core = HttpCore(base_url, token, prefixes=("/assistant/conversations",), methods=("GET", "POST", "DELETE"),
                                   http=self._core._http, timeout=max(timeout, 45.0))
        self.base_url = self._core.base_url

    def __repr__(self) -> str:  # never includes a token
        return f"PlatformClient({self._core!r}, investigate_token={'set' if self._investigate_token else 'unset'})"

    @property
    def has_token(self) -> bool:
        return self._core.has_token

    @property
    def has_investigate_token(self) -> bool:
        return bool(self._investigate_token)

    # ------------------------------------------------------------------ governed dispatch (Phase 8.5-8.6)
    def invoke(self, capability: "_registry.Capability", args: dict) -> Result:
        """Perform ONE registered, enabled Class A capability. Only :class:`dashboard.assistant.dispatcher.GovernedDispatcher` calls this,
        after the registry, schema and the backend's governance admission all passed. The method, path and query come from the
        REGISTRY (never from a caller or a model); the identity is the one the capability names, and there is no fallback to another."""
        if _registry.get(capability.id) is not capability or capability.cls is not _registry.AutonomyClass.A or not capability.enabled:
            raise ValueError("not an executable registered capability")
        method, path, query = _registry.build_request(capability, args)
        token = None
        if capability.token_role == "investigation":
            if not self._investigate_token:
                return Result(problem=Problem(kind="not_configured", code=INVESTIGATE_TOKEN_MISSING,
                                              message="No investigation token is configured for this interface, so nothing was sent."))
            token = self._investigate_token
        return self._core.request(method, path, params=query, token=token, timeout=capability.timeout_seconds)

    def _gov_token(self, role: str) -> tuple[str | None, Result | None]:
        if role == "investigation":
            if not self._investigate_token:
                return None, Result(problem=Problem(kind="not_configured", code=INVESTIGATE_TOKEN_MISSING,
                                                    message="No investigation token is configured."))
            return self._investigate_token, None
        return None, None

    def governance_admit(self, body: dict, *, role: str) -> Result:
        """Ask the backend to admit one invocation, with the SAME identity the capability will use (so the backend judges that identity)."""
        token, failure = self._gov_token(role)
        return failure or self._gov_core.request("POST", "/assistant/invocations/admit", json=body, token=token)

    def governance_complete(self, decision_id: str, body: dict, *, role: str) -> Result:
        token, failure = self._gov_token(role)
        return failure or self._gov_core.request("POST", f"/assistant/invocations/{seg(decision_id)}/complete", json=body, token=token)

    # ------------------------------------------------------------------ the central assistant service (Phase 10.1)
    def assistant_new_conversation(self) -> Result:
        return self._conv_core.request("POST", "/assistant/conversations", json={})

    def assistant_send_message(self, conversation_id: str, content: str, *, idempotency_key: str) -> Result:
        """One message to the server-side assistant. The server answers from backend data; nothing is executed by this call."""
        return self._conv_core.request("POST", f"/assistant/conversations/{seg(conversation_id)}/messages", json={"content": content},
                                       headers={"Idempotency-Key": idempotency_key})

    def assistant_draft_decision(self, conversation_id: str, message_id: str, action: str) -> Result:
        """Confirm or discard an incident DRAFT the assistant showed. The server reads the draft from its own stored message."""
        return self._conv_core.request("POST", f"/assistant/conversations/{seg(conversation_id)}/messages/{seg(message_id)}/draft", json={"action": action})

    def assistant_history(self, conversation_id: str, *, limit: int = 50, offset: int = 0) -> Result:
        return self._conv_core.get(f"/assistant/conversations/{seg(conversation_id)}", limit=limit, offset=offset)

    def assistant_clear(self, conversation_id: str) -> Result:
        return self._conv_core.request("DELETE", f"/assistant/conversations/{seg(conversation_id)}")

    # ------------------------------------------------------------------ platform health
    def health(self) -> Result:
        return self._core.get("/health")

    def ready(self) -> Result:
        return self._core.get("/ready")

    def dashboard_summary(self) -> Result:
        return self._core.get("/dashboard/summary")

    def governance_status(self) -> Result:
        """Ledger mode, chain verification, outbox depth, writer/verifier readiness, policy set (milestone 7.7)."""
        return self._core.get("/ledger/governance-status")

    # ------------------------------------------------------------------ operations (7.4 / 7.5)
    def operations(self, *, state: str | None = None, incident_id: str | None = None, limit: int = 50,
                   offset: int = 0) -> Result:
        return self._core.get("/operations", state=state, incident_id=incident_id, limit=limit, offset=offset)

    def operation(self, operation_id: str) -> Result:
        return self._core.get(f"/operations/{seg(operation_id)}")

    def operation_approval(self, operation_id: str) -> Result:
        return self._core.get(f"/operations/{seg(operation_id)}/approval")

    def operation_evidence(self, operation_id: str) -> Result:
        """The correlated ledger trail and honest audit status of one operation (milestone 7.7)."""
        return self._core.get(f"/operations/{seg(operation_id)}/evidence")

    def recovery_operation_view(self, recovery_id: str) -> Result:
        return self._core.get(f"/operations/recoveries/{seg(recovery_id)}")

    # ------------------------------------------------------------------ approvals (7.2)
    def approvals(self, *, status: str | None = None, kind: str | None = None, limit: int = 50, offset: int = 0) -> Result:
        return self._core.get("/approvals", status=status, kind=kind, limit=limit, offset=offset)

    def approval(self, request_id: str) -> Result:
        return self._core.get(f"/approvals/{seg(request_id)}")

    # ------------------------------------------------------------------ ledger (7.7)
    def ledger_summary(self) -> Result:
        return self._core.get("/ledger/summary")

    def ledger_events(self, *, limit: int = 50, offset: int = 0, order: str = "desc", entry_type: str | None = None,
                      decision_id: str | None = None, outcome: str | None = None, q: str | None = None) -> Result:
        return self._core.get("/ledger/events", limit=limit, offset=offset, order=order, entry_type=entry_type,
                              decision_id=decision_id, outcome=outcome, q=q)

    def ledger_event(self, entry_id: str) -> Result:
        return self._core.get(f"/ledger/events/{seg(entry_id)}")

    def ledger_integrity(self) -> Result:
        return self._core.get("/ledger/integrity")

    def ledger_audit(self) -> Result:
        return self._core.get("/ledger/audit")

    def ledger_trace(self, *, decision_id: str | None = None, entry_id: str | None = None) -> Result:
        return self._core.get("/ledger/trace", decision_id=decision_id, entry_id=entry_id)

    # ------------------------------------------------------------------ incidents, investigations, recoveries
    def incidents(self, *, limit: int = 50, offset: int = 0) -> Result:
        return self._core.get("/incidents", limit=limit, offset=offset)

    def incident(self, incident_id: str) -> Result:
        return self._core.get(f"/incidents/{seg(incident_id)}")

    def investigations(self, incident_id: str) -> Result:
        return self._core.get(f"/incidents/{seg(incident_id)}/investigations")

    def investigation(self, investigation_id: str) -> Result:
        return self._core.get(f"/investigations/{seg(investigation_id)}")

    def incident_status(self, incident_id: str) -> Result:
        return self._core.get(f"/incidents/{seg(incident_id)}/status")

    def incident_report(self, incident_id: str) -> Result:
        return self._core.get(f"/incidents/{seg(incident_id)}/report")

    def remediation_findings(self, incident_id: str) -> Result:
        """Read-only: the structured findings the backend derives from this incident's latest completed investigation. It
        proposes, submits and records nothing; the human-triggered submit path is a separate client."""
        return self._core.get(f"/incidents/{seg(incident_id)}/remediation-findings")

    def start_investigation(self, incident_id: str, *, idempotency_key: str | None = None) -> Result:
        """Ask the backend to run the read-only investigation agent for one incident (202, background). Sent once and
        never retried: a 409 ``investigation_in_progress`` or a timeout is reported, not repeated. Uses only the
        investigation token; with none configured nothing is sent (never a fallback to the viewer token)."""
        if not self._investigate_token:
            return Result(problem=Problem(kind="not_configured", code=INVESTIGATE_TOKEN_MISSING,
                                          message="No investigation token is configured for this interface, so nothing was sent."))
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return self._core.request("POST", f"/incidents/{seg(incident_id)}/investigations", headers=headers,
                                  token=self._investigate_token)

    def recoveries(self, *, limit: int = 50, offset: int = 0) -> Result:
        return self._core.get("/recoveries", limit=limit, offset=offset)

    def recovery_governance(self, recovery_id: str) -> Result:
        return self._core.get(f"/recoveries/{seg(recovery_id)}/governance")

    # ------------------------------------------------------------------ simulator and data sources
    def pipelines(self) -> Result:
        return self._core.get("/simulator/pipelines")

    def runs(self, *, pipeline_id: str | None = None, status: str | None = None, limit: int = 50) -> Result:
        return self._core.get("/simulator/runs", pipeline_id=pipeline_id, status=status, limit=limit)

    def databases(self) -> Result:
        return self._core.get("/databases")

    def database_tables(self, key: str) -> Result:
        return self._core.get(f"/databases/{seg(key)}/tables")

    def database_table(self, key: str, schema: str, table: str) -> Result:
        return self._core.get(f"/databases/{seg(key)}/tables/{seg(schema)}/{seg(table)}")

    def reviews_summary(self) -> Result:
        return self._core.get("/reviews/summary")

    # ------------------------------------------------------------------ the four governed, state-changing relays
    def decide(self, request_id: str, decision: str, reason: str, *, token: str, idempotency_key: str) -> Result:
        """Relay one human decision. The body can only say approve or reject; the server authenticates the approver's own
        token, applies the per-action permission and separation of duties, and decides. Sent once, never retried."""
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be approve or reject")
        return self._core.request("POST", f"/approvals/{seg(request_id)}/decision",
                                  json={"decision": decision, "reason": reason}, token=token,
                                  headers={"Idempotency-Key": idempotency_key})

    def cancel_approval(self, request_id: str, reason: str, *, token: str, idempotency_key: str) -> Result:
        return self._core.request("POST", f"/approvals/{seg(request_id)}/cancel", json={"reason": reason}, token=token,
                                  headers={"Idempotency-Key": idempotency_key})

    def cancel_operation(self, operation_id: str, reason: str, *, token: str, idempotency_key: str) -> Result:
        return self._core.request("POST", f"/operations/{seg(operation_id)}/cancel", json={"reason": reason}, token=token,
                                  headers={"Idempotency-Key": idempotency_key})


def from_environment(http: httpx.Client | None = None) -> PlatformClient:
    from dashboard import config

    return PlatformClient(config.api_base_url(), config.platform_token(), http=http, timeout=config.request_timeout(),
                          investigate_token=config.platform_investigate_token())

