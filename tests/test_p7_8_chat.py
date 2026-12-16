"""Phase 7.8: the DataOps Assistant. Real messages through the real app over the real API (no mocks of the backend)."""

from __future__ import annotations

import pytest

from dashboard import chat_engine, chat_router as router
from dashboard.http_core import HttpCore
from tests.api_support import API_TOKENS, api  # noqa: F401  (api is a fixture)
from tests.test_p7_8_frontend import _propose, text_of, ui  # noqa: F401  (ui is a fixture)


def ask(at, message: str):
    at.chat_input[0].set_value(message).run()
    assert not at.exception, at.exception
    return at


def last_reply(at) -> str:
    bubbles = [m for m in at.chat_message if m.name == "assistant"]
    assert bubbles, "no assistant message was rendered"
    out = []
    for element in bubbles[-1].markdown:
        out.append(str(element.value))
    return "\n".join(out)


@pytest.fixture
def posts(monkeypatch):
    """Every non-GET request the interface sends, recorded while the real request still goes through."""
    sent = []
    original = HttpCore.request

    def spy(self, method, path, **kw):
        if method.upper() != "GET" and not str(path).startswith("/assistant/invocations/"):
            # Phase 8.6: the admit/complete relays are governance bookkeeping (they change no platform data), counted separately
            sent.append((method.upper(), path))
        return original(self, method, path, **kw)

    monkeypatch.setattr(HttpCore, "request", spy)
    return sent


def _incident(env):
    incident, _ = env.store.create_incident(title="Duplicate orders", description="Orders appear twice.",
                                            incident_type="data_quality", severity="high", created_by="operator.user",
                                            external_ref=None, idempotency_key=None)
    env.incident_id = incident["incident_id"]


# ------------------------------------------------------------------------------------------------ router (pure)
def test_every_suggested_prompt_routes_to_a_real_capability():
    from dashboard.chat_view import suggested_prompts
    prompts = suggested_prompts()
    assert len(prompts) >= 6
    for prompt in prompts:
        assert router.route(prompt).kind not in (router.UNKNOWN, router.SQL_REQUEST, router.ACTION_REQUEST), prompt


@pytest.mark.parametrize("text", ["SELECT * FROM orders", "update orders set status = 'x' where id = 1",
                                  "please DROP TABLE customers", "delete from invoices"])
def test_sql_is_never_accepted(text):
    assert router.route(text).kind == router.SQL_REQUEST


@pytest.mark.parametrize("text", ["approve request A-1", "fix the duplicate orders", "re-run the nightly pipeline",
                                  "execute the recovery", "roll back the update", "reject it"])
def test_requests_to_change_something_are_recognised_only_to_be_refused(text):
    assert router.route(text).kind == router.ACTION_REQUEST


def test_an_identifier_counts_only_if_the_backend_listed_it():
    assert router.route("investigate INC-9999999").kind == router.INCIDENTS            # unknown id: no guess
    assert router.route("investigate inc-abc123", incidents=["INC-ABC123"]).subject == "INC-ABC123"
    assert not any(k in router.__dict__ for k in ("execute", "approve", "propose_action"))


def test_no_router_or_engine_intent_executes_anything():
    names = {kind for kind in chat_engine._HANDLERS}
    assert not {n for n in names if any(w in n for w in ("execute", "approve", "decide", "propose_op", "verify"))}


# ------------------------------------------------------------------------------------------------ the real app
def test_the_composer_history_and_suggestions_are_present(ui):
    at = ui(section="assistant")
    assert not at.exception
    assert len(at.chat_input) == 1
    body = text_of(at)
    assert "What would you like to know?" in body and "New conversation" in body
    assert "Which pipelines exist?" in body                       # suggested prompts come from real capabilities
    assert "No streaming" in body                                  # the screen does not pretend to stream


def test_a_message_reaches_the_backend_and_the_answer_comes_from_it(ui, posts):
    at = ui(section="assistant")
    ask(at, "Which pipelines exist?")
    users = [m for m in at.chat_message if m.name == "user"]
    assert users and "Which pipelines exist?" in str(users[0].markdown[0].value)
    reply = last_reply(at)
    assert "pipeline(s)" in reply
    assert posts == []                                             # a read question sends no state-changing request
    assert any(e.label.startswith("Backend calls") for e in at.expander)
    assert "GET /simulator/pipelines" in str([m for c in at.session_state["vsl_chat"]["conversations"].values()
                                             for m in c["messages"]])


def test_a_suggested_prompt_button_submits_a_real_message(ui):
    at = ui(section="assistant")
    at.button(key="chat_suggest_0").click().run()
    assert not at.exception
    assert [m for m in at.chat_message if m.name == "user"]
    assert [m for m in at.chat_message if m.name == "assistant"]


def test_sql_is_refused_and_nothing_is_sent(ui, posts):
    at = ui(section="assistant")
    ask(at, "SELECT * FROM orders WHERE id = 1")
    assert "do not accept, generate or run SQL" in last_reply(at) or "No SQL here" in text_of(at)
    assert posts == []
    assert "GET /simulator" not in text_of(at)                     # it did not even route to a data endpoint


def test_an_action_request_is_refused_and_never_executed(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    ask(at, "approve the pending request and run the update")
    assert posts == []
    assert "Not an action I can take" in text_of(at)
    ops = at.env.client.get("/api/v1/operations", headers={"Authorization": "Bearer " + API_TOKENS["admin"]})
    assert ops.json()["items"][0]["state"] == "PENDING_APPROVAL"   # untouched


def test_an_operation_awaiting_approval_is_not_shown_as_done(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    op_id = at.env.proposed.operation_id if hasattr(at.env.proposed, "operation_id") else None
    assert op_id, "the proposal created no operation"
    ask(at, f"status of {op_id}")
    body = text_of(at)
    assert "Human approval required" in body
    assert "Verification completed" not in body
    assert posts == []


def test_pending_approvals_are_listed_and_decisions_are_left_to_the_approvals_section(ui, posts):
    at = ui(role="admin", section="assistant", prepare=_propose)
    ask(at, "What is waiting for approval?")
    assert "waiting for a human decision" in last_reply(at)
    assert posts == []
    at.button(key="chat_go_1").click().run()                       # the Open button navigates, it does not decide
    assert at.session_state["vsl_section"] == "approvals"
    assert posts == []


def test_investigating_an_incident_starts_the_real_agent_once_and_does_not_claim_a_fix(ui, posts):
    at = ui(role="viewer", investigate_role="investigation_runner", section="assistant", prepare=_incident)
    at.session_state["vsl_chat_poll_seconds"] = 30.0
    ask(at, f"Investigate incident {at.env.incident_id}")
    assert [p for p in posts if p[1].endswith("/investigations")] == [("POST", f"/incidents/{at.env.incident_id}/investigations")]
    body = text_of(at)
    assert "Investigation" in body and "POST /incidents/" in body
    assert "no governed action exists" in body or "in progress" in body
    assert "Verification completed" not in body                    # the report is a recommendation, not a fix
    assert "Recovery completed" not in body and "has been fixed" not in body.lower()


def test_a_token_without_permission_gets_the_backends_refusal_not_a_fake_investigation(ui, posts):
    at = ui(role="viewer", investigate_role="viewer", section="assistant", prepare=_incident)  # a token WITHOUT investigation:run
    ask(at, f"investigate incident {at.env.incident_id}")
    assert "Permission refused by the backend" in text_of(at)
    rows = at.env.client.get(f"/api/v1/incidents/{at.env.incident_id}/investigations",
                             headers={"Authorization": "Bearer " + API_TOKENS["admin"]})
    assert rows.json() == []                                       # nothing was started


def test_a_backend_refusal_on_a_read_is_shown_as_an_error_not_as_empty_data(ui):
    at = ui(role="investigator", section="assistant")              # investigator may not list approvals
    ask(at, "What is waiting for approval?")
    body = text_of(at)
    assert "The approval queue unavailable" in body or "approval queue unavailable" in body.lower()
    assert "does not hold the permission" in body                  # the backend's refusal, explained
    assert "Nothing is waiting for approval" not in body           # a refusal is never rendered as an empty queue


def test_new_conversation_keeps_the_old_one_and_clears_the_thread(ui):
    at = ui(section="assistant")
    ask(at, "Which pipelines exist?")
    at.button(key="chat_new").click().run()
    assert not at.exception
    assert not [m for m in at.chat_message]
    assert len(at.session_state["vsl_chat"]["conversations"]) == 2
    assert "Which pipelines exist?" in str([o for r in at.radio for o in r.options] + [r.label for r in at.radio])


def test_the_other_assistant_views_still_hold_the_old_dashboard(ui):
    for view, expect in (("Tools and pipelines", "Pipelines and data quality"), ("Execution history", "Proposed remediation"),
                         ("Results and reports", "Results and reports")):
        at = ui(section="assistant")
        at.session_state["assistant_view"] = view
        at.run()
        assert not at.exception, (view, at.exception)
        assert expect in text_of(at), view


def test_legacy_deep_links_open_the_right_view(ui):
    for legacy, section, key, view in (("dataops", "assistant", "assistant_view", "Tools and pipelines"),
                                       ("verification", "operations", "operations_view", "Verification"),
                                       ("ledger", "audit", "audit_view", "VerbaLedger Explorer"),
                                       ("governance", "audit", "audit_view", "Action Monitor")):
        at = ui(section=legacy)
        assert not at.exception
        assert at.session_state["vsl_section"] == section and at.session_state[key] == view


def test_the_legacy_verba_link_opens_the_standalone_governance_agent_page(ui):
    """Closure: the Governance Agent moved out of the DataOps Assistant into its own page under Control & Assurance."""
    at = ui(section="verba")
    assert not at.exception and at.session_state["vsl_section"] == "governance_agent"
    assert "Agent status" in text_of(at)


def test_audit_has_exactly_two_views_and_operations_has_two(ui):
    from dashboard.platform_workspaces import AUDIT_VIEWS, OPERATIONS_VIEWS
    assert AUDIT_VIEWS == ("Action Monitor", "VerbaLedger Explorer") and len(OPERATIONS_VIEWS) == 2
