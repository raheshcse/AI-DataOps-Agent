"""Phase 8: the assistant inside the real Streamlit chat view (AppTest). No model, no network."""

from __future__ import annotations

import pytest

from dashboard import chat_view
from dashboard.assistant.service import AssistantService
from tests.assistant_support import config
from tests.test_p7_8_chat import ask, last_reply  # noqa: F401
from tests.test_p7_8_frontend import ui  # noqa: F401
from tests.api_support import api  # noqa: F401


@pytest.fixture(autouse=True)
def _off():
    chat_view.SERVICE_OVERRIDE.append(AssistantService(config(enabled=False)))
    yield
    chat_view.SERVICE_OVERRIDE.clear()


def test_chat_shows_model_status_clear_button_and_still_answers(ui):
    at = ui(section="assistant")
    assert not at.exception
    labels = [b.label for b in at.button]
    assert "Clear conversation" in labels
    assert any("Language model: off" in str(c.value) for c in at.caption)
    ask(at, "show pipelines")
    assert "pipeline" in last_reply(at).lower()


def test_clear_conversation_empties_the_thread(ui):
    at = ui(section="assistant")
    ask(at, "show pipelines")
    next(b for b in at.button if b.label == "Clear conversation").click().run()
    assert not at.exception and not [m for m in at.chat_message if m.name == "assistant"]
