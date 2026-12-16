"""The API's client for the Ecommerce Diagnostics Service (Phase 9.3).

Trusted backend code only: it holds the client certificate and presents the per-invocation authorisation. It talks to ONE fixed
loopback address over TLS 1.3 with mutual authentication, pins the service certificate, never reads proxy settings
(``trust_env=False``), never follows a redirect, has no plaintext or alternative-port fallback, and verifies the whole reply
(identity fields, digest, size, counts-only contract) before anything is returned to a caller or stored."""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import result_contract as rc

TOKEN_HEADER = "X-Invocation-Authorisation"
HOST = "127.0.0.1"
SERVICE_NAME = "ecommerce-diagnostics"
CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 70.0
_KINDS = {"busy": "busy", "timeout": "timeout", "output_rejected": "output_rejected", "tool_error": "tool_error"}


class ServiceError(Exception):
    """``kind`` is one of the ``diagnostic_runs.error_kind`` values. The message never contains a value from the service."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class ServiceReply:
    result: dict[str, Any]
    result_digest: str
    result_bytes: int
    evidence: dict[str, Any]
    invocation_id: str


def build_ssl_context(server_cert_file: str, client_cert_file: str, client_key_file: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    ctx.load_verify_locations(cadata=Path(server_cert_file).read_text(encoding="ascii"))      # the pinned certificate is the only trust anchor
    ctx.load_cert_chain(client_cert_file, client_key_file)
    return ctx


class EcommerceServiceClient:
    def __init__(self, *, port: int, ssl_context: ssl.SSLContext, transport: httpx.BaseTransport | None = None) -> None:
        self._base = f"https://{HOST}:{int(port)}"
        self._http = httpx.Client(base_url=self._base, verify=ssl_context, trust_env=False, follow_redirects=False,
                                  timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT), transport=transport)

    def close(self) -> None:
        self._http.close()

    def call(self, tool: str, arguments: dict[str, Any], token: str, *, decision_id: str, invocation_id: str) -> ServiceReply:
        if tool not in ia.ECOMMERCE_TOOLS:
            raise ServiceError("tool_error")
        try:
            response = self._http.post(f"/v1/tools/{tool}", json={"arguments": arguments}, headers={TOKEN_HEADER: token})
        except httpx.TimeoutException:
            raise ServiceError("timeout") from None
        except (httpx.TransportError, ssl.SSLError, OSError):
            raise ServiceError("service_unavailable") from None            # includes a failed TLS handshake or a rogue listener
        if response.status_code != 200:
            raise ServiceError(self._error_kind(response))
        return self._verified(response, tool, decision_id, invocation_id)

    @staticmethod
    def _error_kind(response: httpx.Response) -> str:
        try:
            code = response.json().get("error") if response.headers.get("content-type", "").startswith("application/json") else None
        except ValueError:
            code = None
        if isinstance(code, str):
            if code.startswith("ia_"):
                return "authorisation_rejected"
            if code in _KINDS:
                return _KINDS[code]
        return "service_unavailable" if response.status_code >= 500 else "tool_error"

    @staticmethod
    def _verified(response: httpx.Response, tool: str, decision_id: str, invocation_id: str) -> ServiceReply:
        try:
            body = response.json()
        except ValueError:
            raise ServiceError("output_rejected") from None
        expected = {"v", "service", "decision_id", "tool", "invocation_id", "result", "result_digest", "result_bytes", "evidence"}
        if not isinstance(body, dict) or set(body) != expected:
            raise ServiceError("output_rejected")
        if body["v"] != 1 or body["service"] != SERVICE_NAME or body["decision_id"] != decision_id or body["tool"] != tool \
                or body["invocation_id"] != invocation_id:
            raise ServiceError("identity_mismatch")                                # a reply for some other call is never accepted
        evidence = body["evidence"]
        if not isinstance(evidence, dict) or len(rc.canonical_bytes(evidence)) > 2048:
            raise ServiceError("output_rejected")
        try:
            rc.validate_result(tool, body["result"])                                # independent re-validation: the service is not trusted
            digest, size = rc.result_digest(body["result"]), len(rc.canonical_bytes(body["result"]))
        except rc.ResultRejected:
            raise ServiceError("output_rejected") from None
        if body["result_digest"] != digest or body["result_bytes"] != size:
            raise ServiceError("output_rejected")
        try:
            _scan_evidence(evidence)
        except rc.ResultRejected:
            raise ServiceError("output_rejected") from None
        return ServiceReply(body["result"], digest, size, evidence, invocation_id)


def _scan_evidence(evidence: dict[str, Any]) -> None:
    """The service's self-attested evidence is stored nowhere sensitive, but it is held to the same string rules."""
    rc._scan(evidence, 0, [0])                                                      # noqa: SLF001 - same module family, same rules
