"""Assembles the service from a validated configuration: keys, pins, the unchanged guard, the in-process MCP server."""

from __future__ import annotations

import functools
import socket
import ssl
import sys
import time
from pathlib import Path

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg

from . import tls
from .app import EvidenceRecorder, McpToolRunner, create_app
from .config import ServiceConfig, guard_settings
from .replay import ReplayGuard


class StartupError(Exception):
    """Fixed reason; the service refuses to start rather than run degraded."""


def check_registry_pin(cfg: ServiceConfig) -> str:
    if reg.digest() != reg.APPROVED_REGISTRY_DIGEST or cfg.registry_digest_pin != reg.APPROVED_REGISTRY_DIGEST:
        raise StartupError("registry_pin_mismatch")
    return cfg.registry_digest_pin


def load_public_keys(cfg: ServiceConfig):
    try:
        return ia.load_public_keys([Path(p).read_bytes() for p in cfg.ia_public_key_files])
    except (OSError, ValueError, ia.IAError):
        raise StartupError("ia_key_unusable") from None


def pinned_client_pems(cfg: ServiceConfig, today) -> list[bytes]:
    pems = [tls.verify_pin(cfg.client_cert_file, cfg.client_cert_pin)]
    if cfg.client_cert_file_next:
        if cfg.pin_overlap_starts <= today < cfg.pin_overlap_expires:      # the second pin is honoured only inside its overlap window
            pems.append(tls.verify_pin(cfg.client_cert_file_next, cfg.client_cert_pin_next))
    for pem in pems:
        if tls.inspect_certificate(pem)["expired"]:
            raise StartupError("client_certificate_expired")
    return pems


def build_tls(cfg: ServiceConfig, today) -> ssl.SSLContext:
    server_pem = Path(cfg.tls_cert_file).read_bytes()
    info = tls.inspect_certificate(server_pem)
    if info["expired"] or not info["lifetime_ok"]:
        raise StartupError("server_certificate_invalid")
    return tls.server_context(cfg.tls_cert_file, cfg.tls_key_file, pinned_client_pems(cfg, today))


def build_runner(cfg: ServiceConfig, *, connect=None):
    """The existing Ecommerce MCP server around the existing service, with the guard's connection seam fed explicit settings."""
    from app.ecommerce.guard import verified_ecommerce_connection
    from app.ecommerce.service import EcommerceDiagnosticsService
    from app.mcp_server.ecommerce.server import create_ecommerce_server

    inner = connect or functools.partial(verified_ecommerce_connection, settings=guard_settings(cfg))
    recorder = EvidenceRecorder(inner)
    return McpToolRunner(create_ecommerce_server(EcommerceDiagnosticsService(connect=recorder)), recorder)


def build_asgi(cfg: ServiceConfig, *, runner=None, clock=time.time):
    check_registry_pin(cfg)
    return create_app(cfg, public_keys=load_public_keys(cfg), runner=runner or build_runner(cfg), replay=ReplayGuard(clock=clock),
                      boot_ms=int(clock() * 1000), clock=clock, registry_digest=cfg.registry_digest_pin)


def bind_exclusive(host: str, port: int) -> socket.socket:
    """One listener, on the loopback address only. No fallback port. On Windows the address is held exclusively."""
    if host != "127.0.0.1":
        raise StartupError("bind_not_loopback")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)     # type: ignore[attr-defined]
        sock.bind((host, port))
        sock.listen(16)
    except OSError:
        sock.close()
        raise StartupError("bind_failed") from None
    sock.set_inheritable(False)
    return sock


def build_server(cfg: ServiceConfig, asgi, ctx: ssl.SSLContext, sock: socket.socket):
    import uvicorn

    config = uvicorn.Config(asgi, fd=sock.fileno(), log_config=None, access_log=False, server_header=False, date_header=False,
                            http="h11", ws="none", lifespan="off", workers=1, limit_concurrency=8, timeout_keep_alive=5,
                            h11_max_incomplete_event_size=16384, ssl_keyfile=cfg.tls_key_file, ssl_certfile=cfg.tls_cert_file)
    config.load()
    config.ssl = ctx                                   # our own context: TLS 1.3 minimum, client certificate required, pinned trust store
    return uvicorn.Server(config)
