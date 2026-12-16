"""The provider boundary (Phase 8.2): one controlled way to ask a model for a JSON object.

Reuses the repository's ``ChatModel`` protocol and ``OpenAIChatModel`` adapter (``app.agent.llm``); this module adds what the
assistant needs around them and keeps provider-specific code out of the chat logic:

* input validation and size limits, a hard timeout, bounded concurrency and a budget check BEFORE any request;
* token usage reporting (provider-reported, else a clearly marked estimate) and an optional cost from configured prices;
* a correlation id and latency on every call;
* provider errors mapped to a fixed, sanitised set. Provider text, request bodies and keys are never copied into a message.

Another provider is added by registering a factory in ``PROVIDER_FACTORIES``; nothing else changes.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from app.agent.config import AgentConfig, MissingApiKey
from app.agent.llm import ChatModel, LLMError, OpenAIChatModel
from app.assistant.config import AssistantConfig
from app.assistant.models import TokenUsage
from app.assistant.usage import BudgetExhausted, UsageMeter, estimate_tokens

ErrorKind = str
# Fixed, user-safe texts. Nothing a provider returns is ever copied into these.
MESSAGES: dict[str, str] = {
    "disabled": "The language model is not enabled.",
    "not_configured": "The language model is not configured.",
    "budget": "The configured model usage limit has been reached.",
    "busy": "The language model is busy with other requests.",
    "input_too_large": "The request is too large to send to the language model.",
    "timeout": "The language model did not answer in time.",
    "provider_unavailable": "The language model service is unavailable.",
    "rate_limit": "The language model service is rate limiting requests.",
    "auth": "The language model service rejected the credentials.",
    "provider_rejected": "The language model service rejected the request.",
    "refused": "The language model declined to answer.",
    "empty": "The language model returned an empty answer.",
    "invalid_response": "The language model's answer was not in the expected form.",
    "internal": "The language model client failed unexpectedly.",
}
_LLM_KIND_MAP = {"auth": "auth", "rate_limit": "rate_limit", "timeout": "timeout", "connection": "provider_unavailable",
                 "server": "provider_unavailable", "bad_request": "provider_rejected", "refused": "refused",
                 "empty": "empty", "malformed": "invalid_response", "internal": "internal"}


class AssistantLLMError(Exception):
    """Every failure of a model call. ``kind`` is machine-readable; ``str(error)`` is safe to show."""

    provider_usage: Any = None                          # usage the provider reported before failing, if any (never a guess)

    def __init__(self, kind: ErrorKind):
        self.kind = kind if kind in MESSAGES else "internal"
        super().__init__(MESSAGES[self.kind])


@dataclass(frozen=True)
class LLMCall:
    output: dict[str, Any]
    usage: TokenUsage
    correlation_id: str
    latency_ms: int
    model: str
    task: str


ModelFactory = Callable[[], ChatModel]


def _openai_factory(config: AssistantConfig) -> ModelFactory:
    agent_config = AgentConfig(model=config.model, api_key=config.api_key, llm_timeout_seconds=config.timeout_seconds,
                               llm_max_retries=config.max_retries)
    caps = {"classify": min(300, config.max_output_tokens), "explain": config.max_output_tokens}
    return lambda: OpenAIChatModel(agent_config, max_tokens=caps)


PROVIDER_FACTORIES: dict[str, Callable[[AssistantConfig], ModelFactory]] = {"openai": _openai_factory}


async def _close(model: Any) -> None:
    """Best effort: close the model's HTTP client on the loop that used it. Failure here is never reported."""
    client = getattr(model, "_client", None)
    for name in ("close", "aclose"):
        closer = getattr(client, name, None)
        if closer is not None:
            try:
                result = closer()
                if asyncio.iscoroutine(result):
                    await result
            except Exception:  # noqa: BLE001
                pass
            return


class AssistantModel:
    """``complete`` is synchronous because the Streamlit script is. It never raises anything except AssistantLLMError."""

    def __init__(self, config: AssistantConfig, meter: UsageMeter, *, factory: ModelFactory | None = None,
                 max_tokens: dict[str, int] | None = None):
        self._config, self._meter = config, meter
        self._factory = factory
        self._caps = max_tokens or {"classify": min(300, config.max_output_tokens), "explain": config.max_output_tokens}
        self._slots = threading.BoundedSemaphore(config.max_concurrent)

    @property
    def config(self) -> AssistantConfig:
        return self._config

    def _build(self) -> ChatModel:
        if self._factory is not None:
            return self._factory()
        if not self._config.ready:
            raise AssistantLLMError("disabled" if not self._config.enabled else "not_configured")
        make = PROVIDER_FACTORIES.get(self._config.provider)
        if make is None:
            raise AssistantLLMError("not_configured")
        return make(self._config)()

    def complete(self, task: str, system: str, payload: dict[str, Any], schema: dict[str, Any], *, session_id: str,
                 correlation_id: str | None = None) -> LLMCall:
        cid = correlation_id or uuid.uuid4().hex[:12]
        try:
            text = json.dumps(payload, ensure_ascii=True, default=str)
        except (TypeError, ValueError):
            raise AssistantLLMError("input_too_large") from None
        if len(text) + len(system) > self._config.max_prompt_chars:
            raise AssistantLLMError("input_too_large")
        cap = self._caps.get(task, self._config.max_output_tokens)
        try:
            model = self._build()                           # a bad configuration fails here, before anything is reserved
        except MissingApiKey:
            raise AssistantLLMError("not_configured") from None
        try:
            res = self._meter.reserve(session_id, input_chars=len(text) + len(system), max_output_tokens=cap)
        except BudgetExhausted:
            raise AssistantLLMError("budget") from None
        if not self._slots.acquire(blocking=False):        # bounded concurrency: fail fast, never queue behind the provider
            self._meter.cancel(res)                         # nothing was sent
            raise AssistantLLMError("busy")
        started = time.monotonic()
        try:
            try:
                output, usage_raw = self._run(model, task, system, payload, schema)
            except AssistantLLMError as exc:
                self._settle_failure(res, exc)               # an attempt WAS made: it counts, whatever happened
                raise
        finally:
            self._slots.release()
        usage = self._usage(task, usage_raw, len(text) + len(system), output)
        self._meter.settle(res, **self._settle_args(usage_raw, usage))
        return LLMCall(output=output, usage=usage, correlation_id=cid, latency_ms=int((time.monotonic() - started) * 1000),
                       model=str(getattr(model, "name", self._config.model))[:80], task=task)

    # ------------------------------------------------------------------------------------------------ accounting
    @staticmethod
    def _reported(raw: Any) -> tuple[int, int] | None:
        if isinstance(raw, dict) and "prompt_tokens" in raw and "completion_tokens" in raw:
            try:
                return max(0, int(raw["prompt_tokens"])), max(0, int(raw["completion_tokens"]))
            except (TypeError, ValueError):
                return None
        return None

    def _settle_args(self, raw: Any, usage: TokenUsage) -> dict[str, Any]:
        reported = self._reported(raw)
        if reported is not None:
            return {"prompt_tokens": reported[0], "completion_tokens": reported[1]}
        return {"estimated_tokens": usage.total}            # a response arrived with no usage: charge a flagged estimate

    _REJECTED_BEFORE_PROCESSING = ("auth", "rate_limit", "provider_rejected")

    def _settle_failure(self, res, exc: AssistantLLMError) -> None:
        reported = self._reported(getattr(exc, "provider_usage", None))
        if reported is not None:
            self._meter.settle(res, prompt_tokens=reported[0], completion_tokens=reported[1])
        elif exc.kind in self._REJECTED_BEFORE_PROCESSING:
            self._meter.settle(res, rejected_before_processing=True)
        else:
            self._meter.settle(res)                          # unknown outcome (timeout, connection, server, malformed...): keep the hold

    # ------------------------------------------------------------------------------------------------ internals
    def _run(self, model: Any, task: str, system: str, payload: dict[str, Any], schema: dict[str, Any]):
        timeout = self._config.timeout_seconds
        holder: dict[str, Any] = {}

        async def call() -> dict[str, Any]:
            try:
                return await asyncio.wait_for(model.complete_json(task, system, payload, schema), timeout)
            finally:
                await _close(model)

        def target() -> None:
            try:
                holder["value"] = asyncio.run(call())
            except BaseException as exc:  # noqa: BLE001 - mapped below, never re-raised raw
                holder["error"] = exc

        worker = threading.Thread(target=target, daemon=True, name="assistant-llm")
        if hasattr(model, "last_usage"):
            model.last_usage = None
        worker.start()
        worker.join(timeout + 5)
        if worker.is_alive():
            raise AssistantLLMError("timeout")
        if "error" in holder:
            err = self._map(holder["error"])
            err.provider_usage = getattr(model, "last_usage", None)      # set by the adapter when a response arrived before the failure
            raise err from None
        value = holder.get("value")
        if not isinstance(value, dict):
            err = AssistantLLMError("invalid_response")
            err.provider_usage = getattr(model, "last_usage", None)
            raise err
        return value, getattr(model, "last_usage", None)

    @staticmethod
    def _map(exc: BaseException) -> AssistantLLMError:
        if isinstance(exc, AssistantLLMError):
            return exc
        if isinstance(exc, LLMError):
            return AssistantLLMError(_LLM_KIND_MAP.get(exc.kind, "internal"))
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
            return AssistantLLMError("timeout")
        if isinstance(exc, MissingApiKey):
            return AssistantLLMError("not_configured")
        return AssistantLLMError("internal")              # the exception's text is never used

    def _usage(self, task: str, raw: Any, input_chars: int, output: dict[str, Any]) -> TokenUsage:
        if isinstance(raw, dict) and "prompt_tokens" in raw:
            p, c, estimated = int(raw.get("prompt_tokens") or 0), int(raw.get("completion_tokens") or 0), False
        else:
            p, c, estimated = estimate_tokens(input_chars), estimate_tokens(len(json.dumps(output, default=str))), True
        return TokenUsage(task=task, prompt_tokens=p, completion_tokens=c, estimated=estimated,
                          est_cost_usd=self._config.estimate_cost(p, c))
