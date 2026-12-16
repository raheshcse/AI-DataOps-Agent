"""ONE canonical language-model configuration (Phase 10.1).

Before this module the same settings were spelled three ways: ``OPENAI_*`` (application settings), ``AGENT_*`` (investigation
agent) and ``ASSISTANT_LLM_*`` (dashboard assistant). They still work, as documented fallbacks, but there is now one resolver
with one precedence order and one place that records which legacy name was used:

    LLM_*  (canonical)  >  ASSISTANT_LLM_*  (deprecated alias)  >  AGENT_LLM_* / OPENAI_*  (deprecated alias)  >  default

Provider: ``openai`` only. The structure is extensible (``PROVIDERS``) but no other provider is implemented.
The API key is a ``SecretStr``; it appears in no repr, log, error or API response, and it is never read by the browser tier.
Nothing here enables live use: the language model for the assistant stays OFF unless ``ASSISTANT_LLM_ENABLED`` is true, and the
investigation agent stays offline unless ``INVESTIGATION_MODE`` says otherwise.
"""

from __future__ import annotations

import os
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr

PROVIDERS = ("openai",)

#: field -> (canonical variable, deprecated aliases in precedence order)
CANONICAL: dict[str, tuple[str, tuple[str, ...]]] = {
    "provider": ("LLM_PROVIDER", ("ASSISTANT_LLM_PROVIDER",)),
    "model": ("LLM_MODEL", ("ASSISTANT_LLM_MODEL", "OPENAI_MODEL")),
    "api_key": ("LLM_API_KEY", ("ASSISTANT_LLM_API_KEY", "OPENAI_API_KEY")),
    "timeout_seconds": ("LLM_TIMEOUT_SECONDS", ("ASSISTANT_LLM_TIMEOUT_SECONDS", "AGENT_LLM_TIMEOUT_SECONDS")),
    "max_retries": ("LLM_MAX_RETRIES", ("ASSISTANT_LLM_MAX_RETRIES", "AGENT_LLM_MAX_RETRIES")),
    "max_output_tokens": ("LLM_MAX_OUTPUT_TOKENS", ("ASSISTANT_LLM_MAX_OUTPUT_TOKENS",)),
    "price_input_per_million": ("LLM_PRICE_INPUT_PER_1M", ("ASSISTANT_LLM_PRICE_INPUT_PER_1M",)),
    "price_output_per_million": ("LLM_PRICE_OUTPUT_PER_1M", ("ASSISTANT_LLM_PRICE_OUTPUT_PER_1M",)),
}

#: Every legacy name that is still honoured, for the documentation and the startup report.
DEPRECATED_NAMES: tuple[str, ...] = tuple(sorted({a for _, aliases in CANONICAL.values() for a in aliases}))

# Per-task output caps are owned by the provider adapter (app.agent.llm._MAX_TOKENS); this module only reports them.


class LLMSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider: str = "openai"
    model: str = Field(default="gpt-4o-mini", min_length=1, max_length=80)
    api_key: SecretStr | None = Field(default=None, repr=False)
    timeout_seconds: float | None = None
    max_retries: int | None = None
    max_output_tokens: int | None = None
    price_input_per_million: float | None = None
    price_output_per_million: float | None = None
    #: field -> the variable that supplied it (names only, never values)
    sources: dict[str, str] = Field(default_factory=dict)
    #: deprecated variables that were actually used
    deprecated_in_use: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()

    @property
    def provider_supported(self) -> bool:
        return self.provider in PROVIDERS

    def public_view(self) -> dict[str, Any]:
        """Safe to log or show: no key, only whether one is configured."""
        return {"provider": self.provider, "model": self.model, "key_configured": self.api_key is not None,
                "sources": dict(self.sources), "deprecated_in_use": list(self.deprecated_in_use), "problems": list(self.problems)}


def _clean(value: str | None) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def resolve_llm_settings(environ: Mapping[str, str] | None = None, *, fallback_openai_key: str | None = None,
                         fallback_openai_model: str | None = None) -> LLMSettings:
    """Resolve the canonical settings. ``environ`` defaults to the process environment.

    ``fallback_openai_key`` / ``fallback_openai_model`` carry the application settings' ``OPENAI_*`` values (which may come from the
    git-ignored ``.env`` file rather than the process environment); they rank with the deprecated ``OPENAI_*`` names.
    """
    env = os.environ if environ is None else environ
    values: dict[str, Any] = {}
    sources: dict[str, str] = {}
    deprecated: list[str] = []
    problems: list[str] = []
    for field, (canonical, aliases) in CANONICAL.items():
        chosen: str | None = None
        for name in (canonical, *aliases):
            raw = _clean(env.get(name))
            if raw is not None:
                chosen = raw
                sources[field] = name
                if name != canonical:
                    deprecated.append(name)
                break
        if chosen is None and field == "api_key" and _clean(fallback_openai_key):
            chosen, sources[field] = _clean(fallback_openai_key), "OPENAI_API_KEY"
            deprecated.append("OPENAI_API_KEY")
        if chosen is None and field == "model" and _clean(fallback_openai_model):
            chosen, sources[field] = _clean(fallback_openai_model), "OPENAI_MODEL"
            deprecated.append("OPENAI_MODEL")
        if chosen is None:
            continue
        try:
            if field in ("timeout_seconds", "price_input_per_million", "price_output_per_million"):
                values[field] = float(chosen)
            elif field in ("max_retries", "max_output_tokens"):
                values[field] = int(chosen)
            elif field == "api_key":
                values[field] = SecretStr(chosen)
            elif field == "provider":
                values[field] = chosen.lower()
            else:
                values[field] = chosen
        except ValueError:
            problems.append(f"{sources[field]} is not a valid {field.replace('_', ' ')}")
            sources.pop(field, None)
    provider = values.get("provider", "openai")
    if provider not in PROVIDERS:
        problems.append(f"unsupported provider '{str(provider)[:30]}'")
    try:
        return LLMSettings(**values, sources=sources, deprecated_in_use=tuple(dict.fromkeys(deprecated)), problems=tuple(problems))
    except ValueError:
        return LLMSettings(sources=sources, deprecated_in_use=tuple(dict.fromkeys(deprecated)),
                           problems=(*problems, "a setting is out of range"))
