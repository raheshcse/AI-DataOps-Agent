"""Phase 9.3: the API side. The route, role rules, owner-only reads, the client's reply verification, and inertness by default.

The Ecommerce capability is a TEST-ONLY fixture (as in test_p93_invocation_auth); the production registry is untouched."""

from __future__ import annotations

import json
import ssl
import threading
import time

import httpx
import pytest

from app.api.v1.permissions import api_permissions
from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from app.assistant_gov import result_contract as rc
from app.assistant_gov.service import AssistantGovernance, StoreProbe
from app.integrations.ecommerce_service_client import EcommerceServiceClient, ServiceError
from app.persistence.diagnostic_runs import DiagnosticRunStore
from app.services.ecommerce_diagnostics import EcommerceDiagnostics
from tests.api_support import api, auth, build_api  # noqa: F401
from tests.gateway_support import attach_gateway
from tests.p93_support import good_result
from tests.test_p93_invocation_auth import CID, TOOL, fixture_cap  # noqa: F401

IDK = {"Idempotency-Key": "k" * 20}


class Fake:
    """A stand-in for the service behind ``httpx.MockTransport``; it verifies the authorisation exactly as the real service does."""

    def __init__(self, signer):
        self.signer, self.calls, self.mode = signer, [], "ok"
        self.gate: threading.Event | None = None            # when set, a call blocks here (a worker that is still running)
        self.entered = threading.Event()
        self.keys = ia.load_public_keys([signer.public_pem()])

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.gate is not None:
            self.entered.set()
            self.gate.wait(20)
        if self.mode == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if self.mode == "down":
            raise httpx.ConnectError("refused", request=request)
        if self.mode == "redirect":
            return httpx.Response(302, headers={"location": "https://evil.example/"})
        if self.mode == "http500":
            return httpx.Response(500, json={"error": "internal_error"})
        if self.mode == "busy":
            return httpx.Response(503, json={"error": "busy"})
        if self.mode == "ia":
            return httpx.Response(403, json={"error": "ia_replayed"})
        tool = request.url.path.rsplit("/", 1)[1]
        args = json.loads(request.content)["arguments"]
        v = ia.verify_token(request.headers["x-invocation-authorisation"], public_keys=self.keys, boot_ms=0)
        ia.verify_binding(v, tool=tool, arguments=args, pinned_registry_digest=reg.APPROVED_REGISTRY_DIGEST)
        result = good_result(tool)
        body = {"v": 1, "service": "ecommerce-diagnostics", "decision_id": v.decision_id, "tool": tool, "invocation_id": v.jti, "result": result,
                "result_digest": rc.result_digest(result), "result_bytes": len(rc.canonical_bytes(result)), "evidence": {"connections_verified": 1}}
        m = self.mode
        if m == "wrong_decision": body["decision_id"] = "agd-" + "0" * 32
        elif m == "wrong_tool": body["tool"] = "check_duplicate_keys"
        elif m == "wrong_invocation": body["invocation_id"] = "0" * 32
        elif m == "bad_digest": body["result_digest"] = "sha256:" + "0" * 64
        elif m == "bad_size": body["result_bytes"] += 1
        elif m == "extra_field": body["debug"] = "x"
        elif m == "sensitive":
            body["result"]["evidence"].append({"ref": "9ef432eb625129730ab3a4c08a0c2c1d"}); body["result_digest"] = rc.result_digest(body["result"])
        elif m == "big":
            body["result"]["notes"] = ["x" * 500] * 140
        elif m == "evidence_secret": body["evidence"] = {"note": "Password=hunter2"}
        return httpx.Response(200, json=body)


@pytest.fixture
def world(tmp_path, api, fixture_cap, monkeypatch):
    monkeypatch.setenv("ASSISTANT_EVENT_CODES_RATIFIED", "1")                # TEST-ONLY
    a = api()
    attach_gateway(a.services, tmp_path / "ops-gw.sqlite3")
    signer = ia.InvocationSigner.generate()
    gov = AssistantGovernance(a.services.gateway.ledger, StoreProbe(a.services.store), recorder=a.services.recorder, ia_signer=signer)
    a.services.assistant_governance = gov
    store = DiagnosticRunStore(a.services.store.database)
    fake = Fake(signer)
    client = EcommerceServiceClient(port=8765, ssl_context=ssl.create_default_context(), transport=httpx.MockTransport(fake.handler))
    a.services.diagnostic_runs = store
    a.services.ecommerce_diagnostics = EcommerceDiagnostics(store, gov, client)
    return type("W", (), {"api": a, "gov": gov, "store": store, "fake": fake, "client": client})


def admit(w, args=None, role="investigation_runner"):
    r = w.api.post("/assistant/invocations/admit", role, json={"capability_id": CID, "arguments": args if args is not None else {"table": "orders"},
                                                                "registry_digest": reg.APPROVED_REGISTRY_DIGEST})
    assert r.status_code == 200 and r.json()["allowed"], r.text
    return r.json()["decision_id"]


def start(w, decision, args=None, role="investigation_runner", headers=IDK, tool=TOOL):
    return w.api.post(f"/ecommerce/diagnostics/{tool}", role, json={"decision_id": decision, "arguments": args if args is not None else {"table": "orders"}},
                      headers=headers)


# ----------------------------------------------------------------------------------------------------- permissions and roles
def test_the_runner_role_holds_investigation_run_and_not_database_read_and_the_other_roles_are_refused(world):
    perms = api_permissions(["investigation_runner"])
    assert "investigation:run" in perms and "database:read" not in perms
    d = admit(world)
    for role in ("operator", "investigator", "reader", "viewer"):
        r = start(world, d, role=role)
        assert r.status_code == 403, (role, r.text)
    assert world.api.get("/ecommerce/diagnostics/runs", "operator").status_code == 403
    assert world.api.post("/ecommerce/diagnostics/runs/dgr-" + "a" * 32 + "/cancel", "operator").status_code == 403
    assert start(world, d, role=None).status_code == 401 and world.fake.calls == []


def test_a_successful_run_is_authorised_dispatched_verified_stored_and_completed(world):
    d = admit(world)
    r = start(world, d)
    assert r.status_code == 202 and r.json()["status"] == "pending" and r.json()["decision_id"] == d
    run = world.api.get(f"/ecommerce/diagnostics/runs/{r.json()['run_id']}", "investigation_runner").json()
    assert run["status"] == "completed" and run["result"]["status"] == "ok" and run["result_digest"] == rc.result_digest(run["result"])
    assert len(world.fake.calls) == 1
    sent = world.fake.calls[0]
    assert sent.url.host == "127.0.0.1" and str(sent.url).startswith("https://") and json.loads(sent.content) == {"arguments": {"table": "orders"}}
    blob = json.dumps(run) + r.text
    assert sent.headers["x-invocation-authorisation"] not in blob
    assert world.gov._open[d].completed                                   # the governance decision was completed by the backend


def test_the_same_idempotency_key_does_not_start_a_second_run(world):
    d = admit(world)
    first = start(world, d); again = start(world, d)
    assert again.status_code == 202 and again.json() == first.json() and again.headers.get("idempotent-replay") == "true"
    assert len(world.fake.calls) == 1 and len(world.store.list_own("investigation_runner.user")) == 1
    conflict = start(world, d, args={"table": "customers"})
    assert conflict.status_code == 409


def test_changed_arguments_an_unknown_decision_and_a_second_dispatch_are_refused_and_the_service_is_never_called(world):
    d = admit(world)
    r = start(world, d, args={"table": "customers"}, headers={"Idempotency-Key": "a" * 20})
    assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == "argument_mismatch"
    r = start(world, "agd-" + "9" * 32, headers={"Idempotency-Key": "b" * 20})
    assert r.status_code == 403 and "unknown_decision" in r.text
    assert start(world, d, headers={"Idempotency-Key": "c" * 20}).status_code == 202            # the exact admission still works once
    again = start(world, d, headers={"Idempotency-Key": "d" * 20})
    assert again.status_code == 403 and "decision_completed" in again.text                      # the backend completed the decision after the run
    assert len(world.fake.calls) == 1


def test_an_admission_of_another_principal_cannot_be_used(world):
    d = admit(world, role="investigation_runner")
    # a different caller with the same role would have another subject; here the admission's subject is simply checked
    rec = world.gov._open[d]
    rec.subject = "someone.else"
    r = start(world, d)
    assert r.status_code == 403 and "principal_mismatch" in r.text and world.fake.calls == []


def test_missing_or_malformed_requests_are_rejected_before_anything_runs(world):
    d = admit(world)
    assert start(world, d, headers={}).status_code == 400                      # an Idempotency-Key is required
    assert world.api.post(f"/ecommerce/diagnostics/{TOOL}", "investigation_runner", json={"decision_id": d, "arguments": {}, "sql": "x"}, headers=IDK).status_code == 422
    assert world.api.post(f"/ecommerce/diagnostics/{TOOL}", "investigation_runner", json={"decision_id": "nope", "arguments": {}}, headers=IDK).status_code == 422
    assert start(world, d, tool="run_sql").status_code in (404, 422)
    assert start(world, d, tool="database_rows").status_code == 404
    assert world.fake.calls == []


# ----------------------------------------------------------------------------------------------------- inert by default
def test_by_default_nothing_is_configured_and_every_route_answers_503(tmp_path, api):
    a = api()
    assert getattr(a.services, "ecommerce_diagnostics", "missing") is None
    r = a.post(f"/ecommerce/diagnostics/{TOOL}", "investigation_runner", json={"decision_id": "agd-" + "1" * 32, "arguments": {}}, headers=IDK)
    assert r.status_code == 503 and "ecommerce_diagnostics_not_configured" in r.text
    assert a.get("/ecommerce/diagnostics/runs", "investigation_runner").status_code == 503


def test_the_container_enables_the_service_only_with_an_explicit_flag_and_complete_files(tmp_path):
    from app.persistence.database import OperationsDatabase
    from app.services.container import Services, _build_ecommerce

    class G:
        def enable_dispatch_authorisation(self, s): self.s = s

    db = OperationsDatabase(tmp_path / "o.sqlite3"); db.migrate()
    for env in ({}, {"ECOMMERCE_SERVICE_ENABLED": "0"}, {"ECOMMERCE_SERVICE_ENABLED": "true"}):
        svc = Services.__new__(Services); svc.notes = {}; svc.assistant_governance = G()
        _build_ecommerce(svc, env, db)
        assert svc.ecommerce_diagnostics is None and svc.diagnostic_runs is not None and not hasattr(svc.assistant_governance, "s")
    svc = Services.__new__(Services); svc.notes = {}; svc.assistant_governance = G()
    _build_ecommerce(svc, {"ECOMMERCE_SERVICE_ENABLED": "1"}, db)                          # enabled but nothing configured: stays off
    assert svc.ecommerce_diagnostics is None and svc.notes["ecommerce_diagnostics"].startswith("unavailable:") and not hasattr(svc.assistant_governance, "s")


def test_with_the_REAL_unratified_gate_no_run_can_start_at_all(tmp_path, api, fixture_cap, monkeypatch):
    monkeypatch.delenv("ASSISTANT_EVENT_CODES_RATIFIED", raising=False)
    a = api()
    attach_gateway(a.services, tmp_path / "ops-gw.sqlite3")
    signer = ia.InvocationSigner.generate()
    gov = AssistantGovernance(a.services.gateway.ledger, StoreProbe(a.services.store), recorder=a.services.recorder, ia_signer=signer)
    a.services.assistant_governance = gov
    store = DiagnosticRunStore(a.services.store.database)
    fake = Fake(signer)
    a.services.ecommerce_diagnostics = EcommerceDiagnostics(store, gov, EcommerceServiceClient(port=8765, ssl_context=ssl.create_default_context(),
                                                                                              transport=httpx.MockTransport(fake.handler)))
    adm = a.post("/assistant/invocations/admit", "investigation_runner", json={"capability_id": CID, "arguments": {"table": "orders"},
                                                                                  "registry_digest": reg.APPROVED_REGISTRY_DIGEST}).json()
    assert adm["allowed"] is False
    r = a.post(f"/ecommerce/diagnostics/{TOOL}", "investigation_runner", json={"decision_id": adm["decision_id"], "arguments": {"table": "orders"}}, headers=IDK)
    assert r.status_code == 403 and fake.calls == [] and store.list_own("investigation_runner.user") == []


# ----------------------------------------------------------------------------------------------------- reply verification
@pytest.mark.parametrize("mode,kind", [("wrong_decision", "identity_mismatch"), ("wrong_tool", "identity_mismatch"), ("wrong_invocation", "identity_mismatch"),
                                       ("bad_digest", "output_rejected"), ("bad_size", "output_rejected"), ("extra_field", "output_rejected"),
                                       ("sensitive", "output_rejected"), ("big", "output_rejected"), ("evidence_secret", "output_rejected"),
                                       ("down", "service_unavailable"), ("redirect", "tool_error"), ("http500", "service_unavailable"),
                                       ("busy", "busy"), ("ia", "authorisation_rejected")])
def test_the_api_verifies_the_service_reply_and_stores_nothing_unverified(world, mode, kind):
    world.fake.mode = mode
    d = admit(world)
    r = start(world, d)
    run = world.api.get(f"/ecommerce/diagnostics/runs/{r.json()['run_id']}", "investigation_runner").json()
    assert run["status"] == "failed" and run["error_kind"] == kind and run["result"] is None and run["result_digest"] is None
    assert "9ef432eb" not in json.dumps(run) and "hunter2" not in json.dumps(run)


def test_the_client_never_uses_the_environment_redirects_or_plain_http(world, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128"); monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:3128")
    c = world.client._http
    assert c._trust_env is False and c.follow_redirects is False and str(c.base_url).startswith("https://127.0.0.1:")
    with pytest.raises(ServiceError):
        world.client.call("run_sql", {}, "t", decision_id="agd-" + "1" * 32, invocation_id="0" * 32)
    from app.integrations import ecommerce_service_client as m
    ctx = m.build_ssl_context.__code__.co_names
    assert "TLSv1_3" in ctx and "check_hostname" in ctx


# ----------------------------------------------------------------------------------------------------- owner-only access, cancel, retention
def test_runs_are_visible_only_to_their_owner(world):
    mine = start(world, admit(world)).json()["run_id"]
    other = world.store.create(decision_id="agd-" + "5" * 32, subject="someone.else", principal_ref="sub-" + "5" * 16, tool=TOOL, arguments={}, arg_digest="sha256:" + "5" * 32)
    assert world.api.get(f"/ecommerce/diagnostics/runs/{other['run_id']}", "investigation_runner").status_code == 404
    assert world.api.post(f"/ecommerce/diagnostics/runs/{other['run_id']}/cancel", "investigation_runner").status_code == 404
    listed = world.api.get("/ecommerce/diagnostics/runs", "investigation_runner").json()
    assert [r["run_id"] for r in listed] == [mine]
    missing = world.api.get("/ecommerce/diagnostics/runs/dgr-" + "e" * 32, "investigation_runner")
    foreign = world.api.get(f"/ecommerce/diagnostics/runs/{other['run_id']}", "investigation_runner")
    assert (foreign.status_code, foreign.json()["error"]["code"]) == (missing.status_code, missing.json()["error"]["code"]) == (404, "run_not_found")
    assert world.store.get(other["run_id"], "someone.else")["status"] == "pending"


def test_cancelling_before_execution_sends_nothing_to_the_service(world):
    d = admit(world)
    from app.assistant_gov.service import Principal
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    run, dispatch = world.api.services.ecommerce_diagnostics.start(p, TOOL, d, {"table": "orders"})
    assert world.store.cancel(run["run_id"], "investigation_runner.user")
    world.api.services.ecommerce_diagnostics.execute(run["run_id"], p, dispatch)
    assert world.fake.calls == [] and world.store.get(run["run_id"], "investigation_runner.user")["error_kind"] == "cancelled"
    assert repr(dispatch) == "<dispatch>"


def test_at_most_two_active_runs_per_principal_through_the_api(world):
    from app.assistant_gov.service import Principal
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    svc = world.api.services.ecommerce_diagnostics
    d1, d2, d3 = admit(world, {"table": "a"}), admit(world, {"table": "b"}), admit(world, {"table": "c"})
    svc.start(p, TOOL, d1, {"table": "a"}); svc.start(p, TOOL, d2, {"table": "b"})
    r = start(world, d3, args={"table": "c"})
    assert r.status_code == 409 and "too_many_active" in r.text
    assert world.gov._open[d3].dispatched is False                              # the one-shot authorisation was not spent


def test_service_down_is_a_failed_run_with_a_stable_kind_and_the_authorisation_is_not_reusable(world):
    world.fake.mode = "down"
    d = admit(world)
    r = start(world, d)
    assert world.api.get(f"/ecommerce/diagnostics/runs/{r.json()['run_id']}", "investigation_runner").json()["error_kind"] == "service_unavailable"
    world.fake.mode = "ok"
    assert start(world, d, headers={"Idempotency-Key": "z" * 20}).status_code == 403                  # a fresh admission is needed
