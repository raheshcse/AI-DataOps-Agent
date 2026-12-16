"""Helpers for the Phase 8 tests (not a test module): a scripted model and a fake read-only platform client. No network."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from app.agent.llm import LLMError
from dashboard.assistant.config import AssistantConfig
from dashboard.assistant.provider import AssistantModel
from dashboard.assistant.usage import UsageMeter
from dashboard.http_core import Problem, Result

SECRET = "sk-test-SECRET-1234567890abcdef"


def config(**kw: Any) -> AssistantConfig:
    base = dict(enabled=True, api_key=SECRET, timeout_seconds=2.0)
    base.update(kw)
    return AssistantConfig(**base)


class ScriptedModel:
    """Replays prepared answers. ``answers`` items: dict (returned), Exception (raised), or callable(task, payload)."""
    name = "scripted"

    def __init__(self, answers: list[Any], usage: dict[str, int] | None = None, delay: float = 0.0, usage_on_error: bool = False):
        self.answers, self.calls, self.delay = list(answers), [], delay
        self.usage_on_error = usage_on_error                 # report usage even when the call fails (a response arrived, then was bad)
        self._usage = usage or {"prompt_tokens": 50, "completion_tokens": 20}
        self.last_usage = None
        self._client = None

    async def complete_json(self, task, system, payload, schema):
        self.calls.append({"task": task, "system": system, "payload": payload, "schema": schema})
        if self.delay:
            await asyncio.sleep(self.delay)
        item = self.answers.pop(0) if self.answers else {}
        if isinstance(item, BaseException):
            if self.usage_on_error and self._usage:
                self.last_usage = dict(self._usage)
            raise item
        if callable(item):
            item = item(task, payload)
        self.last_usage = dict(self._usage) if self._usage else None
        return item


def assistant_model(cfg: AssistantConfig, scripted: ScriptedModel, meter: UsageMeter | None = None) -> AssistantModel:
    return AssistantModel(cfg, meter or UsageMeter(cfg), factory=lambda: scripted)


def classification(intent: str, **kw: Any) -> dict[str, Any]:
    out = {"intent": intent, "incident_id": None, "operation_id": None, "run_status": "any", "operation_state": "any",
           "references_previous": False, "needs_clarification": False, "clarification_question": None, "reason": "test"}
    out.update(kw)
    return out


def llm_error(kind: str) -> LLMError:
    return LLMError(kind, "provider said: " + SECRET)       # the text must never reach the user


class FakeClient:
    """A read-only platform double. Write-looking methods raise, so an unexpected state change fails a test; other reads return empty data."""
    WRITES = ("start_investigation", "propose", "approve", "execute", "cancel", "verify", "reject")

    def __init__(self, incidents=("INC-1001", "INC-1002"), operations=("OP-1",), fail: str | None = None, report: dict | None = None):
        self._incidents, self._operations, self.fail, self.calls = list(incidents), list(operations), fail, []
        self.report = report

    def _r(self, name: str, data: Any) -> Result:
        self.calls.append(name)
        if self.fail == name:
            return Result(problem=Problem(kind="unreachable", message="down"))
        return Result(data=data)

    def incidents(self, *, limit=50, offset=0):
        return self._r("incidents", {"items": [{"incident_id": i, "title": f"Title {i}", "severity": "high", "status": "open",
                                                "created_at": "2026-01-01T00:00:00Z"} for i in self._incidents]})

    def operations(self, **kw):
        return self._r("operations", {"items": [{"operation_id": o, "action_type": "x", "state": "BLOCKED"} for o in self._operations]})

    def incident_report(self, incident_id):
        return self._r(f"report:{incident_id}", {"summary": "Two runs failed.", "report": self.report or {
            "status": "completed", "confidence": "medium", "mode": "offline", "tool_calls_used": 2,
            "observed_findings": [{"statement": "order_ingestion failed twice", "evidence_ids": ["ev-1"]},
                                  {"statement": "duplicate keys were found", "evidence_ids": ["ev-2"]}],
            "evidence": [{"evidence_id": "ev-1", "tool": "pipeline_runs", "status": "ok", "summary": "2 failed runs"}]}})

    def approvals(self, **kw):
        return self._r("approvals", {"items": []})

    def pipelines(self):
        return self._r("pipelines", [{"pipeline_id": "order_ingestion", "description": "Orders"}])

    def runs(self, **kw):
        return self._r("runs", [{"run_id": "R1", "pipeline_id": "order_ingestion", "status": "failed", "started_at": "t", "error_code": "E1"}])

    def incident(self, incident_id):
        return self._r(f"incident:{incident_id}", {"title": f"Title {incident_id}", "severity": "high", "status": "open",
                                                    "description": "Orders appear twice."})

    def incident_status(self, incident_id):
        return self._r(f"status:{incident_id}", {"latest_investigation_id": None, "latest_recovery_id": None})

    def __getattr__(self, name):
        if name in self.WRITES or name.startswith(("start_", "approve", "propose", "execute")):
            def forbidden(*a, **k):
                raise AssertionError(f"state-changing backend call attempted: {name}")
            return forbidden
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: self._r(name, {"items": []})        # any other method is a read: an empty, well-formed answer
