"""Assistant integration: stored data-quality evidence -> structured finding -> preview -> submit for approval (OFFLINE, simulated)."""

import pytest

from app.agent.models import EvidenceItem
from app.api.v1 import permissions as perm_module
from app.gateway.environments import EnvironmentRegistry
from dashboard import chat_engine, remediation
from dashboard.remediation_submit import finding_of
from tests.api_support import api, auth  # noqa: F401 - the api fixture
from tests.gateway_support import attach_gateway, report

KEY = "findings-0123456789abcdef"
ALLOW = "sim-test:dataops_sim_test.dbo.orders:order_id:total_amount"
ROWS = [{"order_id": 174, "source_event_id": "SCN2-0001", "total_amount": "650.92", "items_total": "640.92", "difference": "10.00"},
        {"order_id": 175, "source_event_id": "SCN2-0002", "total_amount": "464.65", "items_total": "454.65", "difference": "10.00"},
        {"order_id": 176, "source_event_id": "SCN2-0003", "total_amount": "1334.29", "items_total": "1324.29", "difference": "10.00"}]


def _entry(rows):
    return {"type": "rule_result", "rule_name": "order_total_matches_line_items", "outcome": "fail", "rows": rows,
            "rows_total": len(rows), "rows_truncated": False}


def _make(e, rows):
    incident, _ = e.store.create_incident(title="Order totals wrong", description="Order totals differ from their line items.",
                                          incident_type="data_quality", severity="high", created_by="operator.user",
                                          external_ref=None, idempotency_key=None)
    inv = e.store.create_investigation(incident_id=incident["incident_id"], mode="offline", requested_by="operator.user")
    rep = report(e.env.clock, investigation=inv["investigation_id"])
    ev = EvidenceItem(evidence_id="E1", call_id="c1", tool="diagnose_data_quality", status="issue_detected", severity="high", summary="s",
                      digest={"evidence": [_entry(rows)]}, collected_at=e.env.clock.now.isoformat())
    rep = rep.model_copy(update={"evidence": [ev, rep.evidence[1]]})
    e.store.complete_investigation(inv["investigation_id"], report=rep.model_dump(), report_status=rep.status, summary="s", evidence_refs=["E1"])
    return incident["incident_id"]


@pytest.fixture
def stack(api, monkeypatch):
    monkeypatch.setitem(perm_module.API_PERMISSIONS, "operator", perm_module.API_PERMISSIONS["operator"] | {"operation:propose"})  # TEST-ONLY
    e = api(scenario=None)
    attach_gateway(e.services, e.ops_path, registry=EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": ALLOW}))
    return e, _make(e, ROWS)


def test_the_backend_derives_structured_findings_from_the_stored_diagnostic_evidence(stack):
    e, incident = stack
    r = e.client.get(f"/api/v1/incidents/{incident}/remediation-findings", headers=auth("viewer"))
    assert r.status_code == 200, r.text
    found = r.json()["findings"]
    assert [f["record_key"] for f in found] == ["174", "175", "176"] and r.json()["submitted"] is False
    assert found[0]["target_id"] == "sim-test/orders" and found[0]["field"] == "total_amount"
    assert (found[0]["observed_value"], found[0]["expected_value"]) == ("650.92", "640.92") and found[0]["evidence_refs"] == ["E1"]
    assert e.services.operations.count() == 0 and e.services.approvals.store.list() == []


def test_detect_explain_preview_submit_stops_at_pending_approval_and_executes_nothing(stack):
    e, incident = stack
    finding = e.client.get(f"/api/v1/incidents/{incident}/remediation-findings", headers=auth("viewer")).json()["findings"][0]
    pre = e.client.post("/api/v1/operations/remediation/preview", json=finding, headers=auth("viewer"))
    assert pre.status_code == 200 and pre.json()["proposal"]["changes"] == [{"key": "174", "field": "total_amount", "current": "650.92", "proposed": "640.92"}]
    assert e.services.operations.count() == 0
    r = e.client.post("/api/v1/operations/remediation", json=finding, headers={**auth("operator"), "Idempotency-Key": KEY})
    assert r.status_code == 201 and (r.json()["outcome"], r.json()["state"]) == ("REQUIRE_APPROVAL", "PENDING_APPROVAL")
    assert e.services.operations.get(r.json()["operation_id"])["execution_status"] == "not_run"


def test_a_viewer_cannot_submit_and_the_findings_route_is_read_only(stack):
    e, incident = stack
    finding = e.client.get(f"/api/v1/incidents/{incident}/remediation-findings", headers=auth("viewer")).json()["findings"][0]
    assert e.client.post("/api/v1/operations/remediation", json=finding, headers={**auth("viewer"), "Idempotency-Key": KEY}).status_code == 403
    assert e.client.post(f"/api/v1/incidents/{incident}/remediation-findings", headers=auth("operator")).status_code in (404, 405)


def test_truncated_evidence_yields_no_findings_and_an_unknown_incident_is_404(api):
    e = api(scenario=None)
    attach_gateway(e.services, e.ops_path, registry=EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": ALLOW}))
    incident = _make(e, ROWS)
    inv = e.store.latest_completed_investigation(incident)
    assert inv is not None
    truncated = _make(e, ROWS[:1] + ["…2 more of 3"])
    r = e.client.get(f"/api/v1/incidents/{truncated}/remediation-findings", headers=auth("viewer"))
    assert r.status_code == 200 and r.json()["findings"] == []
    assert e.client.get("/api/v1/incidents/inc-" + "0" * 32 + "/remediation-findings", headers=auth("viewer")).status_code == 404


def test_the_assistant_draft_carries_the_finding_the_person_named_or_the_only_one():
    found = [{"finding_type": "field_value_mismatch", "record_key": k} for k in ("174", "175", "176")]
    assert remediation.pick_finding(found, "please fix order 175")["record_key"] == "175"
    assert remediation.pick_finding(found, "please fix the totals") is None            # several and none named: never guess
    assert remediation.pick_finding(found[:1], "fix the total")["record_key"] == "174"
    assert remediation.pick_finding(found, "fix order 17") is None                     # no partial-number match
    assert remediation.pick_finding(None, "fix") is None


def test_the_assistant_attaches_the_structured_finding_through_read_only_calls_only(stack):
    e, incident = stack
    seen = []

    class Res:
        def __init__(self, data):
            self.ok, self.data = True, data

    class Client:
        def incident_report(self, i):
            return ("report", i)

        def remediation_findings(self, i):
            return ("findings", i)

    def calls(label, what):
        seen.append(label)
        if what[0] == "report":
            return Res({"report": {"summary": "totals differ", "evidence": [{"evidence_id": "E1"}], "recommended_next_steps": ["correct the total"]}})
        body = e.client.get(f"/api/v1/incidents/{what[1]}/remediation-findings", headers=auth("viewer")).json()
        return Res(body)

    class Intent:
        subject, note = incident, ""

    class Listing:
        ok, data = True, [{"incident_id": incident}]

    reply = chat_engine._refuse_action(Client(), Intent(), calls, message="please correct the total of order 175", hints=(), incident_listing=Listing())
    card = next(b for b in reply.blocks if b.get("type") == "remediation")
    assert finding_of(card)["record_key"] == "175" and card["state"] == "DRAFT" and card["approval_request_id"] == ""
    assert seen == [f"GET /incidents/{incident}/report", f"GET /incidents/{incident}/remediation-findings"]
