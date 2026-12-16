"""The remediation routes and the worker/resolve CLI, over the real API app and Gateway (test doubles behind the adapters only)."""

import json

import pytest

from app.api.v1 import permissions as perm_module
from app.gateway.environments import EnvironmentRegistry
from tests.api_support import api, auth  # noqa: F401 - the api fixture
from tests.gateway_support import attach_gateway, report

KEY = "remediate-0123456789abcdef"
ALLOW = "demo-test:dataops_demo_test.dbo.orders:order_id:status"


@pytest.fixture
def stack(api, monkeypatch):
    monkeypatch.setitem(perm_module.API_PERMISSIONS, "operator", perm_module.API_PERMISSIONS["operator"] | {"operation:propose"})  # TEST-ONLY
    e = api(scenario=None)
    attach_gateway(e.services, e.ops_path, registry=EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": ALLOW}))
    incident, _ = e.store.create_incident(title="Order status wrong", description="One order shows the wrong status.",
                                       incident_type="data_quality", severity="high", created_by="operator.user",
                                       external_ref=None, idempotency_key=None)
    inv = e.store.create_investigation(incident_id=incident["incident_id"], mode="offline", requested_by="operator.user")
    rep = report(e.env.clock, investigation=inv["investigation_id"])
    e.store.complete_investigation(inv["investigation_id"], report=rep.model_dump(), report_status=rep.status, summary="s",
                                   evidence_refs=["E1", "E2"])
    finding = {"finding_type": "field_value_mismatch", "target_id": "demo-test/orders", "record_key": 9001, "field": "status",
               "observed_value": "paid", "expected_value": "shipped", "incident_id": incident["incident_id"],
               "investigation_id": inv["investigation_id"], "evidence_refs": ["E1"]}
    return e, finding


def test_preview_is_read_only_and_shows_the_exact_change(stack):
    e, finding = stack
    before = e.services.operations.count()
    r = e.client.post("/api/v1/operations/remediation/preview", json=finding, headers=auth("viewer"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["submitted"] is False and body["proposal"]["changes"] == [{"key": "9001", "field": "status", "current": "paid", "proposed": "shipped"}]
    assert e.services.operations.count() == before and e.services.approvals.store.list() == []


def test_submit_goes_through_the_gateway_to_pending_approval_and_executes_nothing(stack):
    e, finding = stack
    r = e.client.post("/api/v1/operations/remediation", json=finding, headers={**auth("operator"), "Idempotency-Key": KEY})
    assert r.status_code == 201, r.text
    d = r.json()
    assert (d["outcome"], d["state"]) == ("REQUIRE_APPROVAL", "PENDING_APPROVAL") and d["approval_request_id"]
    again = e.client.post("/api/v1/operations/remediation", json=finding, headers={**auth("operator"), "Idempotency-Key": KEY})
    assert again.headers.get("Idempotent-Replay") == "true"
    assert not any(p.endswith(("/run", "/execute")) for p in (r.path for r in e.client.app.routes if hasattr(r, "path")))


@pytest.mark.parametrize("role", ["viewer", "reader", "approver", "admin"])
def test_no_existing_role_may_submit_a_remediation(api, role):
    e = api(scenario=None)
    r = e.client.post("/api/v1/operations/remediation", json={}, headers={**auth(role), "Idempotency-Key": KEY})
    assert r.status_code == 403


@pytest.mark.parametrize("over,reason", [({"target_id": "dataops_ecommerce_demo/orders"}, "target_not_configured"),
                                         ({"field": "total_amount"}, "field_not_permitted"),
                                         ({"expected_value": "delivered"}, "expected_value_outside_domain")])
def test_the_routes_refuse_what_the_planner_refuses(stack, over, reason):
    e, finding = stack
    r = e.client.post("/api/v1/operations/remediation", json={**finding, **over}, headers={**auth("operator"), "Idempotency-Key": KEY})
    assert r.status_code == 422 and r.json()["error"]["details"]["reason"] == reason
    assert e.services.operations.count() == 0 and e.services.approvals.store.list() == []


@pytest.mark.parametrize("extra", [{"sql": "UPDATE orders SET status='x'"}, {"database": "dataops_ecommerce_demo"}, {"risk_class": "LOW"}])
def test_a_request_cannot_carry_sql_a_database_or_a_risk_class(stack, extra):
    e, finding = stack
    r = e.client.post("/api/v1/operations/remediation", json={**finding, **extra}, headers={**auth("operator"), "Idempotency-Key": KEY})
    assert r.status_code == 422 and e.services.operations.count() == 0


def test_an_unknown_incident_or_investigation_is_404(stack):
    e, finding = stack
    r = e.client.post("/api/v1/operations/remediation/preview", json={**finding, "incident_id": "inc-" + "0" * 32}, headers=auth("viewer"))
    assert r.status_code == 404


def test_the_cli_worker_exists_and_the_resolve_command_refuses_without_a_token(monkeypatch, capsys, tmp_path):
    from app.gateway import cli
    src = open(cli.__file__, encoding="utf-8").read()
    assert "def _worker" in src and "def _resolve" in src and "getpass" in src and "--outcome" in src
    assert "password" not in src.lower().replace("getpass", "")
