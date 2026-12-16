"""Helpers for the Phase 10.1 assistant tests: scripted models only. No provider, no network, no key is ever used."""

from __future__ import annotations

from typing import Any

from app.agent.llm import LLMError
from app.assistant.config import AssistantConfig
from app.assistant.runtime import build_runtime
from app.persistence import OperationsDatabase
from pydantic import SecretStr

FAKE_KEY = "test-scripted-key-0123456789abcdef"      # shaped like a key so the config is "ready"; it is never sent anywhere


class ScriptedChatModel:
    """A ``ChatModel`` that returns queued outputs (dicts) or raises queued ``LLMError``/exceptions. Records every call it receives."""
    mode = "scripted"
    name = "scripted-test-model"

    def __init__(self, *outputs: Any, usage: dict[str, int] | None = None) -> None:
        self.outputs = list(outputs)
        self.calls: list[dict[str, Any]] = []
        self.last_usage: dict[str, int] | None = None
        self._usage = usage if usage is not None else {"prompt_tokens": 40, "completion_tokens": 10}

    async def complete_json(self, task: str, system: str, payload: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"task": task, "system": system, "payload": payload, "schema": schema})
        if not self.outputs:
            raise LLMError("empty")
        item = self.outputs.pop(0)
        if isinstance(item, BaseException):
            raise item
        self.last_usage = dict(self._usage)
        return item


def ready_config(**over: Any) -> AssistantConfig:
    return AssistantConfig(enabled=True, api_key=SecretStr(FAKE_KEY), **over)


def attach_assistant(e: Any, *, model: ScriptedChatModel | None = None, config: AssistantConfig | None = None) -> Any:
    """Attach a runtime to a built API env. ``model`` None = the language model is off (deterministic only)."""
    cfg = config or (ready_config() if model is not None else AssistantConfig())
    runtime = build_runtime(OperationsDatabase(e.ops_path), config=cfg, model_factory=(lambda: model) if model is not None else None)
    e.services.assistant = runtime
    return runtime


def intent(kind: str, **fields: Any) -> dict[str, Any]:
    """A complete, valid classifier output."""
    base = {"intent": kind, "incident_id": None, "operation_id": None, "finding_ref": None, "draft": None, "run_status": "any",
            "operation_state": "any", "needs_clarification": False, "clarification_question": None, "reason": "test"}
    base.update(fields)
    return base
