"""Phase 9.9: the deterministic LangGraph workflow through the REAL API route and the real governance, run store and client.
Only the service behind the mTLS client is a stand-in; the production registry is never changed (fixture capabilities, test-only)."""

from __future__ import annotations

import threading
import time

import pytest

from app.agent import investigation_workflow as wf
from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from app.assistant_gov.service import Principal
from app.services.governed_investigations import GovernedPorts
from tests.api_support import api, auth, build_api  # noqa: F401
from tests.test_p93_api import world  # noqa: F401
from tests.test_p96_registry_proposal import fixture_cap  # noqa: F401

URL = "/ecommerce/investigations"
Q = {"question": "Are there orphan references or duplicates?"}
PLAN = ["check_ecommerce_target", "check_referential_integrity", "check_duplicate_keys"]


def post(w, body=Q, role="investigation_runner"):
    return w.api.post(URL, role, json=body)


def test_the_route_runs_the_graph_through_real_admission_authorisation_service_validation_and_storage(world):
    r = post(world)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tools_run"] == PLAN and body["status"] in {"no_issues_found", "issues_found"}
    assert [s["name"] for s in body["stages"]] == list(wf.STAGES) and all(s["status"] != "skipped" for s in body["stages"][:-1])
    assert [c.url.path for c in world.fake.calls] == ["/v1/tools/" + t for t in PLAN]                       # each admitted tool, once
    assert len(body["run_ids"]) == 3 and body["remediation"]["proposed"] is False and body["remediation"]["approval_id"] is None
    for rid in body["run_ids"]:
        assert world.api.get(f"/ecommerce/diagnostics/runs/{rid}", "investigation_runner").json()["status"] == "completed"
    assert all(o.dispatched and o.completed for o in world.gov._open.values())                             # one-shot, completed


def test_only_the_exact_runner_role_and_authenticated_callers_may_use_it(world):
    for role in ("operator", "investigator", "reader", "viewer"):
        assert post(world, role=role).status_code == 403, role
    assert post(world, role=None).status_code == 401 and world.fake.calls == []


def test_the_body_is_validated_and_a_credential_like_question_is_refused_without_any_call(world):
    assert post(world, {"question": ""}).status_code == 422
    assert post(world, {"question": "x", "extra": 1}).status_code == 422
    assert post(world, {"question": "x" * 1001}).status_code == 422
    r = post(world, {"question": "use this password hunter2 to check orders"})
    assert r.status_code == 200 and r.json()["status"] == "refused" and "hunter2" not in r.text and world.fake.calls == []


def test_unregistered_capabilities_mean_nothing_is_admitted_or_run(api, tmp_path, monkeypatch):      # no fixture_cap: the production state
    from tests.test_p93_api import world as _w                                                          # noqa: F401
    pytest.importorskip("langgraph")
    from app.persistence.diagnostic_runs import DiagnosticRunStore
    from app.services.ecommerce_diagnostics import EcommerceDiagnostics
    from app.assistant_gov.service import AssistantGovernance
    from tests.gateway_support import attach_gateway
    from tests.test_p93_api import StoreProbe  # noqa: F401
    a = api()
    attach_gateway(a.services, tmp_path / "ops-gw.sqlite3")
    signer = ia.InvocationSigner.generate()
    gov = AssistantGovernance(a.services.gateway.ledger, StoreProbe(a.services.store), recorder=a.services.recorder, ia_signer=signer)
    a.services.assistant_governance = gov
    store = DiagnosticRunStore(a.services.store.database)
    a.services.diagnostic_runs = store
    a.services.ecommerce_diagnostics = EcommerceDiagnostics(store, gov, None)
    r = a.post(URL, "investigation_runner", json=Q)
    assert r.status_code == 200 and r.json()["status"] == "not_available" and r.json()["tools_run"] == [] and r.json()["run_ids"] == []
    assert store.list_own("investigation_runner.user") == [] and not gov._open


def test_the_route_is_unavailable_when_the_diagnostics_are_not_configured(api):
    a = api()
    a.services.ecommerce_diagnostics = None
    assert a.post(URL, "investigation_runner", json=Q).status_code == 503


@pytest.mark.parametrize("mode,kind", [("down", "service_unavailable"), ("http500", None), ("bad_digest", None), ("wrong_decision", None)])
def test_a_failed_run_is_recorded_reported_as_a_limitation_and_never_as_clean(world, mode, kind):
    world.fake.mode = mode
    body = post(world).json()
    assert body["tools_run"] == [] and body["status"] in {"inconclusive", "not_available"} and body["status"] != "no_issues_found"
    assert any("run failed" in x for x in body["limitations"])
    runs = [world.api.get(f"/ecommerce/diagnostics/runs/{r}", "investigation_runner").json() for r in body["run_ids"]]
    assert runs and all(r["status"] == "failed" and r["error_kind"] for r in runs)
    if kind:
        assert all(r["error_kind"] == kind for r in runs)


def test_a_wait_that_elapses_is_uncertain_no_further_tool_starts_and_the_worker_is_not_claimed_stopped(world):
    world.fake.gate = threading.Event()
    gov, diag = world.gov, world.api.services.ecommerce_diagnostics
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    ports = GovernedPorts(gov, diag, p, wait_seconds=0.3, poll_seconds=0.05)
    try:
        inv = wf.investigate(Q["question"], ports, ports)
        assert inv.status == "uncertain" and inv.tools_run == []
        assert any("UNKNOWN" in x and "may still be executing" in x for x in inv.limitations)
        assert len(ports.run_ids) == 1 and len(world.fake.calls) == 1                                   # nothing further was started
        assert world.api.services.diagnostic_runs.get(ports.run_ids[0], p.subject)["status"] == "running"
        assert inv.remediation["proposed"] is False
    finally:
        world.fake.gate.set()
        time.sleep(0.3)


def test_cancellation_while_a_run_is_in_flight_requests_it_and_reports_it_without_claiming_a_stop(world):
    world.fake.gate = threading.Event()
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    flag = {"on": False}
    ports = GovernedPorts(world.gov, world.api.services.ecommerce_diagnostics, p, wait_seconds=30, poll_seconds=0.05, cancelled=lambda: flag["on"])
    # Cancel only once the dispatched call is really blocked inside the stand-in service. A fixed delay raced with admission under CPU load
    # (the flag could rise before the call was made, giving 0 calls instead of 1); waiting on the event removes the race, not the assertion.
    threading.Thread(target=lambda: (world.fake.entered.wait(30), flag.update(on=True)), daemon=True).start()
    try:
        inv = wf.investigate(Q["question"], ports, ports, cancelled=lambda: flag["on"])
        assert inv.status == "cancelled" and inv.tools_run == [] and len(world.fake.calls) == 1
        row = world.api.services.diagnostic_runs.get(ports.run_ids[0], p.subject)
        assert row["status"] == "running" and row["cancel_requested_at"]
    finally:
        world.fake.gate.set()
        time.sleep(0.3)


def test_cancellation_before_the_next_tool_stops_the_rest_and_keeps_what_completed(world):
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    seen = []
    ports = GovernedPorts(world.gov, world.api.services.ecommerce_diagnostics, p)
    inv = wf.investigate(Q["question"], ports, ports, cancelled=lambda: bool(seen) or seen.append(1) is not None and False)
    assert inv.status == "cancelled" and len(inv.tools_run) == 1 and len(world.fake.calls) == 1
    assert any("Cancelled before" in x for x in inv.limitations)


def test_an_exhausted_time_budget_stops_before_the_next_admission(world):
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    ports = GovernedPorts(world.gov, world.api.services.ecommerce_diagnostics, p)
    ticks = iter([0.0, 0.0, 100.0, 100.0, 100.0, 100.0])
    inv = wf.investigate(Q["question"], ports, ports, deadline_seconds=50, clock=lambda: next(ticks, 100.0))
    assert len(inv.tools_run) == 1 and inv.status in {"inconclusive", "no_issues_found", "issues_found"} and inv.status != "no_issues_found"
    assert any("time budget" in x for x in inv.limitations)


def test_a_refused_admission_means_no_dispatch(world, monkeypatch):
    monkeypatch.setattr(reg, "APPROVED_REGISTRY_DIGEST", "sha256:" + "0" * 64)                          # a stale digest is refused by the real gate
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    ports = GovernedPorts(world.gov, world.api.services.ecommerce_diagnostics, p, registry_digest="sha256:" + "1" * 64)
    inv = wf.investigate(Q["question"], ports, ports)
    assert inv.tools_run == [] and world.fake.calls == [] and inv.status in {"not_available", "inconclusive"}
    assert ports.run_ids == []


def test_the_ports_refuse_a_tool_that_is_not_one_of_the_eight_and_a_non_class_a_capability(world):
    p = Principal("investigation_runner.user", frozenset({"investigation:run"}))
    ports = GovernedPorts(world.gov, world.api.services.ecommerce_diagnostics, p)
    assert ports.vsl_check("run_sql") == (False, "not_a_governed_tool")
    assert ports.vsl_check("check_duplicate_keys") == (True, "class_a_read_only")


def test_there_is_one_orchestration_path_and_no_other_way_to_the_service():
    import inspect
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    src = (root / "app/services/governed_investigations.py").read_text()
    assert "EcommerceServiceClient" not in src and "httpx" not in src and "sqlalchemy" not in src and "pyodbc" not in src
    assert "StateGraph" in (root / "app/agent/investigation_workflow.py").read_text()
    assert "wf.investigate" in (root / "app/api/v1/routes/ecommerce_investigations.py").read_text()
    assert inspect.signature(wf.investigate).parameters["approved"].default == wf.GOVERNED
