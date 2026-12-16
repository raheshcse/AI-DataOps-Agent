"""Builds the process-wide assistant runtime (Phase 10.1). Nothing here calls a provider or needs a key to import or to build."""

from __future__ import annotations

import os
from typing import Any, Mapping

from app.assistant.config import AssistantConfig, load_assistant_config
from app.assistant.provider import AssistantModel, ModelFactory
from app.assistant.service import AssistantRuntime
from app.assistant.usage import UsageMeter
from app.persistence.assistant_conversations import AssistantConversationStore


def build_runtime(database: Any, environ: Mapping[str, str] | None = None, settings: Any = None, *, config: AssistantConfig | None = None,
                  model_factory: ModelFactory | None = None) -> AssistantRuntime:
    """The runtime for one process. ``model_factory`` is for tests (a scripted or fake ``ChatModel``); production uses the provider adapter,
    and only when ``ASSISTANT_LLM_ENABLED`` is true and the key is valid. The application's ``OPENAI_*`` settings (which may come from
    the git-ignored ``.env``) rank with the other deprecated aliases."""
    env = os.environ if environ is None else environ
    if config is None:
        merged = dict(env)
        key = getattr(getattr(settings, "openai_api_key", None), "get_secret_value", lambda: None)()
        if key and not any(merged.get(n) for n in ("LLM_API_KEY", "ASSISTANT_LLM_API_KEY", "OPENAI_API_KEY")):
            merged["OPENAI_API_KEY"] = key
        model = getattr(settings, "openai_model", None)
        if model and not any(merged.get(n) for n in ("LLM_MODEL", "ASSISTANT_LLM_MODEL", "OPENAI_MODEL")):
            merged["OPENAI_MODEL"] = model
        config = load_assistant_config(merged)
    meter = UsageMeter(config)
    shared = frozenset(x.strip() for x in str(env.get("ASSISTANT_SHARED_SUBJECTS") or "").split(",") if x.strip())
    allow = str(env.get("ASSISTANT_ALLOW_SHARED_DEV_IDENTITY") or "").strip().lower() in ("1", "true", "yes", "on")
    return AssistantRuntime(AssistantConversationStore(database), config, meter, AssistantModel(config, meter, factory=model_factory),
                            shared_subjects=shared, allow_shared=allow)
