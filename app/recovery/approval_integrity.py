"""Approval digest v2 and separation of duties (Phase 6, documents 2 and 3). Pure functions, no I/O.

Digest v2 binds the EXACT operation an approver saw. The binding object has a closed set of twenty fields (see
``BINDING_FIELDS``); it is built by trusted backend code (the Governance Gateway), never copied from agent input.

* Canonicalisation (DG-01, DG-02): strings are Unicode NFC; set-like arrays are sorted; floats are refused; JSON has
  sorted keys, no spaces and ASCII escapes (the same rules as the v1 ``canonical_json``).
* Digest (DG-03): lowercase hex SHA-256 over ``b"vsl.approval.digest.v2\\n"`` followed by the canonical JSON. The prefix
  separates v2 from v1 and from every other hash in the system.
* Closed schema (DG-04): an unknown or missing field is refused, never ignored.
* Seal (DG-06): the body that an HMAC key signs, including the key id. The HMAC itself lives in ``ApprovalSigner``.
* Separation of duties (Phase 6 ID-05, ID-06): an approver must differ from the requester and from the person who
  instructed the agent, and an agent or service principal can never decide.

CRITICAL and UNKNOWN operations never get a binding (RISK-003, RISK-004): they are blocked before any approval exists.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Mapping

DIGEST_VERSION = 2
DOMAIN_PREFIX = b"vsl.approval.digest.v2\n"
KINDS = frozenset({"recovery_action", "database_update"})
APPROVABLE_RISK_CLASSES = frozenset({"LOW", "MODERATE", "HIGH"})
EXECUTABLE_ENVIRONMENT_CLASS = "non_production_approved"
REQUESTER_KINDS = frozenset({"human", "agent"})
RESERVED_PREFIXES = ("agent:", "policy:", "service:")
MAX_EVIDENCE_REFS = 20

BINDING_FIELDS = frozenset({
    "v", "operation_id", "kind", "action_type", "environment", "target", "scope", "parameters",
    "expected_before_digest", "evidence_refs", "evidence_set_digest", "report_status", "risk_class", "risk_rule",
    "risk_policy_version", "policy_set_version", "policy_set_digest", "requester", "expires_at", "idempotency_key"})
_ENV_FIELDS = frozenset({"id", "class"})
_TARGET_FIELDS = frozenset({"server_ref", "database", "schema", "table"})
_SCOPE_FIELDS = frozenset({"permitted_fields", "key_columns", "key_values"})
_REQUESTER_FIELDS = frozenset({"subject", "kind", "on_behalf_of"})

_OPERATION_ID = re.compile(r"^op-[0-9a-f]{32}$")
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_IDENT = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_SQL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,40}$")          # same pattern as v1 evidence references
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_EVIDENCE_DIGEST = re.compile(r"^evd-[0-9a-f]{40}$")   # format of the existing evidence_digest()
_IDEMPOTENCY = re.compile(r"^idem-[0-9a-f]{40}$")      # format of the existing idempotency_key()
_POLICY_SET = re.compile(r"^PSET-[0-9]{6}$")
_UTC = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_SUBJECT = re.compile(r"^[^\x00-\x1f\x7f]{1,64}$")


class BindingError(ValueError):
    """A binding object that does not satisfy the closed v2 schema. ``code`` is a stable reason code."""

    def __init__(self, code: str, field: str = "") -> None:
        super().__init__(f"{code}:{field}" if field else code)
        self.code, self.field = code, field


# ------------------------------------------------------------------------------------------ canonical form
def _nfc(value: Any, path: str) -> Any:
    """Normalise every string (keys too) to NFC and refuse values that have no single canonical form."""
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        raise BindingError("float_not_allowed", path)
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise BindingError("non_string_key", path)
            norm = unicodedata.normalize("NFC", key)
            if norm in out:
                raise BindingError("duplicate_key_after_normalisation", f"{path}.{norm}")
            out[norm] = _nfc(item, f"{path}.{norm}")
        return out
    if isinstance(value, (list, tuple)):
        return [_nfc(item, f"{path}[]") for item in value]
    raise BindingError("unsupported_type", path)


def canonical_json(value: object) -> str:
    """Identical rules to ``app.recovery.approvals.canonical_json`` (a test proves they agree)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sorted_set(values: list[Any], path: str) -> list[Any]:
    keyed = sorted(((canonical_json(v), v) for v in values), key=lambda pair: pair[0])
    if len({k for k, _ in keyed}) != len(keyed):
        raise BindingError("duplicate_entry", path)
    return [v for _, v in keyed]


def canonical_binding(binding: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the closed v2 schema and return the canonical form (NFC strings, sorted set-like arrays)."""
    if not isinstance(binding, Mapping):
        raise BindingError("not_an_object")
    data = _nfc(binding, "binding")
    _exact_fields(data, BINDING_FIELDS, "binding")
    if data["v"] != DIGEST_VERSION or isinstance(data["v"], bool):
        raise BindingError("wrong_version", "v")
    _match(data, "operation_id", _OPERATION_ID)
    if data["kind"] not in KINDS:
        raise BindingError("unknown_kind", "kind")
    _match(data, "action_type", _NAME)
    _environment(data["environment"])
    _target(data["target"], data["kind"])
    data["scope"] = _scope(data["scope"], data["kind"])
    if not isinstance(data["parameters"], dict):
        raise BindingError("parameters_not_an_object", "parameters")
    _before(data)
    data["evidence_refs"] = _evidence_refs(data["evidence_refs"])
    _match(data, "evidence_set_digest", _EVIDENCE_DIGEST)
    _match(data, "report_status", _IDENT)
    if data["risk_class"] not in APPROVABLE_RISK_CLASSES:
        raise BindingError("risk_not_approvable", "risk_class")
    _match(data, "risk_rule", _IDENT)
    _match(data, "risk_policy_version", _IDENT)
    _match(data, "policy_set_version", _POLICY_SET)
    _match(data, "policy_set_digest", _HEX64)
    _requester(data["requester"])
    _match(data, "expires_at", _UTC)
    _match(data, "idempotency_key", _IDEMPOTENCY)
    return data


def binding_digest_v2(binding: Mapping[str, Any]) -> str:
    body = canonical_json(canonical_binding(binding)).encode("ascii")
    return hashlib.sha256(DOMAIN_PREFIX + body).hexdigest()


# ------------------------------------------------------------------------------------------------ the seal
def key_id(key: bytes) -> str:
    """Public identifier of a signing key, derived from it (no configuration needed). Never reveals the key."""
    return "k-" + hashlib.sha256(b"vsl.approval.kid\n" + key).hexdigest()[:16]


def seal_body_v2(*, kid: str, request_id: str, operation_id: str, binding_digest: str, risk_class: str,
                 policy_set_version: str, approver: str, decided_at: str, expires_at: str, decision: str) -> bytes:
    """The exact bytes an HMAC key signs for a v2 approval (Phase 6 DG-06)."""
    return canonical_json({"v": DIGEST_VERSION, "kid": kid, "request_id": request_id, "operation_id": operation_id,
                           "binding_digest": binding_digest, "risk_class": risk_class,
                           "policy_set_version": policy_set_version, "approver": approver, "decided_at": decided_at,
                           "expires_at": expires_at, "decision": decision}).encode("ascii")


# ------------------------------------------------------------------------------------ separation of duties
def normalise_subject(subject: str | None) -> str:
    return unicodedata.normalize("NFC", subject or "").strip().casefold()


def has_reserved_prefix(subject: str | None) -> bool:
    return normalise_subject(subject).startswith(RESERVED_PREFIXES)


def separation_violation(approver: str, requested_by: str | None, on_behalf_of: str | None) -> str | None:
    """Reason code when ``approver`` may not decide a request, else None. Applies to people only: the policy principal
    is checked by the risk policy, and agents and services can never decide."""
    who = normalise_subject(approver)
    if who.startswith(("agent:", "service:")):
        return "agent_cannot_approve"
    if who.startswith("policy:"):
        return None
    if who and who == normalise_subject(requested_by):
        return "requester_cannot_approve"
    if on_behalf_of and who == normalise_subject(on_behalf_of):
        return "instructing_person_cannot_approve"
    return None


# ------------------------------------------------------------------------------------------- verification
_CHANGE_REASONS = (  # first differing field group names the reason (most specific first)
    (("policy_set_version", "policy_set_digest"), "policy_set_changed"),
    (("environment", "target"), "target_changed"),
    (("parameters", "scope", "expected_before_digest", "action_type", "kind"), "parameters_changed"),
    (("risk_class", "risk_rule", "risk_policy_version"), "risk_class_changed"),
    (("evidence_refs", "evidence_set_digest", "report_status"), "evidence_changed"),
)


def binding_change_reason(approved: Mapping[str, Any], current: Mapping[str, Any]) -> str | None:
    """None if the current operation still equals the approved one; otherwise the reason it no longer does."""
    try:
        a, b = canonical_binding(approved), canonical_binding(current)
    except BindingError:
        return "binding_mismatch"
    if a == b:
        return None
    for fields, reason in _CHANGE_REASONS:
        if any(a[f] != b[f] for f in fields):
            return reason
    return "binding_mismatch"


def parse_binding_time(value: str) -> datetime:
    """Binding timestamps are UTC ``YYYY-MM-DDTHH:MM:SSZ``. Compared as datetimes, never as strings, because the approval
    store writes a different textual form (with microseconds) that does not sort correctly against this one."""
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def verify_binding_v2(stored_binding: Mapping[str, Any], stored_digest: str, *, now: datetime,
                      current_binding: Mapping[str, Any] | None = None,
                      active_policy: tuple[str, str] | None = None) -> str | None:
    """Every v2 integrity check that needs no key: None when the approval still binds the operation, else a reason.

    * recompute the digest from the stored binding (tamper detection, DG-07)
    * expiry is inside the binding and is never extended (DG-09)
    * the active policy set (version, digest) must equal the bound one (DG-10, INV-010)
    * the operation rebuilt from current server state must equal the approved one (DG-08)
    """
    try:
        if binding_digest_v2(stored_binding) != stored_digest:
            return "binding_mismatch"
    except BindingError:
        return "binding_mismatch"
    if now.tzinfo is None:
        raise ValueError("naive datetime")
    if now >= parse_binding_time(str(stored_binding["expires_at"])):
        return "expired"
    if active_policy is not None and (stored_binding["policy_set_version"], stored_binding["policy_set_digest"]) != tuple(active_policy):
        return "policy_set_changed"
    if current_binding is not None:
        return binding_change_reason(stored_binding, current_binding)
    return None


# ---------------------------------------------------------------------------------------------- helpers
def _exact_fields(data: Mapping[str, Any], expected: frozenset[str], path: str) -> None:
    if not isinstance(data, Mapping):
        raise BindingError("not_an_object", path)
    unknown, missing = set(data) - expected, expected - set(data)
    if unknown:
        raise BindingError("unknown_field", f"{path}.{sorted(unknown)[0]}")
    if missing:
        raise BindingError("missing_field", f"{path}.{sorted(missing)[0]}")


def _match(data: Mapping[str, Any], name: str, pattern: re.Pattern[str]) -> None:
    value = data[name]
    if not isinstance(value, str) or not pattern.match(value):
        raise BindingError("invalid_value", name)


def _environment(env: Any) -> None:
    _exact_fields(env, _ENV_FIELDS, "environment")
    _match(env, "id", _IDENT)
    if env["class"] != EXECUTABLE_ENVIRONMENT_CLASS:
        raise BindingError("environment_not_approved", "environment.class")


def _target(target: Any, kind: str) -> None:
    _exact_fields(target, _TARGET_FIELDS, "target")
    for name in sorted(_TARGET_FIELDS):
        value = target[name]
        if value is None:
            if kind == "database_update" and name != "server_ref":
                raise BindingError("missing_value", f"target.{name}")
            continue
        if not isinstance(value, str) or not (_SQL_NAME.match(value) or (name == "server_ref" and _IDENT.match(value))):
            raise BindingError("invalid_value", f"target.{name}")


def _scope(scope: Any, kind: str) -> dict[str, Any]:
    if kind != "database_update":
        if scope != {}:
            raise BindingError("scope_not_allowed", "scope")
        return {}
    _exact_fields(scope, _SCOPE_FIELDS, "scope")
    out: dict[str, Any] = {}
    for name in ("permitted_fields", "key_columns"):
        values = scope[name]
        if not isinstance(values, list) or not values or not all(isinstance(v, str) and _SQL_NAME.match(v) for v in values):
            raise BindingError("invalid_value", f"scope.{name}")
        out[name] = _sorted_set(values, f"scope.{name}")
    keys = scope["key_values"]
    if not isinstance(keys, list) or not keys:
        raise BindingError("invalid_value", "scope.key_values")
    out["key_values"] = _sorted_set(keys, "scope.key_values")
    return out


def _before(data: dict[str, Any]) -> None:
    value = data["expected_before_digest"]
    if data["kind"] == "database_update":
        if not isinstance(value, str) or not _HEX64.match(value):
            raise BindingError("invalid_value", "expected_before_digest")
    elif value is not None:
        raise BindingError("not_allowed_for_kind", "expected_before_digest")


def _evidence_refs(refs: Any) -> list[str]:
    if not isinstance(refs, list) or len(refs) > MAX_EVIDENCE_REFS or not all(isinstance(r, str) and _REF.match(r) for r in refs):
        raise BindingError("invalid_value", "evidence_refs")
    return _sorted_set(refs, "evidence_refs")


def _requester(req: Any) -> None:
    _exact_fields(req, _REQUESTER_FIELDS, "requester")
    subject, kind, behalf = req["subject"], req["kind"], req["on_behalf_of"]
    if kind not in REQUESTER_KINDS or not isinstance(subject, str) or not _SUBJECT.match(subject):
        raise BindingError("invalid_value", "requester")
    if kind == "agent" and not normalise_subject(subject).startswith("agent:"):
        raise BindingError("agent_subject_needs_prefix", "requester.subject")
    if kind == "human" and has_reserved_prefix(subject):
        raise BindingError("human_subject_reserved_prefix", "requester.subject")
    if behalf is not None and (not isinstance(behalf, str) or not _SUBJECT.match(behalf) or has_reserved_prefix(behalf)):
        raise BindingError("invalid_value", "requester.on_behalf_of")
