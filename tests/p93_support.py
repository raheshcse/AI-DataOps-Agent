"""Shared helpers for the Phase 9.3 service tests: throwaway PKI, a spy runner, a running TLS service on an ephemeral loopback port."""

from __future__ import annotations

import importlib.util
import socket
import ssl
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from app.ecommerce_service import runtime
from app.ecommerce_service.config import ServiceConfig

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ecommerce_service_pki", ROOT / "scripts" / "ecommerce_service_pki.py")
pki = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pki)


class Material:
    def __init__(self, directory: Path, port: int = 18765) -> None:
        d = directory
        s_cert, s_key = pki.make_self_signed("svc", client=False)
        c_cert, c_key = pki.make_self_signed("api", client=True)
        self.signer = ia.InvocationSigner.generate()
        self.paths = {n: d / n for n in ("s.pem", "s.key", "c.pem", "c.key", "ia.pub")}
        self.paths["s.pem"].write_bytes(s_cert); self.paths["s.key"].write_bytes(s_key)
        self.paths["c.pem"].write_bytes(c_cert); self.paths["c.key"].write_bytes(c_key)
        self.paths["ia.pub"].write_bytes(self.signer.public_pem())
        self.server_pem, self.client_pem = s_cert, c_cert
        self.cfg = ServiceConfig(port=port, tls_cert_file=str(self.paths["s.pem"]), tls_key_file=str(self.paths["s.key"]),
                                 client_cert_file=str(self.paths["c.pem"]), client_cert_pin=pki.sha256_fingerprint(c_cert),
                                 ia_public_key_files=(str(self.paths["ia.pub"]),), registry_digest_pin=reg.APPROVED_REGISTRY_DIGEST,
                                 db_server="localhost")

    def token(self, tool: str, arguments: dict | None = None, *, decision: str | None = None, now: float | None = None, **over) -> str:
        args = {k: v for k, v in (arguments or {}).items() if v is not None}
        kw = dict(decision_id=decision or "agd-" + __import__("secrets").token_hex(16), capability_id=ia.capability_for_tool(tool), tool=tool,
                  arg_digest=reg.argument_digest(args), registry_version=reg.REGISTRY_VERSION, registry_digest=reg.APPROVED_REGISTRY_DIGEST,
                  principal_ref="sub-" + "3" * 16, now=now if now is not None else time.time())
        kw.update(over)
        return self.signer.sign(**kw)[0]


class SpyRunner:
    def __init__(self, result: dict | None = None, delay: float = 0.0, raises: Exception | None = None) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.result, self.delay, self.raises = result, delay, raises

    async def run(self, tool: str, arguments: dict[str, Any]):
        import asyncio
        self.calls.append((tool, dict(arguments)))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.raises:
            raise self.raises
        return (self.result if self.result is not None else good_result(tool)), {"connections_verified": 1}


def good_result(tool: str) -> dict:
    one = {"diagnostic_name": tool, "status": "ok", "severity": "info", "summary": "No issue found in 3 tables.",
           "evidence": [{"type": "count", "table": "ecom_orders", "count": 3}], "affected_records": ["table:ecom_orders"],
           "observed_value": {"checked": 3}, "expected_value": None, "error_code": None, "recommended_next_step": None,
           "parameters": {}, "notes": [], "evaluated_at": "2026-12-12T00:00:00+00:00"}
    if tool == "run_ecommerce_diagnostics":
        return {"overall_status": "ok", "highest_severity": "info", "counts": {"ok": 1}, "evaluated_at": one["evaluated_at"],
                "results": [one], "ecommerce_summary": {"execution": "complete"}}
    return one


class RunningService:
    """A real uvicorn server with the real TLS context on an ephemeral loopback port, in a thread."""

    def __init__(self, material: Material, runner, *, clock=time.time) -> None:
        self.m = material
        sock = runtime.bind_exclusive("127.0.0.1", 0)
        self.port = sock.getsockname()[1]
        ctx = runtime.build_tls(material.cfg, date.today())
        asgi = runtime.build_asgi(material.cfg, runner=runner, clock=clock)
        self.server = runtime.build_server(material.cfg, asgi, ctx, sock)
        self.thread = threading.Thread(target=lambda: self.server.run(sockets=[sock]), daemon=True)
        self.sock = sock

    def __enter__(self):
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.02)
        raise RuntimeError("service did not start")

    def __exit__(self, *a):
        self.server.should_exit = True
        self.thread.join(5)

    def client(self, *, cert=None, key=None, pinned_server_pem: bytes | None = None, trust_env: bool = False) -> httpx.Client:
        ctx = ia_client_ctx(self.m, cert, key, pinned_server_pem)
        return httpx.Client(base_url=f"https://127.0.0.1:{self.port}", verify=ctx, trust_env=trust_env, follow_redirects=False, timeout=10)


def ia_client_ctx(m: Material, cert=None, key=None, pinned_server_pem=None) -> ssl.SSLContext:
    from app.ecommerce_service import tls
    return tls.client_context(pinned_server_pem or m.server_pem, cert or str(m.paths["c.pem"]), key or str(m.paths["c.key"]))
