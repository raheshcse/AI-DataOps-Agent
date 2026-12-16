"""Phase 9.3: the isolated Ecommerce Diagnostics Service. Offline: no SQL Server, a spy runner or the SQLite fixture stands in."""

from __future__ import annotations

import asyncio
import json
import socket
import ssl
import threading
import time

import httpx
import pytest

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from app.assistant_gov import result_contract as rc
from app.ecommerce_service import runtime
from app.ecommerce_service.app import MAX_BODY_BYTES, TOKEN_HEADER, create_app
from app.ecommerce_service.config import ConfigError, ServiceConfig, parse_config_text
from app.ecommerce_service.replay import ReplayError, ReplayGuard
from tests.p93_support import Material, RunningService, SpyRunner, good_result, ia_client_ctx, pki

TOOL = "check_missing_values"


@pytest.fixture
def mat(tmp_path):
    return Material(tmp_path)


def post(c, tool, args, token, **kw):
    headers = {TOKEN_HEADER: token, "content-type": "application/json"} if token else {"content-type": "application/json"}
    return c.post(f"/v1/tools/{tool}", content=json.dumps({"arguments": args}), headers=headers, **kw)


@pytest.fixture
def svc(mat):
    spy = SpyRunner()
    with RunningService(mat, spy) as s:
        yield s, spy, mat


# ----------------------------------------------------------------------------------------------------- routes and mTLS
def test_the_service_has_exactly_two_routes_and_no_mcp_or_tool_list(svc):
    s, spy, m = svc
    with s.client() as c:
        assert c.get("/healthz").json() == {"status": "ok", "service": "ecommerce-diagnostics", "workers": 1}
        for path in ("/mcp", "/sse", "/tools", "/v1/tools", "/docs", "/openapi.json", "/redoc", "/metrics", "/", "/v1/tools/check_missing_values/x"):
            assert c.get(path).status_code in (404, 405), path
        assert c.get("/v1/tools/check_missing_values").status_code == 405
        assert c.post("/healthz").status_code == 405
    assert spy.calls == []
    from starlette.routing import Route
    app = runtime.build_asgi(m.cfg, runner=SpyRunner())
    assert sorted((r.path, tuple(sorted(r.methods - {"HEAD"}))) for r in app.routes if isinstance(r, Route)) == [
        ("/healthz", ("GET",)), ("/v1/tools/{tool}", ("POST",))]


def test_a_valid_authorised_call_runs_the_tool_once_and_returns_a_verified_counts_only_result(svc):
    s, spy, m = svc
    with s.client() as c:
        r = post(c, TOOL, {"table": "ecom_orders"}, m.token(TOOL, {"table": "ecom_orders"}))
    assert r.status_code == 200 and spy.calls == [(TOOL, {"table": "ecom_orders"})]
    body = r.json()
    assert body["tool"] == TOOL and body["result_digest"] == rc.result_digest(body["result"]) and body["result_bytes"] == len(rc.canonical_bytes(body["result"]))
    assert body["evidence"] == {"connections_verified": 1} and len(body["invocation_id"]) == 32


def test_no_client_certificate_wrong_certificate_and_tls12_are_all_refused_at_the_handshake(svc):
    s, spy, m = svc
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.check_hostname = True; ctx.load_verify_locations(cadata=m.server_pem.decode())
    with httpx.Client(base_url=f"https://127.0.0.1:{s.port}", verify=ctx, trust_env=False) as c:
        with pytest.raises((httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)):
            c.get("/healthz")                                                      # no client certificate
    rogue_cert, rogue_key = pki.make_self_signed("rogue", client=True)
    (m.paths["c.pem"].parent / "r.pem").write_bytes(rogue_cert); (m.paths["c.pem"].parent / "r.key").write_bytes(rogue_key)
    with s.client(cert=str(m.paths["c.pem"].parent / "r.pem"), key=str(m.paths["c.pem"].parent / "r.key")) as c:
        with pytest.raises((httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)):
            c.get("/healthz")                                                      # a certificate that is not the pinned one
    old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); old.maximum_version = ssl.TLSVersion.TLSv1_2; old.check_hostname = True
    old.load_verify_locations(cadata=m.server_pem.decode()); old.load_cert_chain(str(m.paths["c.pem"]), str(m.paths["c.key"]))
    with httpx.Client(base_url=f"https://127.0.0.1:{s.port}", verify=old, trust_env=False) as c:
        with pytest.raises((httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)):
            c.get("/healthz")                                                      # TLS 1.2 is not offered
    assert spy.calls == []


def test_a_client_that_pins_a_different_server_certificate_rejects_a_rogue_listener(svc):
    s, spy, m = svc
    other_cert, _ = pki.make_self_signed("other", client=False)
    with s.client(pinned_server_pem=other_cert) as c:
        with pytest.raises(httpx.ConnectError):
            c.get("/healthz")


def test_the_pin_must_match_the_certificate_file(mat, tmp_path):
    from app.ecommerce_service import tls
    with pytest.raises(tls.TlsError, match="certificate_pin_mismatch"):
        tls.verify_pin(str(mat.paths["c.pem"]), "0" * 64)
    with pytest.raises(tls.TlsError, match="certificate_unreadable"):
        tls.verify_pin(str(tmp_path / "missing.pem"), "0" * 64)


def test_certificate_lifetime_and_rotation_facts(mat):
    from datetime import datetime, timedelta, timezone
    from app.ecommerce_service import tls
    info = tls.inspect_certificate(mat.server_pem)
    assert info["lifetime_ok"] and not info["expired"] and not info["rotate_now"] and 89 < info["days_left"] <= 90
    assert tls.inspect_certificate(mat.server_pem, now=datetime.now(timezone.utc) + timedelta(days=61))["rotate_now"]
    assert tls.inspect_certificate(mat.server_pem, now=datetime.now(timezone.utc) + timedelta(days=91))["expired"]
    long_cert, _ = pki.make_self_signed("long", client=False, days=400)
    assert not tls.inspect_certificate(long_cert)["lifetime_ok"]


def test_start_up_refuses_an_expired_or_overlong_server_certificate(tmp_path):
    from datetime import date, datetime, timedelta, timezone
    m = Material(tmp_path)
    old_cert, old_key = pki.make_self_signed("old", client=False, days=1, now=datetime.now(timezone.utc) - timedelta(days=30))
    m.paths["s.pem"].write_bytes(old_cert); m.paths["s.key"].write_bytes(old_key)
    with pytest.raises(runtime.StartupError, match="server_certificate_invalid"):
        runtime.build_tls(m.cfg, date.today())


def test_the_rotation_overlap_honours_a_second_pin_only_inside_its_window(tmp_path):
    from datetime import date, timedelta
    m = Material(tmp_path)
    new_cert, new_key = pki.make_self_signed("api2", client=True)
    nxt = tmp_path / "next.pem"; nxt.write_bytes(new_cert)
    today = date.today()
    cfg = m.cfg.model_copy(update={"client_cert_file_next": str(nxt), "client_cert_pin_next": pki.sha256_fingerprint(new_cert),
                                   "pin_overlap_starts": today, "pin_overlap_expires": today + timedelta(days=14)})
    assert len(runtime.pinned_client_pems(cfg, today)) == 2
    assert len(runtime.pinned_client_pems(cfg, today + timedelta(days=14))) == 1       # expired overlap: the new pin is no longer honoured


def test_overlap_longer_than_14_days_or_half_configured_is_refused(mat):
    from datetime import date, timedelta
    base = dict(port=18765, tls_cert_file="a", tls_key_file="b", client_cert_file="c", client_cert_pin="a" * 64,
                ia_public_key_files=("k",), registry_digest_pin=reg.APPROVED_REGISTRY_DIGEST, db_server="localhost")
    today = date.today()
    ServiceConfig(**base, client_cert_file_next="n", client_cert_pin_next="b" * 64, pin_overlap_starts=today, pin_overlap_expires=today + timedelta(days=14))
    for extra in (dict(client_cert_file_next="n", client_cert_pin_next="b" * 64, pin_overlap_starts=today, pin_overlap_expires=today + timedelta(days=15)),
                  dict(client_cert_file_next="n"), dict(pin_overlap_starts=today)):
        with pytest.raises(Exception):
            ServiceConfig(**base, **extra)


# ----------------------------------------------------------------------------------------------------- authorisation order
def test_every_authorisation_failure_happens_before_the_runner_and_returns_a_fixed_code(svc):
    s, spy, m = svc
    good = {"table": "ecom_orders"}
    cases = {
        "ia_missing": None,
        "ia_malformed": "garbage",
        "ia_unknown_key": "ia-" + "0" * 16 + "." + "e30" + "." + "AA",
        "ia_bad_signature": m.token(TOOL, good)[:-4] + "AAAA",
        "ia_expired": m.token(TOOL, good, now=time.time() - 120),
        "ia_not_yet_valid": m.token(TOOL, good, now=time.time() + 300),
        "ia_tool_mismatch": m.token("check_duplicate_keys", {}),
        "ia_argument_mismatch": m.token(TOOL, {"table": "ecom_customers"}),
        "ia_registry_mismatch": m.token(TOOL, good, registry_digest="sha256:" + "9" * 64),
        "ia_capability_mismatch": m.token(TOOL, good, capability_id="ecommerce.check_duplicate_keys"),
    }
    with s.client() as c:
        for code, token in cases.items():
            r = post(c, TOOL, good, token)
            assert r.status_code == 403 and r.json() == {"error": code}, (code, r.status_code, r.text)
    assert spy.calls == []


def test_a_token_issued_before_the_service_booted_is_refused(mat):
    spy = SpyRunner()
    t0 = time.time()
    with RunningService(mat, spy, clock=lambda: t0 + 100) as s, s.client() as c:
        r = post(c, TOOL, {}, mat.token(TOOL, {}, now=t0 + 99.0, ))        # signed 1 s before the (fake) boot instant
        assert r.status_code in (403,) and spy.calls == []
        assert post(c, TOOL, {}, mat.token(TOOL, {}, now=t0 + 100.5)).status_code == 200


def test_unknown_tools_extra_fields_database_schema_and_sql_arguments_are_rejected_before_authorisation_is_spent(svc):
    s, spy, m = svc
    with s.client() as c:
        tok = m.token(TOOL, {})
        assert post(c, "run_sql", {}, tok).status_code == 404 and post(c, "../etc", {}, tok).status_code == 404
        for args in ({"database": "dataops_sim"}, {"schema": "dbo"}, {"sql": "SELECT 1"}, {"table": 7}, {"table": "x" * 65}, {"table": ["a"]}):
            assert post(c, TOOL, args, tok).status_code == 400, args
        r = c.post(f"/v1/tools/{TOOL}", content=json.dumps({"arguments": {}, "database": "x"}), headers={TOKEN_HEADER: tok, "content-type": "application/json"})
        assert r.status_code == 400
        assert c.post(f"/v1/tools/{TOOL}", content=b"not json", headers={TOKEN_HEADER: tok, "content-type": "application/json"}).status_code == 400
        assert c.post(f"/v1/tools/{TOOL}", content=b"{}", headers={TOKEN_HEADER: tok, "content-type": "text/plain"}).status_code == 400
        assert c.post(f"/v1/tools/{TOOL}", content=b"x" * (MAX_BODY_BYTES + 1), headers={TOKEN_HEADER: tok, "content-type": "application/json"}).status_code == 413
        assert post(c, "check_ecommerce_target", {"table": "ecom_orders"}, tok).status_code == 400    # a tool that takes no arguments
        assert spy.calls == []
        assert post(c, TOOL, {}, tok).status_code == 200          # the token was never spent by any of the rejected requests


def test_a_replayed_token_is_refused_and_a_second_token_for_one_decision_too(svc):
    s, spy, m = svc
    with s.client() as c:
        tok = m.token(TOOL, {})
        assert post(c, TOOL, {}, tok).status_code == 200
        r = post(c, TOOL, {}, tok)
        assert r.status_code == 403 and r.json() == {"error": "ia_replayed"}
        d = "agd-" + "7" * 32
        assert post(c, TOOL, {}, m.token(TOOL, {}, decision=d)).status_code == 200
        assert post(c, TOOL, {}, m.token(TOOL, {}, decision=d)).json() == {"error": "ia_replayed"}
    assert len(spy.calls) == 2


def test_a_failed_invocation_still_consumes_its_authorisation(mat):
    spy = SpyRunner(raises=RuntimeError("boom with secret"))
    with RunningService(mat, spy) as s, s.client() as c:
        tok = mat.token(TOOL, {})
        r = post(c, TOOL, {}, tok)
        assert r.status_code == 502 and r.json() == {"error": "tool_error"} and "secret" not in r.text
        assert post(c, TOOL, {}, tok).json() == {"error": "ia_replayed"}


def test_concurrent_presentations_of_one_token_execute_exactly_once(mat):
    spy = SpyRunner(delay=0.05)
    with RunningService(mat, spy) as s:
        tok = mat.token(TOOL, {})
        out, barrier = [], threading.Barrier(16)

        def go():
            with s.client() as c:
                barrier.wait()
                out.append(post(c, TOOL, {}, tok).status_code)

        ts = [threading.Thread(target=go) for _ in range(16)]
        [t.start() for t in ts]; [t.join() for t in ts]
    assert len(spy.calls) == 1 and out.count(200) == 1 and set(out) <= {200, 403, 503}


def test_a_busy_service_refuses_without_spending_the_token(mat):
    spy = SpyRunner(delay=3.0)
    with RunningService(mat, spy) as s:
        t1, t2 = mat.token(TOOL, {}), mat.token(TOOL, {})
        res = []
        th = threading.Thread(target=lambda: res.append(post(s.client(), TOOL, {}, t1).status_code)); th.start()
        time.sleep(0.5)
        with s.client() as c:
            r = post(c, TOOL, {}, t2)
        assert r.status_code == 503 and r.json() == {"error": "busy"}
        th.join(10)
        with s.client() as c:
            assert post(c, TOOL, {}, t2).status_code == 200            # the refused token was not consumed
    assert res == [200]


def test_replay_guard_capacity_expiry_and_no_eviction_of_live_entries():
    clock = [1000.0]
    g = ReplayGuard(capacity=4, clock=lambda: clock[0])
    for i in range(4):
        g.consume(f"j{i}", f"d{i}", int((clock[0] + 30) * 1000))
    with pytest.raises(ReplayError, match="ia_capacity"):
        g.consume("j9", "d9", int((clock[0] + 30) * 1000))
    assert g.size() == 4                                           # nothing live was evicted to make room
    with pytest.raises(ReplayError, match="ia_replayed"):
        g.consume("j0", "dx", int((clock[0] + 30) * 1000))
    clock[0] += 31
    g.consume("j9", "d9", int((clock[0] + 30) * 1000))             # expired entries are released
    assert g.size() == 1


def test_replay_guard_default_capacity_is_1024_and_threadsafe():
    g = ReplayGuard()
    assert g._capacity == 1024
    wins, barrier = [], threading.Barrier(32)

    def go():
        barrier.wait()
        try:
            g.consume("same", "dec", int((time.time() + 30) * 1000)); wins.append(1)
        except ReplayError:
            pass

    ts = [threading.Thread(target=go) for _ in range(32)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sum(wins) == 1


def test_a_restart_invalidates_earlier_authorisations(mat):
    spy = SpyRunner()
    with RunningService(mat, spy) as s, s.client() as c:
        tok = mat.token(TOOL, {})
        assert post(c, TOOL, {}, tok).status_code == 200
    time.sleep(1.1)
    with RunningService(mat, spy, clock=lambda: time.time() + 1) as s2, s2.client() as c:       # a "new boot" later than the token's issue time
        assert post(c, TOOL, {}, tok).status_code == 403
    assert len(spy.calls) == 1


# ----------------------------------------------------------------------------------------------------- outputs
@pytest.mark.parametrize("bad,reason", [
    ({"customer_id": "9ef432eb625129730ab3a4c08a0c2c1d"}, "sensitive_column_value"),
    ({"ref": "9ef432eb625129730ab3a4c08a0c2c1d"}, "sensitive_string"),
    ({"note": "contact a.person@example.com"}, "sensitive_string"),
    ({"note": "Server=x;Password=y"}, "sensitive_string"),
    ({"note": "RAHESHLAPTOP\\dq_reader"}, "sensitive_string"),
    ({"review_comment_message": "great product"}, "sensitive_column_value"),
    ({"geolocation_lat": "-23.5"}, "sensitive_column_value"),
    ({"password": 1}, "key_invalid"),
    ({"min": 3}, "aggregate_outside_timestamp_profile"),
])
def test_unexpected_raw_values_make_the_whole_result_output_rejected(mat, bad, reason):
    res = good_result(TOOL); res["evidence"].append(bad)
    spy = SpyRunner(result=res)
    with RunningService(mat, spy) as s, s.client() as c:
        r = post(c, TOOL, {}, mat.token(TOOL, {}))
    assert r.status_code == 502 and r.json() == {"error": "output_rejected"} and "example.com" not in r.text
    with pytest.raises(rc.ResultRejected) as e:
        rc.validate_result(TOOL, res)
    assert e.value.reason == reason


def test_result_shape_size_and_table_tag_rules():
    ok = good_result(TOOL); rc.validate_result(TOOL, ok)
    for mutate, reason in ((lambda r: r.update(extra=1), "result_shape"), (lambda r: r.update(status="great"), "result_enum"),
                           (lambda r: r.update(affected_records=["customer:abc"]), "affected_records_not_table_tags"),
                           (lambda r: r.update(error_code="lower"), "error_code_invalid"),
                           (lambda r: r["evidence"].append({"x": "y" * 70000}), "too_large"),
                           (lambda r: r.update(notes=[float("nan")]), "not_serialisable")):
        bad = good_result(TOOL); mutate(bad)
        with pytest.raises(rc.ResultRejected) as e:
            rc.validate_result(TOOL, bad)
        assert e.value.reason == reason
    with pytest.raises(rc.ResultRejected):
        rc.validate_result("run_ecommerce_diagnostics", good_result(TOOL))
    rc.validate_result("run_ecommerce_diagnostics", good_result("run_ecommerce_diagnostics"))


def test_the_service_enforces_its_configured_result_limit(mat):
    cfg = mat.cfg.model_copy(update={"result_limit_bytes": 1024})
    res = good_result(TOOL); res["notes"] = ["x" * 500, "y" * 500, "z" * 500]
    app = create_app(cfg, public_keys=ia.load_public_keys([mat.signer.public_pem()]), runner=SpyRunner(result=res), boot_ms=0)
    from starlette.testclient import TestClient
    r = TestClient(app).post(f"/v1/tools/{TOOL}", content=json.dumps({"arguments": {}}),
                             headers={TOKEN_HEADER: mat.token(TOOL, {}), "content-type": "application/json"})
    assert r.status_code == 502 and r.json() == {"error": "output_rejected"}


def test_min_max_is_only_ever_reported_for_the_approved_timestamp_columns():
    from app.ecommerce import diagnostics as dx
    assert {t: frozenset(c) for t, c in dx.TIMESTAMP_COLUMNS.items()} == rc.APPROVED_TIMESTAMP_COLUMNS
    import re
    src = open(dx.__file__, encoding="utf-8").read()
    assert len(re.findall(r"\bM(?:IN|AX)\(", src)) == 2 and "TIMESTAMP_COLUMNS" in src                      # the single reviewed site, fed only by that constant
    for table, cols in dx.TIMESTAMP_COLUMNS.items():
        assert all(re.search(r"(timestamp|_at|_date)$", c) for c in cols), table
    ok = {"type": "timestamp_range", "table": "ecom_orders", "column": "order_purchase_timestamp", "min": "2016-09-04T21:15:19", "max": None}
    res = good_result(TOOL); res["evidence"] = [ok]; rc.validate_result(TOOL, res)
    for bad, reason in (({**ok, "column": "customer_id"}, "timestamp_column_not_approved"), ({**ok, "table": "ecom_customers"}, "timestamp_column_not_approved"),
                        ({**ok, "min": "9ef432eb625129730ab3a4c08a0c2c1d"}, "sensitive_string"), ({**ok, "max": "not a date"}, "aggregate_not_a_timestamp"),
                        ({**ok, "extra": 1}, "timestamp_profile_shape")):
        res["evidence"] = [bad]
        with pytest.raises(rc.ResultRejected) as e:
            rc.validate_result(TOOL, res)
        assert e.value.reason == reason


def test_every_real_tool_result_of_the_fixture_database_passes_the_contract():
    from mcp import Client
    from app.ecommerce.service import EcommerceDiagnosticsService
    from app.mcp_server.ecommerce.server import create_ecommerce_server
    from tests.ecommerce_support import SECRET_VALUES, make_db, sqlite_connect

    async def go():
        srv = create_ecommerce_server(EcommerceDiagnosticsService(connect=sqlite_connect(make_db())))
        async with Client(srv) as c:
            return {t: (await c.call_tool(t, {})).structured_content for t in ia.ECOMMERCE_TOOLS}

    for tool, data in asyncio.run(go()).items():
        rc.validate_result(tool, data)
        assert not any(v in json.dumps(data) for v in SECRET_VALUES)


def test_the_real_runner_end_to_end_through_the_sqlite_fixture_and_the_unchanged_server(mat):
    from tests.ecommerce_support import make_db, sqlite_connect
    runner = runtime.build_runner(mat.cfg, connect=sqlite_connect(make_db()))
    with RunningService(mat, runner) as s, s.client() as c:
        r = post(c, "check_missing_values", {"table": "ecom_customers"}, mat.token("check_missing_values", {"table": "ecom_customers"}))
        assert r.status_code == 200, r.text
        body = r.json()
        rc.validate_result("check_missing_values", body["result"])
        assert body["evidence"]["connections_verified"] >= 1 and body["evidence"]["verification"].get("verified") is True
        bad = post(c, "check_missing_values", {"table": "not_a_table"}, mat.token("check_missing_values", {"table": "not_a_table"}))
        assert bad.status_code == 502 and bad.json() == {"error": "tool_error"}        # the MCP schema's own enum refuses it; no result


def test_a_guard_refusal_is_returned_as_a_counts_only_error_result_not_as_success(mat):
    from contextlib import contextmanager
    from app.ecommerce.guard import GuardRefusal

    @contextmanager
    def refuse(**kw):
        raise GuardRefusal("connection_failed", "x")
        yield
    runner = runtime.build_runner(mat.cfg, connect=refuse)
    with RunningService(mat, runner) as s, s.client() as c:
        r = post(c, TOOL, {}, mat.token(TOOL, {}))
    assert r.status_code == 200 and r.json()["result"]["status"] == "error" and r.json()["result"]["error_code"] == "ECOM-GUARD-REFUSED"
    assert r.json()["evidence"] == {"connections_verified": 0}


# ----------------------------------------------------------------------------------------------------- config
def test_the_service_config_accepts_no_secret_field_and_no_sql_authentication():
    base = "\n".join(["tls_cert_file=a", "tls_key_file=b", "client_cert_file=c", "client_cert_pin=" + "a" * 64, "ia_public_key_files=k",
                      "registry_digest_pin=" + reg.APPROVED_REGISTRY_DIGEST, "db_server=localhost"])
    cfg = parse_config_text(base)
    assert cfg.host == "127.0.0.1" and cfg.port == 8765 and cfg.workers == 1 and cfg.result_limit_bytes == 65536 and cfg.db_trust_server_certificate is False
    for extra in ("openai_api_key=sk-x", "db_password=x", "db_user=sa", "db_auth_mode=sql", "database_url=x", "host=0.0.0.0", "workers=2", "db_name=dataops_sim",
                  "tools=run_sql", "port=80", "ia_lifetime_seconds=61", "result_limit_bytes=70000"):
        with pytest.raises(ConfigError) as e:
            parse_config_text(base + "\n" + extra)
        assert str(e.value).startswith("invalid configuration:") and extra.split("=")[1] not in str(e.value)
    with pytest.raises(ConfigError):
        parse_config_text(base + "\ndb_server=other")                     # duplicate key
    with pytest.raises(ConfigError):
        parse_config_text(base.replace("client_cert_pin=" + "a" * 64, "client_cert_pin=nothex"))


def test_a_configuration_error_never_contains_the_offending_value():
    with pytest.raises(ConfigError) as e:
        parse_config_text("openai_api_key=sk-SUPERSECRET")
    assert "SUPERSECRET" not in str(e.value)


def test_the_registry_pin_must_match_the_shipped_registry(mat):
    runtime.check_registry_pin(mat.cfg)
    with pytest.raises(runtime.StartupError, match="registry_pin_mismatch"):
        runtime.check_registry_pin(mat.cfg.model_copy(update={"registry_digest_pin": "sha256:" + "1" * 64}))


def test_binding_is_loopback_only_and_has_no_fallback_port():
    with pytest.raises(runtime.StartupError, match="bind_not_loopback"):
        runtime.bind_exclusive("0.0.0.0", 0)
    a = runtime.bind_exclusive("127.0.0.1", 0)
    try:
        port = a.getsockname()[1]
        with pytest.raises(runtime.StartupError, match="bind_failed"):
            runtime.bind_exclusive("127.0.0.1", port)                    # the port is taken: fail, never pick another
    finally:
        a.close()


def test_the_client_context_is_tls13_only_with_hostname_checking(mat):
    ctx = ia_client_ctx(mat)
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3 and ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
