"""Phase 8.2: configuration, usage budget and the provider boundary. Mock models only: no network, no key, no cost."""

from __future__ import annotations

import time

import pytest

from dashboard.assistant.config import load_assistant_config
from dashboard.assistant.provider import AssistantLLMError, AssistantModel, MESSAGES
from dashboard.assistant.usage import UsageMeter
from tests.assistant_support import SECRET, ScriptedModel, assistant_model, config, llm_error

SCHEMA = {"type": "object"}


def call(model, **kw):
    return model.complete("classify", "sys", kw.pop("payload", {"message": "hi"}), SCHEMA, session_id="s1", **kw)


# ------------------------------------------------------------------------------------------------ configuration
def test_model_is_off_by_default_and_with_no_environment():
    cfg = load_assistant_config({})
    assert not cfg.enabled and not cfg.ready and "off" in cfg.status.lower()


def test_enabled_without_key_is_not_ready_and_never_raises():
    cfg = load_assistant_config({"ASSISTANT_LLM_ENABLED": "true"})
    assert cfg.enabled and not cfg.ready and "missing" in cfg.status.lower()


def test_key_is_never_in_repr_or_status():
    cfg = load_assistant_config({"ASSISTANT_LLM_ENABLED": "true", "ASSISTANT_LLM_API_KEY": SECRET})
    assert cfg.ready
    assert SECRET not in repr(cfg) and SECRET not in cfg.status and SECRET not in str(cfg.model_dump())


@pytest.mark.parametrize("env", [{"ASSISTANT_LLM_PROVIDER": "nope"}, {"ASSISTANT_LLM_TIMEOUT_SECONDS": "9999"},
                                 {"ASSISTANT_LLM_MAX_COST_PER_DAY_USD": "5"}, {"ASSISTANT_CONVERSATION_STORE": "persistent"},
                                 {"ASSISTANT_LLM_MAX_RETRIES": "abc"}])
def test_invalid_settings_leave_the_model_off_with_a_reason(env):
    cfg = load_assistant_config({"ASSISTANT_LLM_ENABLED": "true", "ASSISTANT_LLM_API_KEY": SECRET, **env})
    assert not cfg.ready and cfg.problems


def test_cost_is_reported_only_when_prices_are_configured():
    assert config().estimate_cost(1000, 1000) is None
    priced = config(price_input_per_million=1.0, price_output_per_million=2.0)
    assert priced.estimate_cost(1_000_000, 1_000_000) == pytest.approx(3.0)


# ------------------------------------------------------------------------------------------------ provider
def test_valid_output_is_returned_with_provider_reported_usage():
    cfg = config()
    out = call(assistant_model(cfg, ScriptedModel([{"intent": "pipelines"}])))
    assert out.output == {"intent": "pipelines"} and out.usage.prompt_tokens == 50 and not out.usage.estimated
    assert out.correlation_id and out.latency_ms >= 0


def test_usage_is_marked_estimated_when_the_provider_reports_none():
    cfg = config()
    sm = ScriptedModel([{"a": 1}])
    model = AssistantModel(cfg, UsageMeter(cfg), factory=lambda: sm)
    sm._usage = None                                    # provider reports nothing
    out = call(model)
    assert out.usage.estimated


@pytest.mark.parametrize("kind,expected", [("auth", "auth"), ("rate_limit", "rate_limit"), ("timeout", "timeout"),
                                           ("connection", "provider_unavailable"), ("server", "provider_unavailable"),
                                           ("bad_request", "provider_rejected"), ("refused", "refused"),
                                           ("empty", "empty"), ("malformed", "invalid_response")])
def test_provider_errors_are_mapped_and_the_secret_never_leaks(kind, expected):
    with pytest.raises(AssistantLLMError) as e:
        call(assistant_model(config(), ScriptedModel([llm_error(kind)])))
    assert e.value.kind == expected and SECRET not in str(e.value) and str(e.value) == MESSAGES[expected]


def test_unexpected_exception_text_is_never_exposed():
    with pytest.raises(AssistantLLMError) as e:
        call(assistant_model(config(), ScriptedModel([RuntimeError(SECRET)])))
    assert e.value.kind == "internal" and SECRET not in str(e.value)


def test_non_object_output_is_rejected():
    with pytest.raises(AssistantLLMError) as e:
        call(assistant_model(config(), ScriptedModel([["not", "an", "object"]])))
    assert e.value.kind == "invalid_response"


def test_hard_timeout():
    cfg = config(timeout_seconds=1.0)
    started = time.monotonic()
    with pytest.raises(AssistantLLMError) as e:
        call(assistant_model(cfg, ScriptedModel([{"a": 1}], delay=5)))
    assert e.value.kind == "timeout" and time.monotonic() - started < 4


def test_oversized_input_is_refused_before_any_request():
    sm = ScriptedModel([{"a": 1}])
    with pytest.raises(AssistantLLMError) as e:
        call(assistant_model(config(max_prompt_chars=1000), sm), payload={"message": "x" * 5000})
    assert e.value.kind == "input_too_large" and not sm.calls


def test_not_ready_config_never_builds_a_provider_client():
    cfg = load_assistant_config({"ASSISTANT_LLM_ENABLED": "true"})
    with pytest.raises(AssistantLLMError) as e:
        call(AssistantModel(cfg, UsageMeter(cfg)))
    assert e.value.kind in ("disabled", "not_configured")


def test_busy_when_concurrency_is_exhausted():
    cfg = config(max_concurrent=1)
    model = assistant_model(cfg, ScriptedModel([{"a": 1}], delay=1.0))
    import threading
    t = threading.Thread(target=lambda: call(model)); t.start(); time.sleep(0.3)
    with pytest.raises(AssistantLLMError) as e:
        call(model)
    t.join()
    assert e.value.kind == "busy"


# ------------------------------------------------------------------------------------------------ budget
def test_request_budget_is_a_hard_stop_and_the_model_is_not_called():
    cfg = config(max_requests_per_session=2)
    sm = ScriptedModel([{"a": 1}] * 5)
    model = assistant_model(cfg, sm)
    call(model); call(model)
    with pytest.raises(AssistantLLMError) as e:
        call(model)
    assert e.value.kind == "budget" and len(sm.calls) == 2


def test_token_budgets_per_session_and_per_day():
    big = {"prompt_tokens": 900, "completion_tokens": 50}
    for kw in ({"max_tokens_per_session": 1000}, {"max_tokens_per_day": 1000}):
        model = assistant_model(config(**kw), ScriptedModel([{"a": 1}] * 3, usage=big))
        call(model)                                    # records 950 tokens
        with pytest.raises(AssistantLLMError) as e:    # the next call's worst case no longer fits
            call(model)
        assert e.value.kind == "budget"


def test_budget_is_per_session_and_snapshot_reports_it():
    cfg = config(max_requests_per_session=1)
    meter = UsageMeter(cfg)
    model = assistant_model(cfg, ScriptedModel([{"a": 1}] * 3), meter)
    model.complete("classify", "s", {"m": 1}, SCHEMA, session_id="A")
    model.complete("classify", "s", {"m": 1}, SCHEMA, session_id="B")          # another session is unaffected
    with pytest.raises(AssistantLLMError):
        model.complete("classify", "s", {"m": 1}, SCHEMA, session_id="A")
    assert meter.snapshot("A")["session_requests"] == 1


def test_daily_cost_limit_stops_calls_once_reached():
    # Corrected semantics (Phase 8 corrections): the worst case of a call must fit BEFORE it is sent, then actual cost accumulates.
    cfg = config(price_input_per_million=100.0, price_output_per_million=100.0, max_cost_per_day_usd=0.05)
    sm = ScriptedModel([{"a": 1}] * 20)
    model = assistant_model(cfg, sm)
    sent = 0
    with pytest.raises(AssistantLLMError) as e:
        for _ in range(20):
            call(model); sent += 1
    assert e.value.kind == "budget" and 0 < sent < 20 and len(sm.calls) == sent
