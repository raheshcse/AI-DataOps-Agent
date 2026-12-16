"""The service's ASGI application: exactly two routes, one closed tool list, no database access before authorisation."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import contextmanager
from typing import Any, Callable, Mapping, Protocol

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import result_contract as rc

from . import SERVICE_NAME
from .config import ServiceConfig
from .replay import ReplayError, ReplayGuard

log = logging.getLogger("ecommerce_service")
MAX_BODY_BYTES = 8192
TOKEN_HEADER = "x-invocation-authorisation"
CALL_TIMEOUT_SECONDS = 62.0
SLOT_WAIT_SECONDS = 2.0
# The only arguments any tool accepts (names). The MCP server's own schema enforces the value allow-lists (enums).
TOOL_ARGUMENTS: dict[str, frozenset[str]] = {t: frozenset() for t in ia.ECOMMERCE_TOOLS}
TOOL_ARGUMENTS["check_referential_integrity"] = frozenset({"relationship"})
TOOL_ARGUMENTS["check_missing_values"] = frozenset({"table"})
_EVIDENCE_KEYS = ("verified", "database", "authentication", "expected_reader", "read_only_verified", "permission_status",
                  "writable_table_count", "table_count", "dataops_sim_accessible")
_STATUS = {"request_rejected": 400, "unknown_tool": 404, "not_found": 404, "method_not_allowed": 405, "payload_too_large": 413,
           "busy": 503, "timeout": 504, "output_rejected": 502, "tool_error": 502, "internal_error": 500}


class ToolRunner(Protocol):
    async def run(self, tool: str, arguments: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Returns ``(structured result or None, evidence)``."""


class EvidenceRecorder:
    """Wraps the guard's ``connect`` seam and records what the guard itself reported for each verified connection."""

    def __init__(self, connect: Callable[..., Any]) -> None:
        self._connect = connect
        self.current: dict[str, Any] | None = None

    @contextmanager
    def __call__(self, **kwargs: Any):
        record = self.current
        with self._connect(**kwargs) as conn:               # the guard raises before this point unless the connection is verified
            if record is not None:
                record["connections_verified"] = record.get("connections_verified", 0) + 1
                v = getattr(conn, "verification", None) or {}
                record["verification"] = {k: v[k] for k in _EVIDENCE_KEYS if k in v and isinstance(v[k], (bool, int, str))}
            yield conn


class McpToolRunner:
    """Runs one tool through the existing Ecommerce MCP server, in process (no network listener of its own, no MCP HTTP endpoint)."""

    def __init__(self, server: Any, recorder: EvidenceRecorder) -> None:
        self._server, self._recorder = server, recorder

    async def run(self, tool: str, arguments: dict[str, Any]):
        from mcp import Client

        record: dict[str, Any] = {"connections_verified": 0}
        self._recorder.current = record
        try:
            async with Client(self._server) as client:
                result = await client.call_tool(tool, arguments)
        finally:
            self._recorder.current = None
        data = result.structured_content if isinstance(result.structured_content, dict) else None
        return data, record


def _fail(code: str, status: int | None = None) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status or _STATUS.get(code, 403), headers={"Cache-Control": "no-store"})


def create_app(cfg: ServiceConfig, *, public_keys: Mapping[str, Any], runner: ToolRunner, replay: ReplayGuard | None = None,
               boot_ms: int | None = None, clock: Callable[[], float] = time.time, registry_digest: str | None = None) -> Starlette:
    replay = replay or ReplayGuard(clock=clock)
    boot = int(clock() * 1000) if boot_ms is None else boot_ms
    pinned = registry_digest or cfg.registry_digest_pin
    slot = asyncio.Semaphore(1)                        # one diagnostic at a time: deterministic evidence, bounded database load

    async def healthz(request: Request) -> JSONResponse:       # reachable only through a valid client certificate; no database query
        return JSONResponse({"status": "ok", "service": SERVICE_NAME, "workers": 1}, headers={"Cache-Control": "no-store"})

    async def invoke(request: Request) -> JSONResponse:
        tool = request.path_params["tool"]
        if tool not in ia.ECOMMERCE_TOOLS:
            return _fail("unknown_tool")
        if (request.headers.get("content-type") or "").split(";")[0].strip().lower() != "application/json":
            return _fail("request_rejected")
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY_BYTES:
                return _fail("payload_too_large")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return _fail("request_rejected")
        if not isinstance(payload, dict) or set(payload) != {"arguments"} or not isinstance(payload["arguments"], dict):
            return _fail("request_rejected")
        arguments = payload["arguments"]
        if not set(arguments) <= TOOL_ARGUMENTS[tool] or not all(v is None or (isinstance(v, str) and 0 < len(v) <= 64) for v in arguments.values()):
            return _fail("request_rejected")
        # --- authorisation: everything below happens before any database connection exists -----------------------------------
        try:
            verified = ia.verify_token(request.headers.get(TOKEN_HEADER), public_keys=public_keys, boot_ms=boot, now=clock())
            ia.verify_binding(verified, tool=tool, arguments=arguments, pinned_registry_digest=pinned)
        except ia.IAError as exc:
            return _fail(exc.code, 403)
        try:
            await asyncio.wait_for(slot.acquire(), SLOT_WAIT_SECONDS)
        except asyncio.TimeoutError:
            return _fail("busy")
        try:
            try:
                replay.consume(verified.jti, verified.decision_id, verified.payload["exp_ms"])
            except ReplayError as exc:
                return _fail(exc.code, 403)
            clean = {k: v for k, v in arguments.items() if v is not None}
            try:
                data, evidence = await asyncio.wait_for(runner.run(tool, clean), CALL_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                return _fail("timeout")
            except Exception as exc:  # noqa: BLE001 - the type only; driver and tool text is never returned
                log.warning("tool run failed (%s)", type(exc).__name__)
                return _fail("tool_error")
        finally:
            slot.release()
        if data is None:
            return _fail("tool_error")
        try:
            rc.validate_result(tool, data)
            size = len(rc.canonical_bytes(data))
            if size > cfg.result_limit_bytes:
                raise rc.ResultRejected("too_large")
        except rc.ResultRejected as exc:
            log.warning("result rejected (%s)", exc.reason)
            return _fail("output_rejected")
        return JSONResponse({"v": 1, "service": SERVICE_NAME, "decision_id": verified.decision_id, "tool": tool,
                             "invocation_id": verified.jti, "result": data, "result_digest": rc.result_digest(data),
                             "result_bytes": size, "evidence": evidence}, headers={"Cache-Control": "no-store"})

    async def not_found(request: Request, exc: Exception) -> JSONResponse:
        return _fail("method_not_allowed" if getattr(exc, "status_code", 404) == 405 else "not_found")

    async def boom(request: Request, exc: Exception) -> JSONResponse:
        return _fail("internal_error")

    return Starlette(debug=False, routes=[Route("/healthz", healthz, methods=["GET"]),
                                          Route("/v1/tools/{tool}", invoke, methods=["POST"])],
                     exception_handlers={404: not_found, 405: not_found, 500: boom, Exception: boom})
