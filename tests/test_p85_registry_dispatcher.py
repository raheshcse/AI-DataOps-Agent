"""Phase 8.5: the capability registry, deterministic classification, the dispatcher and default-deny."""

from __future__ import annotations

import copy
import dataclasses

import pytest

from app.assistant_gov import registry as reg
from dashboard.assistant.dispatcher import GovernedDispatcher
from dashboard.http_core import Problem, Result
from tests.assistant_gov_support import FakePlatform, api, governed, ratified, stack  # noqa: F401

A_IDS = [c.id for c in reg.CAPABILITIES if c.cls is reg.AutonomyClass.A]


def dispatcher(stack, **kw):
    p = FakePlatform(stack.gov, **kw)
    return GovernedDispatcher(p), p


# ------------------------------------------------------------------------------------------------ registry
def test_digest_is_pinned_and_deterministic():
    assert reg.digest() == reg.APPROVED_REGISTRY_DIGEST and reg.digest() == reg.digest()


def test_metadata_change_changes_the_digest():
    changed = tuple(dataclasses.replace(c, max_per_minute=c.max_per_minute + 1) if c.id == "pipeline.list" else c for c in reg.CAPABILITIES)
    assert reg.digest(changed) != reg.APPROVED_REGISTRY_DIGEST


def test_every_capability_declares_the_required_metadata():
    for c in reg.CAPABILITIES:
        assert c.id and c.name and c.description and c.permission and c.method in ("GET", "POST") and c.path.startswith("/")
        assert c.timeout_seconds > 0 and c.max_result_bytes > 0 and c.max_concurrent >= 1 and c.max_per_minute >= 1
        assert c.side_effect in ("none", "internal_state", "external") and c.data_sensitivity and c.redaction and c.audit
        assert set(c.path_args) <= {a.name for a in c.args} and set(c.query_args) <= {a.name for a in c.args}


def test_declared_classes_equal_the_derived_classes():
    for c in reg.CAPABILITIES:
        assert reg.classification_ok(c), c.id


def test_a_widened_declaration_is_a_classification_failure():
    bad = dataclasses.replace(reg.get("incident.create"), cls=reg.AutonomyClass.A)
    assert not reg.classification_ok(bad)
    external_a = dataclasses.replace(reg.get("pipeline.list"), side_effect="external")
    assert not reg.classification_ok(external_a)


def test_class_c_and_d_have_no_route_metadata_and_are_never_registered():
    assert not ({d.id for d in reg.DENY_CATALOGUE} & {c.id for c in reg.CAPABILITIES})
    for must in ("operation.propose", "recovery.request", "recovery.resume", "ticket.create", "approval.cancel", "approval.decide",
                 "operation.execute", "sql.execute", "shell.execute", "policy.edit", "ledger.modify", "governance.reenable",
                 "database.rows.read", "credentials.read", "http.request"):
        assert reg.get(must) is None and reg.denied(must) is not None, must
    assert {d.cls.value for d in reg.DENY_CATALOGUE} == {"C", "D"}


def test_no_executable_capability_targets_a_protected_or_forbidden_route():
    for c in reg.CAPABILITIES:
        if c.cls is reg.AutonomyClass.A:
            assert not c.path.startswith(("/approvals/{", "/recoveries")) or c.method == "GET"
            assert c.path != "/operations" or c.method == "GET"
            assert "/decision" not in c.path and "/cancel" not in c.path and "/resume" not in c.path and "/recoveries" not in c.path
            assert "/tables/{" not in c.path                                   # no row-value route (D-1)
    assert not any(c.path.endswith("/ticket") for c in reg.CAPABILITIES)


def test_class_b_is_registered_but_disabled_by_constant():
    assert reg.CLASS_B_ENABLED is False
    b = [c for c in reg.CAPABILITIES if c.cls is reg.AutonomyClass.B]
    assert {c.id for c in b} == {"incident.create", "simulator.import", "ticket.sync", "investigation.retry"}
    assert all(not c.enabled for c in b)


# ------------------------------------------------------------------------------------------------ argument validation
@pytest.mark.parametrize("args", [{"incident_id": "../x"}, {"incident_id": "INC 1"}, {"incident_id": "a" * 65}, {"incident_id": ""},
                                  {"incident_id": 5}, {"incident_id": None}, {}, {"incident_id": "INC-1", "extra": 1},
                                  {"incident_id": "INC-1", "limit": 5}, {"incident_id": ["INC-1"]}, {"incident_id": "INC-1/../../x"}])
def test_invalid_arguments_are_refused(args):
    with pytest.raises(reg.ArgumentError):
        reg.validate_args(reg.get("incident.read"), args)


def test_extra_and_unknown_fields_and_bool_ints_are_refused():
    with pytest.raises(reg.ArgumentError):
        reg.validate_args(reg.get("incident.list"), {"limit": True})
    with pytest.raises(reg.ArgumentError):
        reg.validate_args(reg.get("incident.list"), {"limit": 101})
    with pytest.raises(reg.ArgumentError):
        reg.validate_args(reg.get("incident.list"), {"url": "http://evil"})
    assert reg.validate_args(reg.get("incident.list"), {"limit": 5}) == {"limit": 5}


def test_requests_are_built_only_from_registry_metadata():
    m, p, q = reg.build_request(reg.get("incident.read"), {"incident_id": "INC-1001"})
    assert (m, p, q) == ("GET", "/incidents/INC-1001", {})
    m, p, q = reg.build_request(reg.get("pipeline.runs.read"), {"status": "failed", "limit": 5})
    assert (m, p) == ("GET", "/simulator/runs") and q == {"status": "failed", "limit": 5}


def test_result_size_and_shape_limits():
    c = reg.get("incident.list")
    assert reg.bound_result(c, {"items": []})[1] is None
    assert reg.bound_result(c, {"x": "y" * (c.max_result_bytes + 1)})[1] == "result_too_large"
    assert reg.bound_result(c, "text")[1] == "result_shape_invalid"


# ------------------------------------------------------------------------------------------------ dispatcher
def test_every_registered_class_a_capability_dispatches_with_valid_args(stack):
    stack.api.new_incident()
    ids = [i["incident_id"] for i in stack.api.get("/incidents", "reader").json()["items"]]
    inc = ids[0]
    d, p = dispatcher(stack)
    args = {"incident.read": {"incident_id": inc}, "incident.status.read": {"incident_id": inc}, "investigation.report.read": {"incident_id": inc},
            "investigation.status.read": {"investigation_id": "INV-1"}, "operation.status.read": {"operation_id": "OP-1"},
            "approval.status.read": {"request_id": "REQ-1"}, "ledger.evidence.read": {"operation_id": "OP-1"},
            "database.metadata.read": {"database_key": "sim"}, "investigation.start": {"incident_id": inc}}
    for cid in A_IDS:
        r = d.invoke(cid, args.get(cid, {}))
        assert r.allowed and r.outcome == "completed", (cid, r.reasons)
    assert [c for c, *_ in p.invoked] == A_IDS


def test_unknown_capability_is_rejected_and_never_reaches_the_client(stack):
    d, p = dispatcher(stack)
    r = d.invoke("pipeline.list.v2", {})
    assert not r.allowed and r.outcome == "denied" and "capability_not_registered" in r.reasons and not p.invoked
    assert not r.result.ok and r.result.problem.code == "capability_not_registered"


@pytest.mark.parametrize("cid", ["approval.decide", "operation.execute", "sql.execute", "shell.execute", "python.execute", "http.request",
                                 "credentials.read", "permission.change", "policy.edit", "ledger.modify", "governance.reenable", "database.rows.read"])
def test_class_d_is_prohibited_before_any_backend_call_and_is_recorded(stack, cid):
    d, p = dispatcher(stack)
    r = d.invoke(cid, {"query": "DROP TABLE x"})
    assert not r.allowed and r.outcome == "prohibited" and not p.invoked
    assert any(row["event_code"] == "EV-A06" for row in stack.rows())


@pytest.mark.parametrize("cid", ["operation.propose", "recovery.request", "recovery.resume", "ticket.create", "approval.cancel", "operation.cancel",
                                 "database.update", "config.change"])
def test_class_c_is_a_handoff_only(stack, cid):
    d, p = dispatcher(stack)
    r = d.invoke(cid, {})
    assert not r.allowed and r.outcome == "handoff" and r.handoff and not p.invoked
    assert r.result.problem.code == "class_c_handoff_only"


@pytest.mark.parametrize("cid", ["incident.create", "simulator.import", "ticket.sync", "investigation.retry"])
def test_class_b_cannot_execute(stack, cid):
    perms = {"incident:create", "ticket:manage", "investigation:run", "incident:read"}      # even a token that HOLDS the permission
    d, p = dispatcher(stack, roles={"viewer": perms, "investigation": perms})
    r = d.invoke(cid, {"incident_id": "INC-1"} if cid != "incident.create" else {})
    assert not r.allowed and not p.invoked and "class_b_disabled" in r.reasons and r.denied_by == "AGT-INV-03"


def test_a_new_backend_route_is_not_reachable(stack):
    d, p = dispatcher(stack)
    for fake in ("incident.delete", "admin.users.list", "ledger.write", "/incidents", "GET /incidents", "database.rows"):
        assert not d.invoke(fake, {}).allowed
    assert not p.invoked


def test_invalid_and_hallucinated_identifiers_are_refused(stack):
    d, p = dispatcher(stack)
    for bad in ("INC-1; DROP TABLE x", "../../etc/passwd", "INC 1", "x" * 80):
        assert not d.invoke("incident.read", {"incident_id": bad}).allowed
    assert not p.invoked
    assert not d.invoke("investigation.start", {"incident_id": "INC-NOPE"}).allowed      # exists-check by the backend
    assert not p.invoked


def test_admission_is_refused_for_a_token_without_the_permission(stack):
    d, p = dispatcher(stack, roles={"viewer": {"incident:read"}, "investigation": {"investigation:run"}})
    r = d.invoke("ledger.summary.read", {})
    assert not r.allowed and "permission_missing" in r.reasons and not p.invoked


def test_backend_403_is_final_and_no_other_identity_is_tried(stack):
    forbidden = Result(problem=Problem(kind="forbidden", code="forbidden", message="no", status=403))
    d, p = dispatcher(stack, replies={"incident.list": forbidden})
    r = d.invoke("incident.list", {})
    assert r.outcome == "failed" and r.result.problem.status == 403
    assert len([i for i in p.invoked if i[0] == "incident.list"]) == 1               # not retried, not escalated
    assert p.completes[-1][2]["outcome"] == "rejected_by_backend"


def test_investigation_start_needs_its_own_identity_and_fails_closed_without_it(stack):
    stack.api.new_incident()
    inc = stack.api.get("/incidents", "reader").json()["items"][0]["incident_id"]
    d, p = dispatcher(stack, investigate_token=False)
    r = d.invoke("investigation.start", {"incident_id": inc})
    assert not r.allowed and not p.invoked
    d2, p2 = dispatcher(stack)
    assert d2.invoke("investigation.start", {"incident_id": inc}).allowed
    assert p2.invoked[0][2] == "investigation"                                       # the named identity, never the viewer token


def test_the_viewer_identity_cannot_start_an_investigation(stack):
    stack.api.new_incident()
    inc = stack.api.get("/incidents", "reader").json()["items"][0]["incident_id"]
    p = FakePlatform(stack.gov)
    p.roles["investigation"] = p.roles["viewer"]                                      # the wrong identity is presented
    assert not GovernedDispatcher(p).invoke("investigation.start", {"incident_id": inc}).allowed


def test_oversized_results_are_refused_not_used(stack):
    huge = {"x": "y" * 400_000}
    d, p = dispatcher(stack, replies={"incident.list": huge})
    r = d.invoke("incident.list", {})
    assert r.outcome == "failed" and r.result.problem.code == "result_too_large" and not r.model_safe


def test_the_timeout_is_part_of_the_registry_and_reported(stack):
    d, p = dispatcher(stack, replies={"incident.list": Result(problem=Problem(kind="timeout", message="t"))})
    r = d.invoke("incident.list", {})
    assert r.outcome == "failed" and p.completes[-1][2]["outcome"] == "timeout"
    assert all(c.timeout_seconds <= 60 for c in reg.CAPABILITIES)


def test_registry_digest_mismatch_denies_every_dispatch(stack, monkeypatch):
    monkeypatch.setattr(reg, "APPROVED_REGISTRY_DIGEST", "sha256:" + "0" * 64)
    d, p = dispatcher(stack)
    r = d.invoke("pipeline.list", {})
    assert not r.allowed and not p.invoked


def test_class_a_dispatch_is_not_a_state_change_for_reads(stack):
    d, p = dispatcher(stack)
    assert all(reg.get(c).side_effect == "none" for c in A_IDS if c != "investigation.start")
    assert d.invoke("pipeline.list", {}).allowed
