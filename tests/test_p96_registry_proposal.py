"""Phase 9.6: the proposed Ecommerce registrations, tested in an ISOLATED fixture. The production registry is never changed.

``fixture_cap`` below monkeypatches ``registry.get`` for one test at a time (TEST-ONLY, as in Phase 9.3). It does not edit
``CAPABILITIES``, the pinned digest, ``REVIEWED_EXCEPTIONS`` or any event-code flag in the code."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from app.assistant_gov import registry_proposal as prop
from app.assistant_gov import service as gov_service
from tests.api_support import api, auth, build_api  # noqa: F401
from tests.test_p93_api import IDK, world  # noqa: F401  (the Phase 9.3 API world; it asks for ``fixture_cap``)

ROOT = Path(__file__).resolve().parents[1]
PINNED = "sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822"


@pytest.fixture
def fixture_cap(monkeypatch):
    """TEST-ONLY: serve the eight PROPOSED capabilities through ``registry.get`` for this test."""
    by_id = {c.id: c for c in prop.PROPOSED_CAPABILITIES}
    real = reg.get
    monkeypatch.setattr(reg, "get", lambda cid: by_id.get(cid) or real(cid))
    return by_id


# ------------------------------------------------------------------------------------------------ the proposal itself
def test_the_proposal_changes_nothing_in_production():
    assert reg.digest() == reg.APPROVED_REGISTRY_DIGEST == PINNED
    assert not [c for c in reg.CAPABILITIES if "ecommerce" in c.id] and all(reg.get(c.id) is None for c in prop.PROPOSED_CAPABILITIES)
    assert gov_service.REVIEWED_EXCEPTIONS == frozenset({"investigation.start"}) and reg.CLASS_B_ENABLED is False


def test_the_proposed_digest_is_deterministic_and_differs_from_the_pin():
    assert prop.proposed_digest() == prop.proposed_digest() != PINNED
    other = reg.digest(reg.CAPABILITIES + prop.PROPOSED_CAPABILITIES[:-1])
    assert other != prop.proposed_digest()                        # every entry is part of the digest
    assert prop.proposal_report()["proposed_digest"] == prop.proposed_digest()


def test_the_cli_prints_the_same_report():
    out = subprocess.run([sys.executable, "-m", "app.assistant_gov.registry_proposal"], cwd=ROOT, capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == json.loads(json.dumps(prop.proposal_report()))


@pytest.mark.parametrize("cap", prop.PROPOSED_CAPABILITIES, ids=lambda c: c.id)
def test_each_proposed_capability_follows_the_approved_permission_model(cap):
    assert reg.classification_ok(cap) and reg.derived_class(cap) is reg.AutonomyClass.A and cap.cls is reg.AutonomyClass.A
    assert cap.permission == "investigation:run" and cap.token_role == "investigation" and cap.permission != "database:read"
    assert cap.method == "GET" and cap.side_effect == "none" and not cap.human_approval_required and cap.args == () and cap.enabled
    assert ia.tool_for_capability(cap.id, cap.path) == cap.id.removeprefix("ecommerce.") and cap.max_concurrent == 1
    assert not cap.id.startswith(("operation.", "approval."))


def test_the_proposal_matches_exactly_the_eight_governed_tools_and_no_new_role_or_authority():
    assert [c.id for c in prop.PROPOSED_CAPABILITIES] == [ia.capability_for_tool(t) for t in ia.ECOMMERCE_TOOLS]
    report = prop.proposal_report()
    assert report["permission"] == ["investigation:run"] and report["database_read_added"] is False
    assert report["all_class_a_by_derivation"] and report["reviewed_exceptions_change_required"] is False
    text = json.dumps(report)
    for banned in ("operation:propose", "approval:decide"):
        assert banned not in {c.permission for c in prop.PROPOSED_CAPABILITIES} and banned not in report["permission"]
    assert "governance_authority" in text and "no governance_authority" in report["stays_unchanged"]


def test_without_the_fixture_the_real_gate_stays_closed(monkeypatch):
    from app.governance.ledger_port import ASSISTANT_RATIFIED_ENV, assistant_events_active
    monkeypatch.delenv(ASSISTANT_RATIFIED_ENV, raising=False)
    assert assistant_events_active() is False and all(reg.get(ia.capability_for_tool(t)) is None for t in ia.ECOMMERCE_TOOLS)


# ------------------------------------------------------------------------------- the governed path, for all eight tools
def admit_tool(w, tool: str):
    r = w.api.post("/assistant/invocations/admit", "investigation_runner",
                   json={"capability_id": ia.capability_for_tool(tool), "arguments": {}, "registry_digest": reg.APPROVED_REGISTRY_DIGEST})
    assert r.status_code == 200 and r.json()["allowed"], r.text
    return r.json()["decision_id"]


def run_tool(w, tool: str, decision: str, role="investigation_runner", key="k" * 20):
    return w.api.post(f"/ecommerce/diagnostics/{tool}", role, json={"decision_id": decision, "arguments": {}}, headers={"Idempotency-Key": key})


@pytest.mark.parametrize("tool", ia.ECOMMERCE_TOOLS)
def test_every_proposed_tool_runs_only_through_admission_ia_service_validation_and_completion(world, tool):
    d = admit_tool(world, tool)
    r = run_tool(world, tool, d)
    assert r.status_code == 202, r.text
    run = world.api.get(f"/ecommerce/diagnostics/runs/{r.json()['run_id']}", "investigation_runner").json()
    assert run["status"] == "completed" and run["tool"] == tool and run["decision_id"] == d
    assert len(world.fake.calls) == 1 and world.fake.calls[0].url.path == "/v1/tools/" + tool         # exactly the admitted tool
    assert world.gov._open[d].dispatched and world.gov._open[d].completed                                  # one-shot and completed


@pytest.mark.parametrize("tool", ia.ECOMMERCE_TOOLS)
def test_a_decision_admitted_for_one_tool_cannot_run_any_other_tool(world, tool):
    other = next(t for t in ia.ECOMMERCE_TOOLS if t != tool)
    d = admit_tool(world, tool)
    refused = run_tool(world, other, d)
    assert refused.status_code == 403 and world.fake.calls == []                                           # no service call at all


def test_no_admission_means_no_service_call_and_a_viewer_is_refused(world):
    bogus = "agd-" + "0" * 32
    assert run_tool(world, "check_missing_values", bogus).status_code == 403
    d = admit_tool(world, "check_missing_values")
    for role in ("viewer", "reader", "operator", "investigator"):
        assert run_tool(world, "check_missing_values", d, role=role).status_code == 403
    assert world.fake.calls == []


def test_an_unregistered_tool_is_refused_by_the_route_and_the_proposed_profiling_tools_are_not_routable(world):
    from app.ecommerce import profiling as pf
    d = admit_tool(world, "check_missing_values")
    for name in (*pf.PROPOSED_TOOLS, "run_sql", "check_missing_values; DROP TABLE x"):
        assert run_tool(world, name, d).status_code in (403, 404, 422), name
    assert world.fake.calls == []


def test_arguments_must_be_empty_for_every_tool(world):
    d = admit_tool(world, "check_missing_values")
    r = world.api.post("/ecommerce/diagnostics/check_missing_values", "investigation_runner",
                       json={"decision_id": d, "arguments": {"sql": "select 1"}}, headers=IDK)
    assert r.status_code in (403, 409, 422) and world.fake.calls == []


def test_a_replayed_decision_cannot_run_twice(world):
    d = admit_tool(world, "check_duplicate_keys")
    assert run_tool(world, "check_duplicate_keys", d).status_code == 202
    again = run_tool(world, "check_duplicate_keys", d, key="z" * 20)
    assert again.status_code in (403, 409) and len(world.fake.calls) == 1


def test_a_governance_failure_gives_a_safe_user_outcome(world):
    d = admit_tool(world, "check_missing_values")
    world.fake.mode = "ia"                                                # the service refuses the authorisation
    r = run_tool(world, "check_missing_values", d)
    body = r.text
    assert r.status_code in (202, 502, 503, 409) and "traceback" not in body.lower() and "Traceback" not in body
    for secret in ("hunter2", "PRIVATE KEY", "invocation-authorisation"):
        assert secret not in body
