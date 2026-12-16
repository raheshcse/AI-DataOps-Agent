"""Phase 10.1 Workstream A: ONE canonical language-model configuration, with documented deprecated aliases. No live call is ever made."""

import pytest

from app.agent.config import load_agent_config
from app.assistant.config import load_assistant_config
from app.assistant.llm_settings import CANONICAL, DEPRECATED_NAMES, PROVIDERS, resolve_llm_settings

KEY = "sk-test-0123456789abcdefghijklmnop"
LEGACY_ENV = ("LLM_PROVIDER", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS", "LLM_MAX_RETRIES", "LLM_MAX_OUTPUT_TOKENS",
              "ASSISTANT_LLM_MODEL", "ASSISTANT_LLM_API_KEY", "OPENAI_API_KEY", "OPENAI_MODEL", "AGENT_LLM_TIMEOUT_SECONDS")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in LEGACY_ENV:
        monkeypatch.delenv(name, raising=False)


def test_the_canonical_name_wins_over_every_deprecated_alias():
    s = resolve_llm_settings({"LLM_MODEL": "canon", "ASSISTANT_LLM_MODEL": "assistant", "OPENAI_MODEL": "openai",
                              "LLM_API_KEY": KEY, "OPENAI_API_KEY": "sk-other-0123456789abcdefghij"})
    assert s.model == "canon" and s.sources["model"] == "LLM_MODEL" and s.api_key.get_secret_value() == KEY
    assert s.deprecated_in_use == ()


def test_each_deprecated_alias_still_works_and_is_reported():
    s = resolve_llm_settings({"ASSISTANT_LLM_MODEL": "a-model", "OPENAI_API_KEY": KEY, "AGENT_LLM_TIMEOUT_SECONDS": "30"})
    assert s.model == "a-model" and s.timeout_seconds == 30.0 and s.api_key is not None
    assert set(s.deprecated_in_use) == {"ASSISTANT_LLM_MODEL", "OPENAI_API_KEY", "AGENT_LLM_TIMEOUT_SECONDS"}


def test_precedence_between_aliases_is_assistant_before_openai():
    assert resolve_llm_settings({"ASSISTANT_LLM_MODEL": "x", "OPENAI_MODEL": "y"}).model == "x"


def test_application_settings_fallback_ranks_with_the_openai_aliases():
    s = resolve_llm_settings({}, fallback_openai_key=KEY, fallback_openai_model="from-dotenv")
    assert s.model == "from-dotenv" and s.api_key is not None and "OPENAI_API_KEY" in s.deprecated_in_use


def test_defaults_are_openai_and_nothing_is_enabled_by_resolving():
    s = resolve_llm_settings({})
    assert (s.provider, s.api_key, s.problems) == ("openai", None, ()) and PROVIDERS == ("openai",)


@pytest.mark.parametrize("env,expect", [({"LLM_TIMEOUT_SECONDS": "fast"}, "timeout"), ({"LLM_MAX_RETRIES": "x"}, "retries"),
                                        ({"LLM_PROVIDER": "acme"}, "unsupported provider")])
def test_invalid_values_never_raise_and_are_reported(env, expect):
    s = resolve_llm_settings(env)
    assert any(expect in p for p in s.problems), s.problems


def test_the_key_never_appears_in_repr_public_view_or_problems():
    s = resolve_llm_settings({"LLM_API_KEY": KEY, "LLM_TIMEOUT_SECONDS": "bad"})
    for text in (repr(s), str(s.public_view()), str(s.problems), s.model_dump_json()):
        assert KEY not in text
    assert s.public_view()["key_configured"] is True


def test_every_canonical_variable_has_a_documented_deprecated_alias_list():
    assert set(CANONICAL) >= {"provider", "model", "api_key", "timeout_seconds", "max_retries"}
    assert "OPENAI_API_KEY" in DEPRECATED_NAMES and "ASSISTANT_LLM_MODEL" in DEPRECATED_NAMES


def test_the_assistant_config_reads_the_canonical_names():
    cfg = load_assistant_config({"ASSISTANT_LLM_ENABLED": "true", "LLM_API_KEY": KEY, "LLM_MODEL": "m-1", "LLM_TIMEOUT_SECONDS": "12", "LLM_MAX_RETRIES": "1"})
    assert cfg.ready and cfg.model == "m-1" and cfg.timeout_seconds == 12.0 and cfg.max_retries == 1


def test_the_assistant_config_still_honours_its_old_names():
    cfg = load_assistant_config({"ASSISTANT_LLM_ENABLED": "true", "ASSISTANT_LLM_API_KEY": KEY, "ASSISTANT_LLM_MODEL": "old", "ASSISTANT_LLM_TIMEOUT_SECONDS": "9"})
    assert cfg.ready and cfg.model == "old" and cfg.timeout_seconds == 9.0


def test_the_assistant_stays_off_unless_explicitly_enabled_even_with_a_key():
    cfg = load_assistant_config({"LLM_API_KEY": KEY})
    assert not cfg.enabled and not cfg.ready


def test_the_agent_config_uses_the_canonical_model_and_key(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "agent-canon")
    monkeypatch.setenv("LLM_API_KEY", KEY)
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "33")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    cfg = load_agent_config()
    assert cfg.model == "agent-canon" and cfg.key_state == "configured" and cfg.llm_timeout_seconds == 33.0 and cfg.llm_max_retries == 1


def test_agent_budgets_keep_their_meaning_without_the_canonical_names(monkeypatch):
    monkeypatch.setenv("AGENT_LLM_TIMEOUT_SECONDS", "44")
    cfg = load_agent_config()
    assert cfg.llm_timeout_seconds == 44.0 and cfg.max_rounds == 3 and cfg.max_tool_calls == 12


def test_overrides_still_win_for_the_agent(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "agent-canon")
    assert load_agent_config(model="explicit").model == "explicit"


def test_the_two_layers_resolve_to_the_same_model_and_key(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "same")
    monkeypatch.setenv("LLM_API_KEY", KEY)
    a = load_agent_config()
    b = load_assistant_config()
    assert a.model == b.model == "same"
    assert a.api_key.get_secret_value() == b.api_key.get_secret_value()


def test_investigation_mode_is_not_touched_by_this_configuration(monkeypatch):
    import app.assistant.llm_settings as m
    assert not hasattr(m, "INVESTIGATION_MODE") and "INVESTIGATION_MODE" not in " ".join(DEPRECATED_NAMES)
