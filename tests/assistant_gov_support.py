"""Shared harness for the Phase 8.5-8.6 tests: a REAL backend governance service (VSL gates, outbox, ledger) behind a fake platform."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import pytest

from app.api.v1.permissions import api_permissions
from app.assistant_gov.service import AssistantGovernance, Principal, StoreProbe
from dashboard.assistant.dispatcher import GovernedClient, GovernedDispatcher
from dashboard.http_core import Problem, Result
from tests.api_support import api, build_api  # noqa: F401
from tests.gateway_support import attach_gateway

ROLE_SUBJECT = {"viewer": "viewer.user", "investigation_runner": "runner.user", "operator": "operator.user"}


@pytest.fixture(autouse=True)
def ratified(monkeypatch):
    monkeypatch.setenv("ASSISTANT_EVENT_CODES_RATIFIED", "1")


@dataclass
class Stack:
    api: Any
    gov: AssistantGovernance
    services: Any

    @property
    def outbox(self):
        return self.services.gateway.ledger.outbox

    def rows(self, code: str | None = None):
        rows = self.outbox.pending(1000)
        return [r for r in rows if code is None or r["event_code"] == code]


def make_stack(tmp_path, api_factory, **gov_kwargs) -> Stack:
    api = api_factory()
    attach_gateway(api.services, tmp_path / "ops-gw.sqlite3")
    gov = AssistantGovernance(api.services.gateway.ledger, StoreProbe(api.services.store), recorder=api.services.recorder, **gov_kwargs)
    api.services.assistant_governance = gov
    return Stack(api, gov, api.services)


class FakePlatform:
    """Stands in for ``PlatformClient``: governance goes to the REAL service; capability calls are recorded and answered from ``replies``."""
    IS_PLATFORM_CLIENT = False

    def __init__(self, gov: AssistantGovernance, *, roles: dict[str, set[str]] | None = None, replies: dict[str, Any] | None = None,
                 investigate_token: bool = True):
        self.gov, self.replies, self.invoked, self.admits, self.completes = gov, replies or {}, [], [], []
        self.roles = roles or {"viewer": set(api_permissions(["viewer"])), "investigation": set(api_permissions(["investigation_runner"]))}
        self.has_investigate = investigate_token

    def _principal(self, role: str) -> Principal:
        return Principal(f"{role}.user", frozenset(self.roles[role]))

    def governance_admit(self, body: dict, *, role: str) -> Result:
        self.admits.append((role, body))
        if role == "investigation" and not self.has_investigate:
            return Result(problem=Problem(kind="not_configured", code="investigation_token_not_configured", message="x"))
        return Result(data=self.gov.admit(self._principal(role), body["capability_id"], body["arguments"], body["registry_digest"]).public())

    def governance_complete(self, decision_id: str, body: dict, *, role: str) -> Result:
        self.completes.append((role, decision_id, body))
        return Result(data=self.gov.complete(self._principal(role), decision_id, outcome=body["outcome"], result_digest=body.get("result_digest"),
                                             result_bytes=body.get("result_bytes", 0), duration_ms=body.get("duration_ms", 0),
                                             http_status_class=body.get("http_status_class")).public())

    def invoke(self, capability, args) -> Result:
        self.invoked.append((capability.id, dict(args), capability.token_role))
        reply = self.replies.get(capability.id, {"items": []})
        return reply(capability, args) if callable(reply) else (reply if isinstance(reply, Result) else Result(data=reply))

    def __getattr__(self, name):          # no other client method exists for the dispatcher
        raise AttributeError(name)


def governed(platform: FakePlatform) -> GovernedClient:
    return GovernedClient(GovernedDispatcher(platform))


@pytest.fixture
def stack(tmp_path, api):
    return make_stack(tmp_path, api)
