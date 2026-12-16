"""Invocation Authorisation (IA): a short-lived, signed statement that ONE admitted assistant invocation may run ONE Ecommerce
diagnostic tool with ONE exact argument set (Phase 9.3).

This is not a second governance authority. The only issuer is ``AssistantGovernance.authorise_dispatch`` after the existing
admission (gates, outbox) has allowed the invocation; the IA merely carries the facts of that admission to the isolated
Ecommerce Diagnostics Service, which can then check, without trusting the network, that the call it is about to run was admitted.

* Ed25519 over ``DOMAIN + canonical JSON``. The private key belongs to the API process only; the service holds the public key.
  The key is dedicated: it is not the Gateway grant key, the approval signing key or any other key.
* The payload names the decision, the exact capability and MCP tool, the argument digest, the registry version and digest, the
  principal reference (a hash, never the subject), the issue and expiry times and a random 128-bit invocation id.
* The service does not read roles or permissions from it. The API enforces the caller's permissions before it is issued.

This module is import-safe for the service release: it needs only the standard library, ``cryptography`` and the stdlib-only
registry module.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from app.assistant_gov import registry as reg

DOMAIN = b"vsl.ecommerce.invocation-authorisation.v1\n"
VERSION = 1
ISSUER = "vsl-assistant-governance"
AUDIENCE = "ecommerce-diagnostics"
DEFAULT_TTL_SECONDS = 30
MAX_TTL_SECONDS = 60            # absolute maximum lifetime, whatever the issuer asks for
CLOCK_SKEW_SECONDS = 5          # same machine: only a small tolerance for "issued in the future"
MAX_TOKEN_BYTES = 2048

# The eight approved read-only tools of the Ecommerce MCP server (a test asserts equality with the server's own tool list).
ECOMMERCE_TOOLS: tuple[str, ...] = (
    "check_ecommerce_target", "check_referential_integrity", "check_delivery_completeness", "check_delivery_timeline",
    "check_missing_values", "check_duplicate_keys", "profile_ecommerce_timestamps", "run_ecommerce_diagnostics")
CAPABILITY_PREFIX = "ecommerce."
ROUTE_PREFIX = "/ecommerce/diagnostics/"

_B64 = re.compile(r"^[A-Za-z0-9_-]+$")
_KID = re.compile(r"^ia-[0-9a-f]{16}$")
_DECISION = re.compile(r"^agd-[0-9a-f]{32}$")
_JTI = re.compile(r"^[0-9a-f]{32}$")
_PRINCIPAL = re.compile(r"^sub-[0-9a-f]{16}$")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{32,64}$")
_REQUIRED = ("v", "kid", "iss", "aud", "decision_id", "capability_id", "tool", "arg_digest", "registry_version", "registry_digest",
             "principal_ref", "iat_ms", "exp_ms", "jti")


class IAError(Exception):
    """A rejected or unissuable authorisation. ``code`` is a fixed, secret-free reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def canonical(obj: Mapping[str, Any]) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    if not _B64.match(text or ""):
        raise IAError("ia_malformed")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_id_for(public_key_bytes: bytes) -> str:
    """Public identifier derived from the public key (never reveals the private key)."""
    return "ia-" + hashlib.sha256(b"vsl.ecommerce.ia.kid\n" + public_key_bytes).hexdigest()[:16]


def tool_for_capability(capability_id: str, route_path: str) -> str | None:
    """The MCP tool a registered capability maps to, derived ONLY from fixed registry metadata (its id and route template).

    ``ecommerce.<tool>`` with the path ``/ecommerce/diagnostics/<tool>`` and ``<tool>`` one of the eight approved names; otherwise None.
    A caller-supplied header or body never names the tool."""
    if not isinstance(capability_id, str) or not isinstance(route_path, str):
        return None
    if not capability_id.startswith(CAPABILITY_PREFIX) or not route_path.startswith(ROUTE_PREFIX):
        return None
    tool = capability_id[len(CAPABILITY_PREFIX):]
    if tool != route_path[len(ROUTE_PREFIX):] or tool not in ECOMMERCE_TOOLS:
        return None
    return tool


def capability_for_tool(tool: str) -> str:
    return CAPABILITY_PREFIX + tool


# ---------------------------------------------------------------------------------------------------------- issuing (API side)
class InvocationSigner:
    """Holds the dedicated Ed25519 private key. Used only by the backend's governance authority."""

    def __init__(self, private_key: Ed25519PrivateKey) -> None:
        self._key = private_key
        self.public_key_bytes = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.key_id = key_id_for(self.public_key_bytes)

    @classmethod
    def generate(cls) -> "InvocationSigner":
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_pem(cls, pem: bytes) -> "InvocationSigner":
        key = serialization.load_pem_private_key(pem, password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise IAError("ia_key_not_ed25519")
        return cls(key)

    def public_pem(self) -> bytes:
        return Ed25519PublicKey.from_public_bytes(self.public_key_bytes).public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)

    def sign(self, *, decision_id: str, capability_id: str, tool: str, arg_digest: str, registry_version: str, registry_digest: str,
             principal_ref: str, now: float, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> tuple[str, dict[str, Any]]:
        """Returns ``(token, payload)``. ``now`` is wall-clock seconds. The lifetime can never exceed ``MAX_TTL_SECONDS``."""
        if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool) or not 1 <= ttl_seconds <= MAX_TTL_SECONDS:
            raise IAError("ia_lifetime_invalid")
        payload = {"v": VERSION, "kid": self.key_id, "iss": ISSUER, "aud": AUDIENCE, "decision_id": decision_id,
                   "capability_id": capability_id, "tool": tool, "arg_digest": arg_digest, "registry_version": registry_version,
                   "registry_digest": registry_digest, "principal_ref": principal_ref, "iat_ms": int(now * 1000),
                   "exp_ms": int(now * 1000) + ttl_seconds * 1000, "jti": secrets.token_hex(16)}
        _check_shapes(payload)
        body = canonical(payload)
        signature = self._key.sign(DOMAIN + body)
        return f"{self.key_id}.{_b64e(body)}.{_b64e(signature)}", payload


# ---------------------------------------------------------------------------------------------------------- verifying (service side)
@dataclass(frozen=True)
class Verified:
    payload: dict[str, Any]

    @property
    def jti(self) -> str:
        return self.payload["jti"]

    @property
    def decision_id(self) -> str:
        return self.payload["decision_id"]


def load_public_keys(pems: list[bytes]) -> dict[str, Ed25519PublicKey]:
    """``kid -> public key`` for the configured verification keys (more than one during a key rotation)."""
    keys: dict[str, Ed25519PublicKey] = {}
    for pem in pems:
        key = serialization.load_pem_public_key(pem)
        if not isinstance(key, Ed25519PublicKey):
            raise IAError("ia_key_not_ed25519")
        keys[key_id_for(key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))] = key
    return keys


def _check_shapes(p: Mapping[str, Any]) -> None:
    if set(p) != set(_REQUIRED):
        raise IAError("ia_malformed")
    ints = ("v", "iat_ms", "exp_ms")
    if any(isinstance(p[k], bool) or not isinstance(p[k], int) for k in ints):
        raise IAError("ia_malformed")
    strs = [k for k in _REQUIRED if k not in ints]
    if any(not isinstance(p[k], str) for k in strs):
        raise IAError("ia_malformed")
    if not (_KID.match(p["kid"]) and _DECISION.match(p["decision_id"]) and _JTI.match(p["jti"]) and _PRINCIPAL.match(p["principal_ref"])
            and _DIGEST.match(p["arg_digest"]) and _DIGEST.match(p["registry_digest"]) and len(p["capability_id"]) <= 64
            and len(p["tool"]) <= 64 and len(p["registry_version"]) <= 64):
        raise IAError("ia_malformed")


def verify_token(token: Any, *, public_keys: Mapping[str, Ed25519PublicKey], boot_ms: int, now: float | None = None) -> Verified:
    """Verify size, key id, signature, issuer, audience, times and boot. Raises ``IAError`` with a fixed code; never anything else.

    Order (the service stops at the first failure and never opens a database connection before ``verify_binding`` and the replay guard
    have also passed): size, key, signature, version/issuer/audience, issue and expiry times, boot."""
    if not isinstance(token, str) or not token:
        raise IAError("ia_missing")
    if len(token.encode("utf-8", "replace")) > MAX_TOKEN_BYTES:
        raise IAError("ia_oversize")
    parts = token.split(".")
    if len(parts) != 3:
        raise IAError("ia_malformed")
    kid, body_b64, sig_b64 = parts
    key = public_keys.get(kid) if _KID.match(kid or "") else None
    if key is None:
        raise IAError("ia_unknown_key")
    body, signature = _b64d(body_b64), _b64d(sig_b64)
    try:
        key.verify(signature, DOMAIN + body)
    except InvalidSignature:
        raise IAError("ia_bad_signature") from None
    try:
        payload = json.loads(body.decode("ascii"))
    except (ValueError, UnicodeDecodeError):
        raise IAError("ia_malformed") from None
    if not isinstance(payload, dict) or canonical(payload) != body:
        raise IAError("ia_malformed")                      # the signed bytes must be the canonical form (no alternative encodings)
    _check_shapes(payload)
    if payload["kid"] != kid or payload["v"] != VERSION or payload["iss"] != ISSUER:
        raise IAError("ia_malformed")
    if payload["aud"] != AUDIENCE:
        raise IAError("ia_wrong_audience")
    now_ms = int((time.time() if now is None else now) * 1000)
    lifetime = payload["exp_ms"] - payload["iat_ms"]
    if lifetime <= 0 or lifetime > MAX_TTL_SECONDS * 1000:
        raise IAError("ia_lifetime_invalid")
    if payload["iat_ms"] > now_ms + CLOCK_SKEW_SECONDS * 1000:
        raise IAError("ia_not_yet_valid")
    if now_ms > payload["exp_ms"]:
        raise IAError("ia_expired")
    if payload["iat_ms"] < boot_ms:
        raise IAError("ia_predates_boot")                  # issued before this service process started: never honoured
    return Verified(payload)


def verify_binding(v: Verified, *, tool: str, arguments: Mapping[str, Any], pinned_registry_digest: str) -> None:
    """The request the service is about to run must be exactly the invocation that was admitted. Raises ``IAError``."""
    p = v.payload
    if tool not in ECOMMERCE_TOOLS:
        raise IAError("ia_tool_not_allowed")
    if p["tool"] != tool:
        raise IAError("ia_tool_mismatch")
    if p["capability_id"] != capability_for_tool(tool):
        raise IAError("ia_capability_mismatch")
    normalised = {k: v for k, v in arguments.items() if v is not None}      # null and omitted optional values are the same argument set
    if reg.argument_digest(normalised) != p["arg_digest"]:
        raise IAError("ia_argument_mismatch")
    if p["registry_digest"] != pinned_registry_digest:
        raise IAError("ia_registry_mismatch")
