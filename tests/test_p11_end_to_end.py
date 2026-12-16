"""Part 11: the whole governed flow, offline, in an isolated fixture (the production registry is never changed).

question -> classification -> selection -> VSL/admission (the real governance service through the real API) -> invocation
authorisation -> the real client verifying the real reply contract (against a stand-in service) -> stored run -> evidence ->
interpretation -> response. No OpenAI, no SQL Server, no Windows."""

from __future__ import annotations

import json

import pytest

from app.agent import investigation_workflow as wf
from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from tests.api_support import api, auth, build_api  # noqa: F401
from tests.test_p93_api import IDK, world  # noqa: F401
from tests.test_p96_registry_proposal import admit_tool, fixture_cap, run_tool  # noqa: F401

SECRETS = ("hunter2", "PRIVATE KEY", "Traceback", "Server=", "PWD=")


class ApiGateway:
    """VSL check + admission through the real API. The VSL check here is the registry's own: the tool must be a registered
    Class A capability with no side effect."""

    def __init__(self, w) -> None:
        self.w, self.denied = w, set()

    def vsl_check(self, tool):
        cap = reg.get(ia.capability_for_tool(tool)) if tool in ia.ECOMMERCE_TOOLS else None
        ok = cap is not None and cap.cls is reg.AutonomyClass.A and cap.side_effect == "none"
        return ok, "class_a_read_only" if ok else "not_registered"

    def admit(self, tool):
        r = self.w.api.post("/assistant/invocations/admit", "investigation_runner",
                            json={"capability_id": ia.capability_for_tool(tool), "arguments": {},
                                  "registry_digest": reg.APPROVED_REGISTRY_DIGEST})
        body = r.json()
        return bool(r.status_code == 200 and body.get("allowed")), body.get("reason", "admitted") if isinstance(body, dict) else "error", body.get("decision_id")


class ApiRunner:
    def __init__(self, w) -> None:
        self.w, self.keys = w, 0

    def run(self, tool, decision):
        self.keys += 1
        r = run_tool(self.w, tool, decision, key=f"e2e-key-{self.keys:012d}")
        assert r.status_code == 202, r.text
        run = self.w.api.get(f"/ecommerce/diagnostics/runs/{r.json()['run_id']}", "investigation_runner").json()
        if run["status"] != "completed":
            raise RuntimeError(run["error_kind"])
        return run["result"]


def test_the_complete_flow_runs_each_selected_tool_exactly_once_through_the_real_governed_path(world):
    inv = wf.investigate("Are there orphan references or duplicates?", ApiGateway(world), ApiRunner(world))
    assert inv.tools_run == ["check_ecommerce_target", "check_referential_integrity", "check_duplicate_keys"]
    assert [c.url.path for c in world.fake.calls] == ["/v1/tools/" + t for t in inv.tools_run]
    assert inv.status == "no_issues_found" and [s.name for s in inv.stages][-1] == "response"
    assert all(d.dispatched and d.completed for d in world.gov._open.values())
    assert not any(s in json.dumps(inv.to_dict()) for s in SECRETS)


def test_a_failed_admission_means_no_service_call(world):
    gw = ApiGateway(world)
    gw.admit = lambda tool: (False, "denied", None)                         # the governance service refused
    inv = wf.investigate("any orphans?", gw, ApiRunner(world))
    assert world.fake.calls == [] and inv.status == "inconclusive" and not inv.tools_run


@pytest.mark.parametrize("mode,why", [("ia", "authorisation_rejected"), ("wrong_tool", "identity_mismatch"), ("bad_digest", "output_rejected"),
                                      ("sensitive", "output_rejected"), ("extra_field", "output_rejected"), ("timeout", "timeout"),
                                      ("down", "service_unavailable")])
def test_every_service_failure_gives_an_inconclusive_investigation_never_a_clean_one(world, mode, why):
    world.fake.mode = mode
    inv = wf.investigate("database health", ApiGateway(world), ApiRunner(world))
    assert inv.status == "inconclusive" and not inv.tools_run and len(world.fake.calls) == 1        # no fallback, no retry
    assert any("RuntimeError" in x for x in inv.limitations) and not any(s in json.dumps(inv.to_dict()) for s in SECRETS)


def test_the_workflow_cannot_reach_an_unregistered_or_unapproved_tool(world):
    gw = ApiGateway(world)
    assert gw.vsl_check("run_sql")[0] is False and gw.vsl_check("check_geolocation_consistency")[0] is False
    inv = wf.investigate("zip code consistency", gw, ApiRunner(world))
    assert inv.status == "not_available" and world.fake.calls == []


def test_a_decision_is_single_use_across_the_flow(world):
    gw = ApiGateway(world)
    ok, _, decision = gw.admit("check_ecommerce_target")
    assert ok and ApiRunner(world).run("check_ecommerce_target", decision)
    assert run_tool(world, "check_ecommerce_target", decision, key="e2e-key-replay00001").status_code in (403, 409)
    assert len(world.fake.calls) == 1


def test_arbitrary_sql_raw_values_cross_database_and_writes_have_no_path(world):
    d = admit_tool(world, "check_missing_values")
    for body in ({"decision_id": d, "arguments": {"sql": "DELETE FROM ecom_orders"}}, {"decision_id": d, "arguments": {"database": "dataops_sim"}},
                 {"decision_id": d, "arguments": {"statement": "INSERT INTO x"}}):
        r = world.api.post("/ecommerce/diagnostics/check_missing_values", "investigation_runner", json=body, headers=IDK)
        assert r.status_code in (403, 409, 422)
    assert world.fake.calls == []
    assert wf.GOVERNED == frozenset(ia.ECOMMERCE_TOOLS) and all(cap.side_effect == "none" for cap in
                                                                 [reg.get(ia.capability_for_tool(t)) for t in ia.ECOMMERCE_TOOLS])
