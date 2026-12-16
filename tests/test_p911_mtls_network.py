"""Phase 9.11: mutual TLS proven over a REAL socket against the REAL uvicorn server built by ``runtime.build_server``.

Not an SSLContext property test: every case opens a TCP connection to the listening socket and sends a real HTTP request. Findings:
* The service enforces a client certificate (a client without one is never served an HTTP response).
* With TLS 1.3 the CLIENT-side handshake completes before the server validates the client certificate, so "handshake succeeded" is NOT
  evidence of a bypass; the refusal arrives as an alert on the first read. ``test_a_handshake_only_probe_...`` pins that fact and
  ``test_control_...`` proves the probe would detect a real bypass (a deliberately loose server IS served)."""

from __future__ import annotations

import importlib.util
import socket
import ssl
import sys
from pathlib import Path

import pytest

from app.ecommerce_service import runtime
from tests.p93_support import Material, RunningService, SpyRunner, pki

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ecommerce_mtls_probe", ROOT / "scripts" / "ecommerce_mtls_probe.py")
probe = importlib.util.module_from_spec(_spec)
sys.modules["ecommerce_mtls_probe"] = probe          # a dataclass module loaded by path must be registered
_spec.loader.exec_module(probe)

TOOLS = ("check_ecommerce_target", "check_referential_integrity", "check_delivery_completeness", "check_delivery_timeline",
         "check_missing_values", "check_duplicate_keys", "profile_ecommerce_timestamps", "run_ecommerce_diagnostics")
BAD_REPLY = (b"HTTP/",)


@pytest.fixture
def mat(tmp_path):
    return Material(tmp_path)


@pytest.fixture
def svc(mat):
    spy = SpyRunner()
    with RunningService(mat, spy) as s:
        yield s, spy, mat


def ctx_for(m, *, cert=True, key_pair=None, server_pem=None, maximum=None, minimum=ssl.TLSVersion.TLSv1_3):
    c, k = (key_pair if key_pair else (str(m.paths["c.pem"]), str(m.paths["c.key"]))) if cert else (None, None)
    return probe._client_ctx(server_pem or m.server_pem, cert=c, key=k, minimum=minimum, maximum=maximum)


def get(s, m, path="/healthz", method="GET", **kw):
    req = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\nContent-Length: 0\r\n\r\n".encode()
    return probe.exchange("127.0.0.1", s.port, ctx_for(m, **kw), request=req)


# ------------------------------------------------------------------------------------------------------------- A, B, C, D, E, F
def test_a_no_client_certificate_is_never_served(svc):
    s, spy, m = svc
    r = get(s, m, cert=False)
    assert not r.served_http and r.status is None and r.body == b""
    assert spy.calls == []
    # observed: the client-side TLS 1.3 handshake completes, then the server closes the connection with zero application bytes (an alert or a bare close)
    assert r.status is None and r.body == b"" and (r.error is not None or not r.handshake_completed or r.notes)


def test_a_handshake_only_probe_cannot_tell_a_secured_server_from_a_bypassed_one_so_the_probe_reads_a_reply(svc):
    """The owner's observation ("TLS handshake succeeded without a client certificate") is the TLS 1.3 client-side handshake. It is not a bypass."""
    s, spy, m = svc
    sock = socket.create_connection(("127.0.0.1", s.port), timeout=5)
    try:
        tls = ctx_for(m, cert=False).wrap_socket(sock, server_hostname="127.0.0.1")     # may return normally in TLS 1.3 ...
        completed = True
        tls.sendall(b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        try:
            data = tls.recv(4096)
        except (ssl.SSLError, OSError):
            data = b""                                                                 # ... and the alert arrives on the first read
        tls.close()
    except (ssl.SSLError, OSError):
        completed, data = False, b""
    assert not data.startswith(BAD_REPLY)                                              # whichever way it surfaced, nothing was served
    assert spy.calls == []
    # on this platform the client-side handshake completes; the test does not require it, it only forbids a served reply
    assert completed in (True, False)


def test_control_a_deliberately_loose_server_IS_served_so_the_probe_can_detect_a_bypass(mat, monkeypatch):
    def loose(cfg, today):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(cfg.tls_cert_file, cfg.tls_key_file)
        ctx.verify_mode = ssl.CERT_NONE                                                # NO client certificate required
        return ctx
    monkeypatch.setattr(runtime, "build_tls", loose)
    with RunningService(mat, SpyRunner()) as s:
        r = get(s, mat, cert=False)
        assert r.served_http and r.status == 200                                       # the same probe sees the bypass
        results = probe.run_checks("127.0.0.1", s.port, str(mat.paths["s.pem"]))
    failed = [x for x in results if x["status"] == "FAIL"]
    assert any(x["check"] == "no client certificate is refused" for x in failed)


def test_b_and_e_the_pinned_client_certificate_gets_tls13_and_healthz_200(svc):
    s, spy, m = svc
    r = get(s, m)
    assert r.handshake_completed and r.tls_version == "TLSv1.3" and r.served_http and r.status == 200
    assert b'"status"' in r.body or r.body.strip().startswith(b"{")                  # the real /healthz body, not an error page
    assert r.server_cert_sha256 == pki.sha256_fingerprint(m.server_pem)                # the presented certificate IS the pinned one


def test_c_a_client_certificate_that_is_not_the_pinned_one_is_never_served(svc, tmp_path):
    s, spy, m = svc
    rc, rk = pki.make_self_signed("rogue", client=True)
    (tmp_path / "r.pem").write_bytes(rc); (tmp_path / "r.key").write_bytes(rk)
    r = get(s, m, key_pair=(str(tmp_path / "r.pem"), str(tmp_path / "r.key")))
    assert not r.served_http and r.status is None
    # a certificate that merely LOOKS the same (same subject, different key) is not trusted either
    c2, k2 = pki.make_self_signed("api", client=True)
    (tmp_path / "l.pem").write_bytes(c2); (tmp_path / "l.key").write_bytes(k2)
    assert not get(s, m, key_pair=(str(tmp_path / "l.pem"), str(tmp_path / "l.key"))).served_http
    assert spy.calls == []


def test_d_tls12_is_refused_even_with_the_correct_certificate(svc):
    s, spy, m = svc
    r = get(s, m, maximum=ssl.TLSVersion.TLSv1_2, minimum=ssl.TLSVersion.TLSv1_2)
    assert not r.handshake_completed and not r.served_http                            # a protocol_version failure at the handshake itself
    assert get(s, m, cert=False, maximum=ssl.TLSVersion.TLSv1_2, minimum=ssl.TLSVersion.TLSv1_2).handshake_completed is False


def test_f_a_client_that_pinned_a_different_server_certificate_rejects_this_server(svc):
    s, spy, m = svc
    other, _ = pki.make_self_signed("other", client=False)
    r = get(s, m, server_pem=other)
    assert not r.handshake_completed and "CERTIFICATE_VERIFY_FAILED" in (r.error or "").upper().replace(" ", "_") or "certificate verify failed" in (r.error or "").lower()
    assert not r.served_http


# ---------------------------------------------------------------------------------------------------------------------------- G
def test_g_the_listener_is_bound_to_loopback_only(svc):
    s, spy, m = svc
    assert s.sock.getsockname()[0] == "127.0.0.1"
    # another loopback address does not reach it: the socket is not bound to the wildcard address
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.2", s.port), timeout=2).close()
    with pytest.raises(runtime.StartupError, match="bind_not_loopback"):
        runtime.bind_exclusive("0.0.0.0", 0)
    with pytest.raises(runtime.StartupError, match="bind_not_loopback"):
        runtime.bind_exclusive("::", 0)


# ---------------------------------------------------------------------------------------------------------------------------- H
def _routes(m):
    app = runtime.build_asgi(m.cfg, runner=SpyRunner())
    return sorted(getattr(r, "path") for r in app.routes)


def test_h_no_route_method_or_path_can_bypass_client_certificate_authentication(svc):
    s, spy, m = svc
    assert _routes(m) == ["/healthz", "/v1/tools/{tool}"]
    paths = ["/healthz", "/healthz/", "//healthz", "/", "/docs", "/redoc", "/openapi.json", "/mcp", "/sse", "/metrics", "/v1/tools", "/v1/tools/",
             "/v1/tools/bogus", "/%2e%2e/healthz", "/healthz?x=1", "/admin", "/debug"] + [f"/v1/tools/{t}" for t in TOOLS]
    methods = ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]
    for path in paths:
        for method in methods:
            r = get(s, m, path=path, method=method, cert=False)
            assert not r.served_http, (method, path, r.status)                         # not one status line, not even a 404 or a 405
    assert spy.calls == []
    # with the pinned certificate the surface is exactly the two routes: everything else is 404 and the wrong method is 405
    assert get(s, m, "/docs").status == 404 and get(s, m, "/mcp").status == 404 and get(s, m, "/openapi.json").status == 404
    assert get(s, m, "/healthz", "POST").status == 405


# ----------------------------------------------------------------------------------------------------- the probe the runner uses
def test_the_shipped_probe_passes_a_secured_server_and_never_prints_key_material(svc, capsys):
    s, spy, m = svc
    results = probe.run_checks("127.0.0.1", s.port, str(m.paths["s.pem"]), client_cert=str(m.paths["c.pem"]), client_key=str(m.paths["c.key"]),
                               other_server_pem=pki.make_self_signed("other", client=False)[0])
    assert [r["status"] for r in results] == ["PASS"] * len(results) and len(results) == 5
    unauth = probe.run_checks("127.0.0.1", s.port, str(m.paths["s.pem"]), other_server_pem=pki.make_self_signed("other", client=False)[0])
    assert [r["status"] for r in unauth].count("NOT RUN") == 2 and "FAIL" not in [r["status"] for r in unauth]   # no client key: those two are NOT RUN, never PASS
    blob = repr(results) + repr(unauth)
    assert "PRIVATE KEY" not in blob and m.paths["c.key"].read_text().splitlines()[1][:20] not in blob


def test_the_probe_refuses_any_host_but_loopback_and_never_runs_without_a_service():
    assert probe.main(["--host", "10.0.0.5", "--server-cert", "x.pem"]) == 2
    s = probe.exchange("127.0.0.1", 1, ssl.create_default_context(), timeout=1)
    assert not s.handshake_completed and not s.served_http and s.error                  # nothing listening: a recorded failure, never a PASS
