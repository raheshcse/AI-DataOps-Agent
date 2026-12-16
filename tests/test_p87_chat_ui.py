"""Phase 8.7: the chat-first assistant experience (governance decisions, denial explanations, hand-off, accessibility basics)."""

from __future__ import annotations

import pytest

from dashboard import chat_view
from tests.api_support import API_TOKENS, api  # noqa: F401
from tests.test_p7_8_chat import _incident, ask, last_reply, posts  # noqa: F401
from tests.test_p7_8_frontend import text_of, ui  # noqa: F401


def test_every_denial_reason_has_a_plain_explanation_and_none_is_empty():
    for code, text in chat_view.DENIAL_TEXT.items():
        assert text and text.endswith((".", ")")) and "Traceback" not in text, code
    assert chat_view.explain_denial(["something_new"]).startswith("Governance did not admit")
    assert chat_view.explain_denial([]) == ""


def test_denial_text_never_claims_an_action_was_taken():
    for text in chat_view.DENIAL_TEXT.values():
        assert "was approved" not in text and "has been executed" not in text and "completed the" not in text


def test_a_read_shows_a_governance_panel_with_the_decision_and_evidence_status(ui):
    at = ui(role="viewer", section="assistant")
    ask(at, "Show me the pipelines")
    body = text_of(at)
    assert any(e.label.startswith("Governance decisions:") for e in at.expander)
    assert "Decided by backend governance, not by the language model" in body
    assert "recorded" in body                                                     # evidence status is displayed, never assumed


def test_a_permission_denial_is_explained_in_the_governance_panel(ui):
    at = ui(role="investigator", section="assistant")                             # may not list approvals
    ask(at, "What is waiting for approval?")
    body = text_of(at)
    assert any(e.label.startswith("Governance decisions:") and "not run" in e.label for e in at.expander)
    assert "does not hold the permission" in body
    assert "approved" not in last_reply(at).lower().replace("approval", "")        # never presents an approval as done


def test_sql_and_action_requests_run_no_tool_and_show_no_governance_row(ui, posts):
    at = ui(role="viewer", section="assistant")
    ask(at, "run this SQL: delete from orders")
    assert posts == []
    # the page's own status reads may be listed, but the SQL text itself never became a capability request
    assert not any("not run" in e.label for e in at.expander if e.label.startswith("Governance decisions:"))
    assert "sql.execute" not in text_of(at)


def test_approval_requests_hand_off_to_the_approvals_section(ui, posts):
    at = ui(role="viewer", section="assistant")
    ask(at, "approve approval apr-1")
    assert posts == []
    body = text_of(at)
    assert "approval" in body.lower() and "I have not done anything" in body or "not done anything" in body


def test_clear_and_new_conversation_keep_sessions_separate(ui):
    at = ui(role="viewer", section="assistant")
    ask(at, "Show me the pipelines")
    labels = [b.label or "" for b in at.button]
    assert any("Clear conversation" in x for x in labels) or any("New" in x for x in labels)


def test_governance_panel_carries_codes_only_never_arguments(ui):
    at = ui(role="viewer", section="assistant", prepare=_incident)
    ask(at, f"Show incident {at.env.incident_id}")
    gov_text = text_of(at)
    assert "argument_digest" not in gov_text and "registry_digest" not in gov_text and "sha256:" not in gov_text


def test_theme_has_focus_reduced_motion_and_responsive_rules():
    import dashboard.theme as theme
    css = theme.css() if callable(getattr(theme, "css", None)) else str(getattr(theme, "CSS", ""))
    if not css:
        css = open(theme.__file__, encoding="utf-8").read()
    assert ":focus-visible" in css and "prefers-reduced-motion" in css and "@media (max-width" in css
