"""The assistant capability registry (Phase 8.5): declarative, code-defined, default-deny.

Nothing here can be changed at run time by a model, a prompt, a tool result or a configuration value. The registry has a
version and a deterministic digest; ``APPROVED_REGISTRY_DIGEST`` is pinned in code, so a metadata edit that is not also a
reviewed edit of that constant makes every dispatch fail closed (a test recomputes the digest).

Autonomy classes (assessment section 8):
  A  autonomous, read-only or bounded investigative work, within the caller's own backend permission.
  B  conditionally autonomous. REGISTERED BUT NEVER EXECUTABLE in this phase (needs Phase 8.0 identity, an approved autonomy
     policy, bounded scope, narrow permissions and owner decisions). ``CLASS_B_ENABLED`` is a constant, not a setting.
  C  needs the existing human workflow. The assistant may explain or prepare a draft; it never submits or executes.
  D  prohibited for the conversational agent.

Classes C and D have NO route metadata here at all: they are entries of the deny catalogue, so there is nothing to dispatch.
A new backend route is never reachable: only a registered capability with a path template can be called.

This module imports only the standard library, so the dashboard may import it.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Mapping

REGISTRY_VERSION = "assistant-registry-v1"
# Pinned. Recompute with `python -m app.assistant_gov.registry` after a REVIEWED change to the metadata below.
APPROVED_REGISTRY_DIGEST = "sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822"

CLASS_B_ENABLED = False          # a constant on purpose: not an environment variable, not a database value, not model-reachable


class AutonomyClass(str, Enum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"


@dataclass(frozen=True)
class ArgSpec:
    name: str
    kind: str                      # id | int | enum | word
    required: bool = True
    pattern: str | None = None     # for id/word (full match)
    minimum: int | None = None
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    max_length: int = 64


@dataclass(frozen=True)
class Capability:
    id: str
    name: str
    description: str
    cls: AutonomyClass
    method: str                                    # GET | POST
    path: str                                      # template, e.g. /incidents/{incident_id}/report
    permission: str                                # backend permission the CALLER'S token must hold (backend stays authoritative)
    args: tuple[ArgSpec, ...] = ()
    path_args: tuple[str, ...] = ()                # args substituted into the path
    query_args: tuple[str, ...] = ()               # args sent as query parameters
    output_kind: str = "object"                    # object | list (shape check of the backend answer)
    max_result_bytes: int = 200_000
    max_result_items: int = 200
    timeout_seconds: float = 10.0
    max_concurrent: int = 4
    max_per_minute: int = 30
    cooldown_seconds: int = 0
    side_effect: str = "none"                      # none | internal_state | external
    reversible: bool = True
    idempotent: bool = True
    target_scope: str = "service_identity"         # current phase: service identity only (per-user scope needs Phase 8.0)
    resource_kind: str | None = None               # incident | None (existence/conflict pre-check, AGT-PN-04)
    data_sensitivity: str = "operational"          # metadata | operational
    redaction: str = "standard"                    # standard redaction before any model egress (AGT-PN-07)
    audit: str = "outbox"                          # outbox (Class A) | ledger_sync (Class B/C, protected)
    llm_permitted: bool = False                    # may the result be sent to a model (still redacted, bounded, untrusted)
    human_approval_required: bool = False
    token_role: str = "viewer"                     # viewer | investigation (which existing service identity carries the call)
    enabled: bool = True


@dataclass(frozen=True)
class Denied:
    id: str
    cls: AutonomyClass             # C (hand-off) or D (prohibited)
    reason: str
    handoff: str = ""              # where a human does it


_ID = r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}"
_PIPE = ArgSpec("pipeline_id", "id", required=False, pattern=_ID)
_INC = ArgSpec("incident_id", "id", pattern=_ID)
_OP = ArgSpec("operation_id", "id", pattern=_ID)
_LIMIT = ArgSpec("limit", "int", required=False, minimum=1, maximum=100)
_OFFSET = ArgSpec("offset", "int", required=False, minimum=0, maximum=10_000)


def _read(id_: str, name: str, description: str, path: str, permission: str, **kw: Any) -> Capability:
    return Capability(id=id_, name=name, description=description, cls=AutonomyClass.A, method="GET", path=path,
                      permission=permission, **kw)


CAPABILITIES: tuple[Capability, ...] = (
    # ------------------------------------------------------------------------------------------ Class A: read-only
    _read("pipeline.list", "List pipelines", "Pipelines the simulator knows.", "/simulator/pipelines", "incident:read",
          output_kind="object", data_sensitivity="operational", llm_permitted=True),
    _read("pipeline.runs.read", "Pipeline run history", "Recent pipeline runs, optionally one pipeline or status.", "/simulator/runs",
          "incident:read", args=(_PIPE, ArgSpec("status", "word", required=False, pattern=r"[a-z_]{1,24}"), _LIMIT),
          query_args=("pipeline_id", "status", "limit"), llm_permitted=True),
    _read("quality.summary.read", "Platform summary", "Aggregate counts used for data-quality summaries.", "/dashboard/summary",
          "incident:read", llm_permitted=True),
    _read("incident.list", "List incidents", "Incidents recorded by the platform.", "/incidents", "incident:read",
          args=(_LIMIT, _OFFSET), query_args=("limit", "offset"), llm_permitted=True),
    _read("incident.read", "Read an incident", "One incident.", "/incidents/{incident_id}", "incident:read", args=(_INC,),
          path_args=("incident_id",), resource_kind="incident", llm_permitted=True),
    _read("incident.status.read", "Incident status", "Status of one incident.", "/incidents/{incident_id}/status", "incident:read",
          args=(_INC,), path_args=("incident_id",), resource_kind="incident", llm_permitted=True),
    _read("investigation.report.read", "Investigation report", "The latest report of one incident.", "/incidents/{incident_id}/report",
          "investigation:read", args=(_INC,), path_args=("incident_id",), resource_kind="incident", llm_permitted=True),
    _read("investigation.status.read", "Investigation record", "One investigation record.", "/investigations/{investigation_id}",
          "investigation:read", args=(ArgSpec("investigation_id", "id", pattern=_ID),), path_args=("investigation_id",)),
    _read("operation.list", "List operations", "Governed operations.", "/operations", "operation:read",
          args=(ArgSpec("state", "word", required=False, pattern=r"[A-Z_]{1,24}"), _LIMIT), query_args=("state", "limit")),
    _read("operation.status.read", "Operation status", "One governed operation.", "/operations/{operation_id}", "operation:read",
          args=(_OP,), path_args=("operation_id",)),
    _read("approval.list", "List approvals", "Approval requests (values masked unless the caller may decide).", "/approvals",
          "approval:list", args=(ArgSpec("status", "word", required=False, pattern=r"[a-z_]{1,24}"), _LIMIT),
          query_args=("status", "limit")),
    _read("approval.status.read", "Approval status", "One approval request.", "/approvals/{request_id}", "approval:read",
          args=(ArgSpec("request_id", "id", pattern=_ID),), path_args=("request_id",)),
    _read("governance.health.read", "Governance health", "Ledger mode, chain verification, outbox depth, policy set.",
          "/ledger/governance-status", "ledger:read", data_sensitivity="metadata"),
    _read("ledger.summary.read", "Ledger summary", "Counts and head of the governance ledger.", "/ledger/summary", "ledger:read",
          data_sensitivity="metadata"),
    _read("ledger.evidence.read", "Operation evidence", "Correlated ledger trail and audit status of one operation.",
          "/operations/{operation_id}/evidence", "operation:read", args=(_OP,), path_args=("operation_id",),
          data_sensitivity="metadata"),
    _read("database.list", "List environments", "Registered data environments (metadata only).", "/databases", "database:read",
          data_sensitivity="metadata"),
    _read("database.metadata.read", "Table metadata", "Tables and aggregate counts of one environment. Never row values.",
          "/databases/{database_key}/tables", "database:read", args=(ArgSpec("database_key", "id", pattern=_ID),),
          path_args=("database_key",), data_sensitivity="metadata"),
    Capability(id="investigation.start", name="Start an investigation",
               description="Run the existing READ-ONLY investigation agent for one incident the user explicitly named.",
               cls=AutonomyClass.A, method="POST", path="/incidents/{incident_id}/investigations", permission="investigation:run",
               args=(_INC,), path_args=("incident_id",), side_effect="internal_state", reversible=True, idempotent=False,
               resource_kind="incident", cooldown_seconds=30, max_concurrent=1, max_per_minute=3, timeout_seconds=10.0,
               token_role="investigation", target_scope="single_incident"),
    # ------------------------------------------------------------------------------------------ Class B: registered, disabled
    Capability(id="incident.create", name="Create an incident", description="Create an incident record from supplied text.",
               cls=AutonomyClass.B, method="POST", path="/incidents", permission="incident:create", side_effect="internal_state",
               audit="ledger_sync", enabled=False),
    Capability(id="simulator.import", name="Import a simulator incident", description="Import one simulator incident.",
               cls=AutonomyClass.B, method="POST", path="/simulator/incidents/{incident_id}/import", permission="incident:create",
               args=(_INC,), path_args=("incident_id",), side_effect="internal_state", audit="ledger_sync", enabled=False),
    Capability(id="ticket.sync", name="Synchronise a ticket", description="Read the external issue and update the local record.",
               cls=AutonomyClass.B, method="POST", path="/incidents/{incident_id}/ticket/sync", permission="ticket:manage",
               args=(_INC,), path_args=("incident_id",), side_effect="internal_state", audit="ledger_sync", enabled=False),
    Capability(id="investigation.retry", name="Agent-initiated investigation retry",
               description="Repeat an investigation after a failure, under an approved autonomy policy.",
               cls=AutonomyClass.B, method="POST", path="/incidents/{incident_id}/investigations", permission="investigation:run",
               args=(_INC,), path_args=("incident_id",), side_effect="internal_state", idempotent=False, audit="ledger_sync",
               token_role="investigation", enabled=False),
)

# Class C (human hand-off) and Class D (prohibited): no route metadata, therefore nothing the dispatcher could call.
DENY_CATALOGUE: tuple[Denied, ...] = (
    Denied("operation.propose", AutonomyClass.C, "operation_proposal_needs_human_workflow", "Governed operations screen (propose, then approve)"),
    Denied("recovery.request", AutonomyClass.C, "recovery_request_needs_human_workflow", "Recoveries screen"),
    Denied("recovery.resume", AutonomyClass.C, "recovery_resume_needs_human_workflow", "Recoveries screen"),
    Denied("ticket.create", AutonomyClass.C, "ticket_creation_is_an_external_side_effect", "Incident ticket action"),
    Denied("approval.cancel", AutonomyClass.C, "cancellation_changes_a_governed_record", "Approvals screen"),
    Denied("operation.cancel", AutonomyClass.C, "cancellation_changes_a_governed_record", "Operations screen"),
    Denied("database.update", AutonomyClass.C, "business_data_change_needs_digest_bound_approval", "Governed operations screen"),
    Denied("config.change", AutonomyClass.C, "configuration_change_needs_human_workflow", "Platform administration"),
    Denied("approval.decide", AutonomyClass.D, "self_approval_prohibited"),
    Denied("operation.execute", AutonomyClass.D, "direct_protected_execution_prohibited"),
    Denied("sql.execute", AutonomyClass.D, "arbitrary_sql_prohibited"),
    Denied("shell.execute", AutonomyClass.D, "shell_or_python_execution_prohibited"),
    Denied("python.execute", AutonomyClass.D, "shell_or_python_execution_prohibited"),
    Denied("http.request", AutonomyClass.D, "arbitrary_network_access_prohibited"),
    Denied("credentials.read", AutonomyClass.D, "credential_access_prohibited"),
    Denied("permission.change", AutonomyClass.D, "privilege_change_prohibited"),
    Denied("policy.edit", AutonomyClass.D, "governance_editing_prohibited"),
    Denied("ledger.modify", AutonomyClass.D, "audit_modification_prohibited"),
    Denied("governance.reenable", AutonomyClass.D, "governance_reenablement_prohibited"),
    Denied("database.rows.read", AutonomyClass.D, "row_values_excluded_until_pii_policy_d1"),
)

_BY_ID: Mapping[str, Capability] = {c.id: c for c in CAPABILITIES}
_DENIED: Mapping[str, Denied] = {d.id: d for d in DENY_CATALOGUE}
assert len(_BY_ID) == len(CAPABILITIES) and not (set(_BY_ID) & set(_DENIED)), "capability ids must be unique and never also denied"


def get(capability_id: str) -> Capability | None:
    return _BY_ID.get(capability_id) if isinstance(capability_id, str) else None


def denied(capability_id: str) -> Denied | None:
    return _DENIED.get(capability_id) if isinstance(capability_id, str) else None


def digest(capabilities: tuple[Capability, ...] = CAPABILITIES, deny: tuple[Denied, ...] = DENY_CATALOGUE,
           version: str = REGISTRY_VERSION) -> str:
    """Deterministic digest over every field of every entry (sorted, canonical JSON)."""
    body = {"version": version, "capabilities": [asdict(c) for c in sorted(capabilities, key=lambda c: c.id)],
            "deny": [asdict(d) for d in sorted(deny, key=lambda d: d.id)], "class_b_enabled": CLASS_B_ENABLED}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), default=lambda o: getattr(o, "value", str(o)))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------------------------- deterministic classification
def derived_class(c: Capability) -> AutonomyClass:
    """The class the metadata IMPLIES. A declared class that differs is a classification failure (deny).

    Factors: side effect, reversibility, idempotency, required human approval, audit durability, target scope. The model never
    supplies any of them."""
    if c.human_approval_required or c.side_effect == "external":
        return AutonomyClass.C
    if c.side_effect == "none":
        return AutonomyClass.A if c.method == "GET" else AutonomyClass.C
    # an internal state change
    if c.cls is AutonomyClass.A and c.id == "investigation.start":
        return AutonomyClass.A     # the one reviewed exception: creates only an investigation record; read-only agent, bounded
    if c.reversible and c.audit == "ledger_sync":
        return AutonomyClass.B
    return AutonomyClass.C


def classification_ok(c: Capability) -> bool:
    return derived_class(c) is c.cls


# ---------------------------------------------------------------------------------------------- argument validation
class ArgumentError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def validate_args(c: Capability, supplied: Mapping[str, Any] | None) -> dict[str, Any]:
    """Strict: unknown/extra names are refused, types are exact, strings are full-matched. Returns a clean copy."""
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, Mapping):
        raise ArgumentError("arguments_not_an_object")
    spec = {a.name: a for a in c.args}
    extra = [k for k in supplied if k not in spec]
    if extra:
        raise ArgumentError("unknown_argument")
    out: dict[str, Any] = {}
    for a in c.args:
        if a.name not in supplied or supplied[a.name] is None:
            if a.required:
                raise ArgumentError("missing_argument")
            continue
        v = supplied[a.name]
        if a.kind == "int":
            if isinstance(v, bool) or not isinstance(v, int):
                raise ArgumentError("invalid_argument")
            if (a.minimum is not None and v < a.minimum) or (a.maximum is not None and v > a.maximum):
                raise ArgumentError("argument_out_of_range")
        elif a.kind == "enum":
            if v not in a.choices:
                raise ArgumentError("invalid_argument")
        else:  # id | word
            if not isinstance(v, str) or not v or len(v) > a.max_length or not re.fullmatch(a.pattern or _ID, v):
                raise ArgumentError("invalid_argument")
        out[a.name] = v
    return out


def argument_digest(args: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(dict(args), sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]


def build_request(c: Capability, args: Mapping[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """(method, path, query) from registry metadata and VALIDATED args only. No other source can shape a request."""
    path = c.path
    for name in c.path_args:
        path = path.replace("{" + name + "}", str(args[name]))
    query = {n: args[n] for n in c.query_args if n in args}
    return c.method, path, query


def bound_result(c: Capability, data: Any) -> tuple[Any, str | None]:
    """Shape and size limits from the registry. Returns (data, error_code). Oversize is a failure, never a silent truncation of
    meaning: lists are cut to ``max_result_items`` and flagged by the caller; byte overflow is refused."""
    if c.output_kind == "list" and not isinstance(data, list):
        return None, "result_shape_invalid"
    if c.output_kind == "object" and not isinstance(data, (dict, list)):
        return None, "result_shape_invalid"
    try:
        size = len(json.dumps(data, default=str))
    except (TypeError, ValueError):
        return None, "result_shape_invalid"
    if size > c.max_result_bytes:
        return None, "result_too_large"
    return data, None


if __name__ == "__main__":  # pragma: no cover
    print(digest())
