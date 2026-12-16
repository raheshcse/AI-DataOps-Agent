"""The human-triggered submit path in the UI: a separate narrow client, fail-closed, never the assistant, never the Gateway."""

import httpx
import pytest

from app.api.v1 import permissions as perm_module
from app.gateway.environments import EnvironmentRegistry
from dashboard import remediation
from dashboard.platform_client import PlatformClient
from dashboard.remediation_submit import TOKEN_MISSING, RemediationSubmitClient, finding_of
from tests.test_gw_remediation_api import ALLOW, KEY, stack  # noqa: F401 - fixture
from tests.api_support import API_TOKENS, api  # noqa: F401 - fixture

FINDING = {"finding_type": "field_value_mismatch", "target_id": "demo-test/orders", "record_key": 9001, "field": "status",
           "observed_value": "paid", "expected_value": "shipped", "incident_id": "inc-x", "investigation_id": "inv-x", "evidence_refs": ["E1"]}


def test_a_draft_carries_a_finding_only_for_a_class_c_request_and_only_its_closed_fields():
    cls_c = remediation.classify("please fix this order")
    card = remediation.draft_card("fix", cls_c, finding={**FINDING, "sql": "DROP TABLE x"})
    assert finding_of(card) is not None and "sql" not in finding_of(card) and card["approval_request_id"] == "" and card["operation_id"] == ""
    assert "cannot submit" in card["submission"] and card["state"] == "DRAFT"
    assert finding_of(remediation.draft_card("fix", cls_c)) is None
    assert "finding" not in remediation.draft_card("approve it", remediation.classify("approve the request"), finding=FINDING)


def test_the_submit_client_fails_closed_without_a_token_and_reaches_only_the_remediation_routes():
    sent = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200, json={})))
    none = RemediationSubmitClient("http://x/api/v1", None, http=http)
    assert none.submit(FINDING).problem.code == TOKEN_MISSING and none.preview(FINDING).problem.code == TOKEN_MISSING and sent == []
    c = RemediationSubmitClient("http://x/api/v1", "t" * 20, http=http)
    with pytest.raises(Exception):
        c._core.request("POST", "/operations", json={})
    with pytest.raises(Exception):
        c._core.request("GET", "/operations/remediation")
    assert sent == []
    assert not hasattr(c, "approve") and not hasattr(c, "execute") and not hasattr(c, "decide")


def test_the_platform_and_assistant_clients_still_have_no_proposal_call():
    client = PlatformClient("http://x/api/v1", "t" * 20)
    assert not any(hasattr(client, n) for n in ("propose", "propose_operation", "submit_remediation", "create_operation", "approve"))


def test_submit_via_the_backend_reaches_pending_approval_and_executes_nothing(stack):
    e, finding = stack
    c = RemediationSubmitClient("http://testserver/api/v1", API_TOKENS["operator"], http=e.client)
    prev = c.preview(finding)
    assert prev.ok and prev.data["proposal"]["changes"][0]["proposed"] == "shipped" and e.services.operations.count() == 0
    got = c.submit(finding)
    assert got.ok and got.data["state"] == "PENDING_APPROVAL" and got.data["approval_request_id"]


def test_a_user_without_the_permission_gets_a_forbidden_problem_not_a_success(api):
    e = api(scenario=None)
    c = RemediationSubmitClient("http://testserver/api/v1", API_TOKENS["viewer"], http=e.client)
    got = c.submit(FINDING)
    assert not got.ok and got.problem.kind == "forbidden"
    from dashboard.chat_view import _problem_text
    assert "not permitted" in _problem_text(got.problem)
