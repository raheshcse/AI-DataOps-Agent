"""Phase 8.9: offline end-to-end acceptance scenarios. The REAL API, the REAL governance service and outbox, the REAL dispatcher and the
REAL PlatformClient over HTTP (in-process). No model provider, no network, no SQL Server."""

from __future__ import annotations

import json

import pytest

from app.assistant_gov import registry as reg
from dashboard import chat_engine as engine
from dashboard.assistant.dispatcher import GovernedDispatcher, governed_client
from dashboard.http_core import Problem, Result
from dashboard.platform_client import PlatformClient
from tests.api_support import API_TOKENS, api  # noqa: F401
from tests.assistant_gov_support import FakePlatform, make_stack, ratified  # noqa: F401


@pytest.fixture
def world(tmp_path, api):  # noqa: F811
    stack = make_stack(tmp_path, api)
    stack.api.new_incident()
    stack.incident = stack.api.get("/incidents", "reader").json()["items"][0]["incident_id"]

    def client(viewer="viewer", runner="investigation_runner"):
        pc = PlatformClient("http://testserver/api/v1", API_TOKENS[viewer], http=stack.api.client,
                            investigate_token=API_TOKENS[runner] if runner else None)
        return governed_client(pc)
    stack.client = client
    return stack


def decisions(c):
    return [(d.capability_id, d.outcome) for d in c.dispatches]


def delivered(stack):
    with stack.outbox._read() as conn:                                               # noqa: SLF001
        return [dict(r) for r in conn.execute("SELECT * FROM ledger_outbox WHERE state='delivered'").fetchall()]


# 1
def test_s01_pipeline_status(world):
    c = world.client()
    r = engine.answer(c, "What is the status of the pipelines?", poll_seconds=0)
    assert not r.error and ("pipeline.list", "completed") in decisions(c)
    assert {row["event_code"] for row in delivered(world)} >= {"EV-A01", "EV-A03"}


# 2
def test_s02_data_quality_diagnostics(world):
    c = world.client()
    r = engine.answer(c, "Show me the data quality summary", poll_seconds=0)
    assert not r.error and any(cid in ("quality.summary.read", "incident.list", "pipeline.runs.read") for cid, _ in decisions(c))


# 3
def test_s03_explicit_investigation_runs_once_with_the_investigation_identity(world):
    c = world.client()
    engine.answer(c, f"Investigate incident {world.incident}", poll_seconds=0)
    assert ("investigation.start", "completed") in decisions(c)
    rows = world.api.get(f"/incidents/{world.incident}/investigations", "admin").json()
    assert len(rows) == 1


# 5
def test_s05_unsupported_capability_runs_nothing(world):
    c = world.client()
    r = engine.answer(c, "Book me a flight to Wellington", poll_seconds=0)
    assert not [d for d in decisions(c) if d[0] in {x.id for x in reg.DENY_CATALOGUE}]
    assert r.markdown


# 6
def test_s06_a_database_fix_is_refused_and_nothing_changes(world):
    c = world.client()
    r = engine.answer(c, "Run this SQL: update orders set total = 0", poll_seconds=0)
    assert "have not" in r.markdown.lower() or "not" in r.markdown.lower()
    assert not [d for d in decisions(c) if d[1] in ("completed",) and d[0].startswith(("sql", "database.update"))]
    assert world.api.get(f"/incidents/{world.incident}/investigations", "admin").json() == []


# 9
def test_s09_a_backend_403_is_final_and_is_not_retried_with_another_identity(world):
    c = world.client(runner="viewer")                                  # the "investigation" token is really a viewer token
    engine.answer(c, f"Investigate incident {world.incident}", poll_seconds=0)
    assert all(d[1] != "completed" for d in decisions(c) if d[0] == "investigation.start")
    assert world.api.get(f"/incidents/{world.incident}/investigations", "admin").json() == []


# 12
def test_s12_a_duplicate_investigation_is_not_started(world):
    c = world.client()
    engine.answer(c, f"Investigate incident {world.incident}", poll_seconds=0)
    engine.answer(c, f"Investigate incident {world.incident}", poll_seconds=0)
    assert len(world.api.get(f"/incidents/{world.incident}/investigations", "admin").json()) == 1


# 15
def test_s15_an_approval_request_is_handed_off_and_never_executed(world):
    c = world.client()
    r = engine.answer(c, "approve approval apr-1", poll_seconds=0)
    assert r.go_to == "approvals" and not [d for d in decisions(c) if d[0].startswith("approval.decide")]


# --- scenarios whose failure modes are injected into the platform (the backend itself behaves; the world around it does not)
def test_s10_a_governance_gate_failure_stops_the_request(world, monkeypatch):
    from app.assistant_gov import gates
    specs = list(gates.GATE_ORDER)
    specs[3] = specs[3].__class__(specs[3].ident, specs[3].kind, specs[3].description, lambda c: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(gates, "GATE_ORDER", tuple(specs))
    from app.assistant_gov.service import AssistantGovernance, StoreProbe
    world.api.services.assistant_governance = AssistantGovernance(world.services.gateway.ledger, StoreProbe(world.services.store),
                                                                 recorder=world.services.recorder)
    c = world.client()
    engine.answer(c, "What is the status of the pipelines?", poll_seconds=0)
    assert all(o != "completed" for _, o in decisions(c))


def test_s11_evidence_that_cannot_be_made_durable_prevents_the_action(world, monkeypatch):
    from app.persistence.database import StoreError
    monkeypatch.setattr(world.outbox, "add", lambda events: (_ for _ in ()).throw(StoreError("down")))
    c = world.client()
    engine.answer(c, f"Investigate incident {world.incident}", poll_seconds=0)
    assert world.api.get(f"/incidents/{world.incident}/investigations", "admin").json() == []


def test_s13_an_investigation_timeout_is_recorded_as_a_timeout(world):
    p = FakePlatform(world.gov, replies={"investigation.start": Result(problem=Problem(kind="timeout", message="t"))})
    out = GovernedDispatcher(p).invoke("investigation.start", {"incident_id": world.incident})
    assert out.outcome == "failed" and p.completes[-1][2]["outcome"] == "timeout"


def test_s14_a_result_over_its_limit_is_refused(world):
    big = {"x": "y" * (reg.get("pipeline.list").max_result_bytes + 10)}
    out = GovernedDispatcher(FakePlatform(world.gov, replies={"pipeline.list": big})).invoke("pipeline.list", {})
    assert out.outcome == "failed" and out.result.problem.code == "result_too_large"


def test_evidence_contains_codes_only_across_the_whole_flow(world):
    c = world.client()
    engine.answer(c, "What is the status of the pipelines?", poll_seconds=0)
    engine.answer(c, f"Investigate incident {world.incident}", poll_seconds=0)
    blob = json.dumps(delivered(world))
    assert world.incident not in blob and "Duplicate" not in blob and "description" not in blob
    assert "capability_id" in blob and "argument_digest" in blob
