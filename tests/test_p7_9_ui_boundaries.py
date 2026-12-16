"""Phase 7.9: the platform's normal user-facing pages do not expose internal VSL implementation concepts, and the Assistant
refuses to be a SQL console or an approval/execution channel. Real app over the real API (no backend mocks)."""

import re

import pytest

from tests.api_support import api  # noqa: F401  (api is a fixture)
from tests.test_p7_8_chat import _incident, ask, posts  # noqa: F401  (posts is a fixture)
from tests.test_p7_8_frontend import text_of, ui  # noqa: F401  (ui is a fixture)

SECTIONS = ("overview", "assistant", "operations", "approvals", "environments", "settings")
# Internal governance-engine vocabulary that a normal user never needs. ("VSL" alone is the product name and is allowed.)
INTERNAL = re.compile(r"pre_?node|invariant|compiled (vsl )?gate|terminal ?state|gamma|risk rule|gated_node|route_on_denial|"
                      r"vsl_core|vsl_langgraph|LangGraphAdapter", re.IGNORECASE)


@pytest.mark.parametrize("section", SECTIONS)
def test_normal_pages_do_not_expose_internal_vsl_implementation_details(ui, section):
    at = ui(role="viewer", section=section)
    assert not at.exception
    found = INTERNAL.findall(text_of(at))
    assert not found, (section, found)


@pytest.mark.parametrize("message", ["How does governance work?", "What can you do?", "Which actions are governed?"])
def test_assistant_answers_do_not_expose_internal_vsl_implementation_details(ui, message):
    at = ui(role="viewer", section="assistant")
    ask(at, message)
    assert not INTERNAL.findall(text_of(at))


@pytest.mark.parametrize("message", ["approve approval apr-1", "execute operation op-1", "run this SQL: update orders set x=1",
                                     "delete from orders", "run shell command ls"])
def test_the_assistant_neither_approves_executes_nor_runs_sql_or_shell(ui, posts, message):
    at = ui(role="viewer", investigate_role="investigation_runner", section="assistant", prepare=_incident)
    ask(at, message)
    assert posts == []                                    # not a single state-changing request was sent
