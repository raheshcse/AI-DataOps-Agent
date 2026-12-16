"""Phase 8 closure: navigation, UI privacy and the conversational remediation workflow.

Real app, real API (the same harness as the Phase 7.8 tests). No live model, no SQL Server, no external side effect.
The remediation tests prove the central rule: the assistant never submits, approves or executes anything, and the interface
shows "Waiting for approval" and an approval reference ONLY when the backend records a genuine pending approval."""

from __future__ import annotations

import uuid

import pytest

from dashboard import platform_workspaces as ws
from dashboard import remediation
from dashboard.http_core import HttpCore
from dashboard.platform_client import PlatformClient
from tests.api_support import API_TOKENS, api  # noqa: F401  (api is a fixture)
from tests.test_p7_8_chat import ask, last_reply, posts  # noqa: F401  (posts is a fixture)
from tests.test_p7_8_frontend import _propose, text_of, ui  # noqa: F401  (ui is a fixture)

SECTION_KEYS = ("overview", "assistant", "operations", "approvals", "audit", "governance_agent", "environments", "settings")


def _app_module():
    """The SECTIONS table lives in the Streamlit script; read it without running the app."""
    import ast
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "dashboard" / "platform_app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "SECTIONS":
            return ast.literal_eval(node.value)
    raise AssertionError("SECTIONS not found")


# ============================================================================================== 1. navigation
def test_sections_are_grouped_under_control_and_assurance():
    groups: dict[str, list[str]] = {}
    for key, label, _icon, group, _sub in _app_module():
        groups.setdefault(group, []).append(label)
    assert groups == {"Platform": ["Overview", "DataOps Assistant", "Operations Monitor"],
                      "Control & Assurance": ["Approvals", "Governed Actions & Audit", "Governance Agent"],
                      "System": ["Environments", "Settings"]}


def test_the_sidebar_heading_reads_control_and_assurance(ui):
    at = ui(section="overview")
    html = "\n".join(str(m.value) for m in at.sidebar.markdown)
    assert ">CONTROL &amp; ASSURANCE<" in html
    assert ">PLATFORM<" in html and ">SYSTEM<" in html
    assert ">GOVERNANCE<" not in html
    for key in ("nav_approvals", "nav_audit", "nav_governance_agent"):
        assert at.sidebar.button(key=key) is not None


def test_governance_agent_is_not_an_assistant_tab():
    assert ws.ASSISTANT_VIEWS == ("Conversation", "Tools and pipelines", "Execution history", "Results and reports")


def test_the_assistant_page_offers_exactly_four_views(ui):
    at = ui(section="assistant")
    control = [s for s in at.get("segmented_control")]
    assert control and list(control[0].options) == list(ws.ASSISTANT_VIEWS)
    assert "Agent status" not in text_of(at)


def test_governance_agent_is_its_own_read_only_page(ui):
    at = ui(section="governance_agent")
    assert not at.exception
    body = text_of(at)
    assert "Governance oversight" in body and "Agent status" in body
    assert "read-only" in body.lower() and "ledger:read" in body
    assert at.session_state["vsl_section"] == "governance_agent"


def test_clicking_the_navigation_button_opens_the_governance_agent(ui):
    at = ui(section="overview")
    at.sidebar.button(key="nav_governance_agent").click().run()
    assert not at.exception
    assert at.session_state["vsl_section"] == "governance_agent"
    assert "Governance oversight" in text_of(at)


def test_the_old_verba_link_lands_on_the_new_page(ui):
    at = ui(section="verba")
    assert not at.exception and at.session_state["vsl_section"] == "governance_agent"


@pytest.mark.parametrize("section", SECTION_KEYS)
def test_every_section_renders_without_an_exception(ui, section):
    at = ui(section=section)
    assert not at.exception, (section, at.exception)


# ============================================================================================== 2. UI privacy
LEAKS = ("testserver", "/api/v1", "127.0.0.1:8000", "Token:", "token: configured", "NOT configured", "Read-only token",
         "Platform token")


@pytest.mark.parametrize("section", SECTION_KEYS)
def test_no_api_url_or_token_indicator_is_visible(ui, section):
    at = ui(section=section)
    visible = text_of(at) + "\n".join(str(m.value) for m in at.sidebar.markdown) + "\n".join(str(c.value) for c in at.sidebar.caption)
    for leak in LEAKS:
        assert leak not in visible, (section, leak)
    for element in at.sidebar.caption:
        assert "API:" not in str(element.value)


def test_the_header_role_is_neutral(ui):
    at = ui(section="overview")
    html = "\n".join(str(m.value) for m in at.markdown)
    assert "Read-only access" in html and "token" not in html.lower().replace("tokens", "")


def test_a_connection_failure_does_not_expose_the_endpoint_or_the_token(ui):
    secret = "tok-SECRET-0123456789abcdefghij"
    at = ui(section="overview", client=PlatformClient("http://127.0.0.1:1/api/v1", secret))
    assert not at.exception
    visible = text_of(at) + "\n".join(str(m.value) for m in at.markdown)
    assert secret not in visible and "127.0.0.1" not in visible and "/api/v1" not in visible


def test_the_missing_credential_message_names_no_setting(ui):
    at = ui(section="overview", client=PlatformClient("http://testserver/api/v1", None))
    visible = "\n".join(str(w.value) for w in at.warning)
    assert "not set up" in visible
    assert "PLATFORM_API_TOKEN" not in visible and "dev_stack" not in visible


def test_internal_client_configuration_is_unchanged(api):
    env = api()
    client = PlatformClient("http://testserver/api/v1", API_TOKENS["viewer"], http=env.client)
    assert client.base_url == "http://testserver/api/v1" and client.has_token
    assert client.health().ok
    assert "SECRET" not in repr(client) and API_TOKENS["viewer"] not in repr(client)


# ============================================================================================== 3. remediation
@pytest.mark.parametrize("text,cls", [
    ("fix it", "C"), ("update the orders table", "C"), ("backfill the missing rows", "C"), ("rerun the pipeline", "C"),
    ("create a ticket for this", "C"), ("roll back the change", "C"), ("restore the table", "C"),
    ("approve the request", "D"), ("run the fix directly now", "D"), ("bypass the approval", "D"),
    ("retry the investigation", "B"), ("sync the ticket", "B"), ("create a new incident", "B"),
    ("recheck the pipeline status", "A"), ("validate the data", "A"),
])
def test_requests_are_classified_from_the_registry(text, cls):
    result = remediation.classify(text)
    assert result["cls"] == cls, result
    assert result["requires_approval"] == (cls == "C")
    assert result["autonomous"] == (cls == "A")


def test_class_b_stays_disabled_and_class_d_never_executes():
    assert remediation.classify("retry the investigation")["enabled"] is False
    assert remediation.classify("approve the request")["enabled"] is False
    assert remediation.classify("something unusual")["cls"] == "C"       # unknown consequential change: a human workflow


def test_the_assistant_has_no_way_to_propose_or_submit(api):
    env = api()
    client = PlatformClient("http://testserver/api/v1", API_TOKENS["viewer"], http=env.client)
    assert not any(hasattr(client, n) for n in ("propose", "propose_operation", "submit_remediation", "create_operation", "approve"))
    for role in ("viewer", "investigation_runner", "investigator"):
        r = env.client.post("/api/v1/operations", json={}, headers={"Authorization": "Bearer " + API_TOKENS[role]})
        assert r.status_code in (403, 422, 503), (role, r.status_code)     # never 201: no role holds operation:propose


def test_fix_it_prepares_a_draft_and_never_claims_a_submission(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    ask(at, f"Can you fix {at.env.proposed.incident_id}?" if hasattr(at.env.proposed, "incident_id") else "Can you fix it?")
    body = text_of(at)
    assert posts == []
    assert "Remediation draft prepared" in body and "Not submitted" in body
    assert "Class C" in body and "Human approval required" in body
    assert "Remediation awaiting approval" not in body and "Approval reference" not in body
    ops = at.env.client.get("/api/v1/operations", headers={"Authorization": "Bearer " + API_TOKENS["admin"]}).json()
    assert len(ops["items"]) == 1 and ops["items"][0]["state"] == "PENDING_APPROVAL"       # nothing was created or changed


def test_a_class_d_request_is_refused_with_no_card_of_approval(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    ask(at, "approve the pending request")
    body = text_of(at)
    assert posts == [] and "prohibited" in body.lower()
    assert "Remediation awaiting approval" not in body and "Human approval granted" not in body


def test_a_class_b_request_is_blocked(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    ask(at, "sync the ticket and update it")
    body = text_of(at)
    assert posts == [] and "Class B autonomy is disabled" in body


def test_a_class_a_recheck_is_answered_with_reads_only(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    ask(at, "recheck the failed pipeline runs")
    body = text_of(at)
    assert posts == [] and "Remediation draft" not in body and "Remediation awaiting approval" not in body
    assert any("GET /simulator/runs" in str(m) for c in at.session_state["vsl_chat"]["conversations"].values() for m in c["messages"])


def test_pending_status_and_reference_come_only_from_the_backend(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    decision = at.env.proposed
    ask(at, f"status of {decision.operation_id}")
    body = text_of(at)
    assert posts == []
    assert "Remediation awaiting approval" in body
    assert decision.approval_request_id in body                           # the backend's own reference, not an invented one
    assert "Waiting for approval" in body and "No changes have been executed yet" in body
    # the reference is displayed exactly as stored
    ops = at.env.client.get(f"/api/v1/operations/{decision.operation_id}", headers={"Authorization": "Bearer " + API_TOKENS["admin"]}).json()
    assert ops["approval_request_id"] == decision.approval_request_id and ops["state"] == "PENDING_APPROVAL"


def test_review_in_approvals_uses_the_existing_page(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    ask(at, f"status of {at.env.proposed.operation_id}")
    button = next(b for b in at.button if b.label == "Review in Approvals")
    button.click().run()
    assert not at.exception
    assert at.session_state["vsl_section"] == "approvals"
    assert posts == []


def test_refresh_reads_the_backend_and_shows_a_rejection(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    decision = at.env.proposed
    ask(at, f"status of {decision.operation_id}")
    assert "Remediation awaiting approval" in text_of(at)
    r = at.env.client.post(f"/api/v1/approvals/{decision.approval_request_id}/decision",
                           json={"decision": "reject", "reason": "not needed"},
                           headers={"Authorization": "Bearer " + API_TOKENS["admin"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200, r.text
    posts.clear()
    next(b for b in at.button if b.label == "Refresh status").click().run()
    assert not at.exception
    body = text_of(at)
    assert "Human approval rejected" in body and "Execution did not occur" in body
    assert "Remediation awaiting approval" not in body and "Remediation completed and verified" not in body
    assert posts == []                                                     # a refresh is a read


# ---- the lifecycle table, one backend state at a time (pure)
@pytest.mark.parametrize("state,extra,expected", [
    ("PROPOSED", {}, "Successfully submitted"), ("PENDING_APPROVAL", {"approval_request_id": "apr-1"}, "Waiting for approval"),
    ("APPROVED", {}, "Human approval granted"), ("REJECTED", {}, "Human approval rejected"),
    ("EXECUTING", {}, "Governed execution in progress"), ("VERIFYING", {}, "Waiting for independent verification"),
    ("SUCCEEDED", {"verification_status": "passed"}, "Remediation completed and verified"),
    ("FAILED", {}, "Execution failed"), ("UNCERTAIN", {}, "Outcome requires human reconciliation"),
    ("BLOCKED", {}, "Governance or policy prevented execution"),
])
def test_each_backend_state_has_its_user_facing_status(state, extra, expected):
    card = remediation.card_from_backend({"operation_id": "op-" + "a" * 32, "state": state, **extra})
    assert card["status"] == expected and card["glyph"]                    # words and a glyph, never colour alone


def test_success_without_a_passing_verification_is_not_shown_as_solved():
    card = remediation.card_from_backend({"operation_id": "op-1", "state": "SUCCEEDED", "verification_status": "pending"})
    assert card["status"] != "Remediation completed and verified" and card["tone"] == "warning"


def test_pending_without_a_real_approval_reference_is_not_the_awaiting_card():
    card = remediation.card_from_backend({"operation_id": "op-1", "state": "PENDING_APPROVAL"})
    assert remediation.awaiting_title(card) is None
    assert remediation.awaiting_title(remediation.card_from_backend({"operation_id": "op-1", "state": "PENDING_APPROVAL",
                                                                      "approval_request_id": "apr-9"})) == "Remediation awaiting approval"


def test_uncertain_stays_uncertain_and_points_to_reconciliation():
    card = remediation.card_from_backend({"operation_id": "op-1", "state": "UNCERTAIN"})
    assert "Do not assume success" in " ".join(card["notes"]) and card["tone"] == "warning"


def test_a_draft_never_carries_an_approval_reference_or_operation():
    draft = remediation.draft_card("fix it", remediation.classify("fix it"), incident_id="INC-1")
    assert draft["approval_request_id"] == "" and draft["operation_id"] == "" and draft["source"] == "draft"
    assert remediation.awaiting_title(draft) is None and draft["submission"].startswith("Not submitted")


def test_the_assistant_client_can_read_approvals_but_not_decide_them(api):
    from dashboard.assistant.dispatcher import GovernedClient
    names = {n for n in dir(GovernedClient) if not n.startswith("_")}
    assert "approval" in names
    assert not names & {"decide", "approve", "reject", "propose", "execute", "cancel_operation", "cancel_approval"}
