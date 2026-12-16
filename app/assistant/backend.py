"""How the central Assistant reads backend data (Phase 10.1): through the platform's OWN endpoints, in process, as the CALLER.

The assistant never reads a database, a ledger or a gateway object directly. For each read it calls an existing ``/api/v1`` route
over an in-process ASGI transport with the caller's own bearer credential. The route's own permission check therefore applies exactly
as if the caller had made the request: a role without ``operation:read`` gets the route's 403, and the assistant reports that. The
assistant holds no credential of its own and gains no authority.

Only a fixed set of read paths (and the one side-effect-free remediation preview) can be requested. Anything else raises before any
request is made. There is no way to pass a method other than GET (or the preview POST), a host, or an unlisted path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

_ID = r"[A-Za-z0-9][A-Za-z0-9_.:\-]{0,63}"
_ALLOWED_GET: tuple[re.Pattern[str], ...] = tuple(re.compile(p) for p in (
    r"^/incidents$", rf"^/incidents/{_ID}$", rf"^/incidents/{_ID}/(status|report|investigations|remediation-findings)$",
    r"^/investigations/" + _ID + r"$",
    r"^/operations$", r"^/operations/op-[A-Za-z0-9_.:\-]{1,60}$", r"^/operations/op-[A-Za-z0-9_.:\-]{1,60}/(approval|evidence)$",
    r"^/approvals$", r"^/dashboard/summary$", r"^/simulator/(pipelines|runs)$",
    r"^/ledger/(governance-status|summary)$", r"^/databases$", rf"^/databases/{_ID}/tables$",
))
PREVIEW_PATH = "/operations/remediation/preview"
_MAX_JSON_BYTES = 262_144


@dataclass(frozen=True)
class ApiResult:
    status: int
    data: Any = None
    code: str | None = None                                  # the API's own error code (fixed vocabulary), never free text
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def kind(self) -> str:
        if self.ok:
            return "ok"
        return {401: "unauthenticated", 403: "forbidden", 404: "not_found", 422: "refused", 429: "rate_limited"}.get(
            self.status, "unavailable" if self.status in (502, 503, 504, 0) else "error")


def seg(value: str) -> str:
    return quote(str(value), safe="")


class InternalApi:
    """One per request. ``app`` is the /api/v1 FastAPI application; ``credential`` is the caller's own bearer token."""

    def __init__(self, app: Any, credential: str, request_id: str, *, timeout: float = 20.0) -> None:
        self._app, self._credential, self._request_id, self._timeout = app, credential, request_id, timeout

    def __repr__(self) -> str:                                # never the credential
        return "InternalApi(<caller credential>)"

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self._app), base_url="http://assistant.internal", timeout=self._timeout,
                                 follow_redirects=False,
                                 headers={"Authorization": f"Bearer {self._credential}", "X-Request-ID": self._request_id[:64],
                                          "Accept": "application/json"})

    async def get(self, path: str, params: dict[str, Any] | None = None) -> ApiResult:
        if not any(p.match(path) for p in _ALLOWED_GET):
            raise ValueError("path is not an assistant read path")
        return await self._send("GET", path, params=params)

    async def preview_remediation(self, finding: dict[str, Any]) -> ApiResult:
        """The side-effect-free plan preview (``operation:read``). It builds a deterministic plan; it submits nothing."""
        return await self._send("POST", PREVIEW_PATH, json=finding)

    async def _send(self, method: str, path: str, **kwargs: Any) -> ApiResult:
        try:
            async with self._client() as client:
                resp = await client.request(method, path, **kwargs)
        except (httpx.HTTPError, OSError):
            return ApiResult(0, code="unreachable")
        body: Any = None
        if resp.content and len(resp.content) <= _MAX_JSON_BYTES:
            try:
                body = resp.json()
            except ValueError:
                body = None
        if 200 <= resp.status_code < 300:
            return ApiResult(resp.status_code, data=body)
        err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        code = err.get("code") if isinstance(err.get("code"), str) and len(err.get("code", "")) <= 64 else None
        details = err.get("details") if isinstance(err.get("details"), dict) else {}
        return ApiResult(resp.status_code, code=code, details={k: v for k, v in details.items() if isinstance(v, (str, int, bool))})
