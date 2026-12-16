"""Assistant configuration (Phase 8.2). Read from the process environment, never from a file the browser can reach.

The language model is OFF unless ``ASSISTANT_LLM_ENABLED=true`` AND everything it needs is valid. Any problem (an unknown
provider, a missing key, an out-of-range limit) leaves it off and records why, so the deterministic assistant keeps working.
The key is a ``SecretStr`` and appears in no repr, log or error.
"""

from __future__ import annotations

import os
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.agent.config import classify_key
from app.assistant.llm_settings import resolve_llm_settings

PROVIDERS = ("openai",)
_TRUE = {"1", "true", "yes", "on"}


class AssistantConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    enabled: bool = False
    provider: str = "openai"
    model: str = Field(default="gpt-4o-mini", min_length=1, max_length=80)
    api_key: SecretStr | None = Field(default=None, repr=False)
    classify_enabled: bool = True                    # let the model classify messages the router cannot
    explain_enabled: bool = False                    # send retrieved data to the provider for an explanation: separate opt-in
    timeout_seconds: float = Field(default=20.0, ge=1, le=120)
    max_retries: int = Field(default=0, ge=0, le=1)
    max_concurrent: int = Field(default=2, ge=1, le=8)
    max_input_chars: int = Field(default=1000, ge=50, le=4000)          # one user message, as sent to the model
    max_prompt_chars: int = Field(default=12000, ge=1000, le=60000)     # the whole serialised payload
    max_output_tokens: int = Field(default=800, ge=100, le=3000)        # explanation cap; classification is capped lower
    max_explain_rows: int = Field(default=10, ge=1, le=25)
    max_cell_chars: int = Field(default=160, ge=20, le=500)
    context_max_turns: int = Field(default=6, ge=0, le=20)
    context_max_chars: int = Field(default=2000, ge=200, le=8000)
    context_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    conversation_store: str = "session"
    max_requests_per_session: int = Field(default=50, ge=1, le=100000)
    max_tokens_per_session: int = Field(default=40000, ge=1000, le=10_000_000)
    max_tokens_per_day: int = Field(default=200000, ge=1000, le=100_000_000)
    price_input_per_million: float | None = Field(default=None, ge=0)
    price_output_per_million: float | None = Field(default=None, ge=0)
    max_cost_per_day_usd: float | None = Field(default=None, gt=0)
    problems: tuple[str, ...] = ()

    @property
    def key_state(self) -> str:
        return classify_key(self.api_key.get_secret_value() if self.api_key else None)

    @property
    def ready(self) -> bool:
        """True only when the model may actually be called."""
        return self.enabled and not self.problems and self.key_state == "configured"

    @property
    def status(self) -> str:
        """One honest line for the screen. Never contains a secret."""
        if not self.enabled:
            return "Language model: off. The assistant uses its deterministic router."
        if self.problems:
            return "Language model: off (" + "; ".join(self.problems) + "). The deterministic router is in use."
        if self.key_state != "configured":
            return f"Language model: off (the API key is {self.key_state}). The deterministic router is in use."
        parts = ["classification" if self.classify_enabled else None, "explanations" if self.explain_enabled else None]
        return f"Language model: on ({self.provider}, {self.model}) for {' and '.join(p for p in parts if p) or 'nothing'}."

    @property
    def pricing_configured(self) -> bool:
        return self.price_input_per_million is not None and self.price_output_per_million is not None

    def estimate_cost(self, prompt_tokens: int, completion_tokens: int) -> float | None:
        """A cost only from prices the operator configured. No built-in prices exist, so there is no default to be wrong."""
        if not self.pricing_configured:
            return None
        return round((prompt_tokens * float(self.price_input_per_million or 0)
                      + completion_tokens * float(self.price_output_per_million or 0)) / 1_000_000, 6)


def _flag(raw: str | None, default: bool) -> bool:
    return default if raw is None or raw.strip() == "" else raw.strip().lower() in _TRUE


def load_assistant_config(environ: Mapping[str, str] | None = None) -> AssistantConfig:
    """Build the config from ``ASSISTANT_*`` variables. Invalid values never raise: they leave the model off and say why."""
    env = os.environ if environ is None else environ
    problems: list[str] = []
    values: dict[str, Any] = {}

    def number(name: str, field: str, cast: type) -> None:
        raw = env.get(name)
        if raw is None or raw.strip() == "":
            return
        try:
            values[field] = cast(raw.strip())
        except ValueError:
            problems.append(f"{name} is not a number")

    values["enabled"] = _flag(env.get("ASSISTANT_LLM_ENABLED"), False)
    values["classify_enabled"] = _flag(env.get("ASSISTANT_LLM_CLASSIFY"), True)
    values["explain_enabled"] = _flag(env.get("ASSISTANT_LLM_EXPLAIN"), False)
    canonical = resolve_llm_settings(env)               # LLM_* first, then the deprecated ASSISTANT_LLM_* / OPENAI_* names
    values["provider"] = canonical.provider
    values["model"] = canonical.model
    if canonical.api_key is not None:
        values["api_key"] = canonical.api_key
    for field in ("timeout_seconds", "max_retries", "max_output_tokens", "price_input_per_million", "price_output_per_million"):
        if getattr(canonical, field) is not None:
            values[field] = getattr(canonical, field)
    problems.extend(canonical.problems)
    for name, field, cast in (
            ("ASSISTANT_LLM_MAX_CONCURRENT", "max_concurrent", int), ("ASSISTANT_LLM_MAX_INPUT_CHARS", "max_input_chars", int),
            ("ASSISTANT_LLM_MAX_PROMPT_CHARS", "max_prompt_chars", int),
            ("ASSISTANT_LLM_MAX_EXPLAIN_ROWS", "max_explain_rows", int), ("ASSISTANT_CONTEXT_MAX_TURNS", "context_max_turns", int),
            ("ASSISTANT_CONTEXT_MAX_CHARS", "context_max_chars", int), ("ASSISTANT_CONTEXT_TTL_SECONDS", "context_ttl_seconds", int),
            ("ASSISTANT_LLM_MAX_REQUESTS_PER_SESSION", "max_requests_per_session", int),
            ("ASSISTANT_LLM_MAX_TOKENS_PER_SESSION", "max_tokens_per_session", int),
            ("ASSISTANT_LLM_MAX_TOKENS_PER_DAY", "max_tokens_per_day", int),
            ("ASSISTANT_LLM_MAX_COST_PER_DAY_USD", "max_cost_per_day_usd", float)):
        number(name, field, cast)
    store = (env.get("ASSISTANT_CONVERSATION_STORE") or "session").strip().lower()
    if store != "session":
        # Durable, user-scoped conversations need a trustworthy principal (Phase 8.0). Until then only the session store exists.
        problems.append("only the session conversation store is available until identity (Phase 8.0) exists")
    values["conversation_store"] = "session"
    try:
        config = AssistantConfig(**values)
    except ValueError as exc:                       # out-of-range limits
        fields = sorted({str(e["loc"][0]) for e in getattr(exc, "errors", lambda: [])() if e.get("loc")})
        return AssistantConfig(enabled=values.get("enabled", False), problems=tuple(
            [*problems, "invalid value for " + ", ".join(fields or ["a setting"])]))
    if config.max_cost_per_day_usd is not None and not config.pricing_configured:
        problems.append("a cost limit needs both prices configured")
    if config.pricing_configured is False and (config.price_input_per_million is not None or config.price_output_per_million is not None):
        problems.append("set both prices or neither")
    return config.model_copy(update={"problems": tuple(problems)}) if problems else config
