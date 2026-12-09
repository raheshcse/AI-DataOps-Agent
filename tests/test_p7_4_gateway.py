"""Milestone 7.4: the Governance Gateway (contract, catalogue, classifier v2, environment registry, PSET-000001, compiled
VSL gates at proposal time, digest-v2 approval for database updates). Test doubles only: no SQL Server, no real writer."""

import asyncio

import pytest
from pydantic import ValidationError

from app.gateway.contracts import InvalidProposal, ProposedAction
from app.gateway.environments import (APPROVED, PRODUCTION, UNAPPROVED, UNKNOWN, EnvironmentRegistry, RegistryConfigError,
                                      parse_allowlist, BUILTIN_ENVIRONMENTS)
from app.gateway.gateway import Requester
from app.gateway.policy_set import BLOCK, PSET_000001, REQUIRE_APPROVAL, Limits, PolicySet
from app.gateway.risk import CRITICAL, HIGH, MODERATE, UNKNOWN as RISK_UNKNOWN, classify_database_update
from app.operations.catalogue import ApplyDatabaseUpdateParams, validate_database_update
from app.recovery import ApprovalDenied, validate_action
from app.recovery.actions import ACTIONS, ActionRejected
from app.recovery.auth import ROLE_ADMIN, ROLE_APPROVER, ROLE_PERMISSIONS, approve_permission
from app.recovery.risk_policy import PolicyDecision
from tests.gateway_support import (DB, ENV_ID, KEY, SCHEMA, TABLE, fail_ledger_on, make_gateway_env, params, proposal,
                                   report, gateway_registry)


# ------------------------------------------------------------------------------------------ G1 contract and catalogue
@pytest.mark.parametrize("field", ["risk_class", "environment_class", "policy_set_version", "approval_request_id",
                                   "requested_by", "operation_id", "idempotency_key", "expires_at", "sql", "approved_by"])
def test_a_proposal_carrying_a_trusted_field_is_refused_not_stripped(field):
    body = {"action_type": "apply_database_update", "parameters": params(), "incident_id": "INC-1",
            "investigation_id": "INV-GW-1", field: "x"}
    with pytest.raises(ValidationError):
        ProposedAction(**body)


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(sql="UPDATE customers SET status='x'"),
    lambda p: p.update(key_values=[]),
    lambda p: p.update(key_values=[1, 1], expected_before={"1": {"status": "on_hold"}}),
    lambda p: p.update(key_values=[1, "2"], expected_before={"1": {"status": "on_hold"}, "2": {"status": "on_hold"}}),
    lambda p: p.update(new_values={"status": 1.5}),
    lambda p: p.update(new_values={}),
    lambda p: p.update(expected_before={}),
    lambda p: p.update(expected_before={"1": {"tier": "silver"}}),
    lambda p: p.update(table="customers; DROP TABLE x"),
    lambda p: p.pop("expected_before"),
])
def test_the_database_update_schema_is_closed_and_typed(mutate):
    p = params()
    mutate(p)
    with pytest.raises(ActionRejected):
        validate_database_update("apply_database_update", p)


def test_the_recovery_catalogue_is_not_broadened():
    assert set(ACTIONS) == {"rerun_pipeline", "remove_injected_condition"}
    with pytest.raises(ActionRejected):
        validate_action("apply_database_update", params())


def test_only_recovery_admin_may_approve_a_database_update():
    perm = approve_permission("apply_database_update")
    assert perm in ROLE_PERMISSIONS[ROLE_ADMIN]
    assert [r for r, perms in ROLE_PERMISSIONS.items() if perm in perms] == [ROLE_ADMIN]
    assert perm not in ROLE_PERMISSIONS[ROLE_APPROVER]


def test_an_unknown_action_is_refused_before_any_operation_exists_and_the_refusal_is_recorded(tmp_path):
    env = make_gateway_env(tmp_path)
    with pytest.raises(InvalidProposal) as err:
        env.propose(action_type="delete_rows")
    assert err.value.code == "unknown_action"
    assert env.operations.count() == 0 and "EV-02" in env.events()


def test_a_proposal_whose_investigation_does_not_match_the_report_is_refused(tmp_path):
    env = make_gateway_env(tmp_path)
    with pytest.raises(InvalidProposal) as err:
        asyncio.run(env.gateway.propose(proposal(investigation_id="INV-OTHER"), report=report(env.clock),
                                        requester=Requester.from_subject("agent:dataops")))
    assert err.value.code == "investigation_mismatch" and env.operations.count() == 0


@pytest.mark.parametrize("subject", ["policy:risk-policy-v1", "service:writer", ""])
def test_a_policy_or_service_principal_cannot_propose(subject):
    with pytest.raises(InvalidProposal):
        Requester.from_subject(subject)


# ------------------------------------------------------------------------------------------ G3 environment registry
def test_the_production_registry_approves_nothing_by_default():
    registry = EnvironmentRegistry.from_environ({})
    for env_id, db in (("demo-test", "dataops_demo_test"), ("sim-local", "anything_test"), (ENV_ID, DB)):
        r = registry.resolve(environment_id=env_id, database=db, schema=SCHEMA, table=TABLE, key_column=KEY,
                             fields=frozenset({"status"}))
        assert not r.approved and r.environment_class in (UNAPPROVED, UNKNOWN)


@pytest.mark.parametrize("env_id,db,expected,reason", [
    ("prod-main", DB, PRODUCTION, "production_target"),
    ("prod-anything", DB, PRODUCTION, "production_target"),
    ("nowhere", DB, UNKNOWN, "environment_unknown"),
    (ENV_ID, "dataops_sim", UNAPPROVED, "protected_database"),
    (ENV_ID, "dataops_ecommerce_demo", UNAPPROVED, "protected_database"),
    (ENV_ID, "other_test", UNAPPROVED, "target_not_approved"),
])
def test_the_registry_classifies_targets(env_id, db, expected, reason):
    r = gateway_registry().resolve(environment_id=env_id, database=db, schema=SCHEMA, table=TABLE, key_column=KEY,
                                fields=frozenset({"status"}))
    assert r.environment_class == expected and reason in r.reasons and not r.approved


def test_an_allow_list_entry_permits_only_its_key_column_and_fields():
    reg = gateway_registry()
    ok = reg.resolve(environment_id=ENV_ID, database=DB, schema=SCHEMA, table=TABLE, key_column=KEY, fields={"status"})
    assert ok.approved and ok.environment_class == APPROVED
    bad = reg.resolve(environment_id=ENV_ID, database=DB, schema=SCHEMA, table=TABLE, key_column=KEY, fields={"email_hash"})
    assert not bad.approved and "fields_not_permitted" in bad.reasons
    key = reg.resolve(environment_id=ENV_ID, database=DB, schema=SCHEMA, table=TABLE, key_column="region", fields={"status"})
    assert "key_column_not_permitted" in key.reasons


@pytest.mark.parametrize("text,code", [
    ("demo-test:dataops_sim.dbo.t:id:status", "allowlist_names_protected_database"),
    ("demo-test:dataops_ecommerce_demo.dbo.t:id:status", "allowlist_names_protected_database"),
    ("prod-x:db.dbo.t:id:status", "allowlist_names_unknown_or_production_environment"),
    ("demo-test:db.dbo.t:id:id|status", "allowlist_permits_key_change"),
    ("demo-test db.dbo.t", "malformed_allowlist_entry"),
])
def test_a_bad_allow_list_fails_closed(text, code):
    with pytest.raises(RegistryConfigError) as err:
        parse_allowlist(text, BUILTIN_ENVIRONMENTS)
    assert str(err.value) == code
    registry = EnvironmentRegistry.from_environ({"WRITE_TARGET_ALLOWLIST": text})
    r = registry.resolve(environment_id="demo-test", database="db", schema="dbo", table="t", key_column="id", fields={"status"})
    assert not r.approved and r.reasons == ("registry_invalid",)


# ------------------------------------------------------------------------------------------ G2 classifier v2
def _classify(keys=(1,), **over):
    p = params(keys=keys, **over)
    r = gateway_registry().resolve(environment_id=p["environment_id"], database=p["database"], schema=p["db_schema"],
                                table=p["table"], key_column=p["key_column"], fields=frozenset(p["new_values"]))
    return classify_database_update("apply_database_update", p, r, moderate_max_keys=5, hard_cap_keys=25)


def test_classifier_v2_follows_the_risk_matrix():
    assert _classify((1,)).risk_class == MODERATE                              # M-06
    assert _classify(tuple(range(1, 6))).risk_class == MODERATE
    assert _classify(tuple(range(1, 7))).risk_class == HIGH                    # M-07
    assert _classify(tuple(range(1, 26))).risk_class == HIGH
    assert _classify(tuple(range(1, 27))).rule == "R2C4_above_hard_cap"        # M-08
    assert _classify(new={"customer_id": 9}, before={"1": {"customer_id": 1}}).rule == "R2C3_key_column_changed"
    assert _classify(environment_id="prod-main").rule == "R2C1_production_or_unknown_target"   # M-09
    assert _classify(database="dataops_ecommerce_demo").rule == "R2C2_protected_database"      # M-10
    assert _classify(table="orders").rule == "R2C5_target_not_allowlisted"     # M-11
    assert classify_database_update("delete_rows", params(), None, moderate_max_keys=5, hard_cap_keys=25).risk_class == RISK_UNKNOWN


def test_classifier_v2_never_produces_low_for_a_database_update():
    for n in range(1, 30):
        assert _classify(tuple(range(1, n + 1))).risk_class != "LOW"


# ------------------------------------------------------------------------------------------ policy set PSET-000001
def test_the_policy_set_is_versioned_and_its_digest_covers_every_value():
    assert PSET_000001.version == "PSET-000001" and len(PSET_000001.digest) == 64
    assert PSET_000001.limits == Limits(5, 25, 30, 5, 60, 60, 3)    # D21 + OD-03 defaults
    assert PSET_000001.autonomous_classes == frozenset()            # LOW automatic authorisation is OFF
    assert PolicySet(limits=Limits(moderate_max_keys=6)).digest != PSET_000001.digest
    assert PolicySet(autonomous_classes=frozenset({"LOW"})).digest != PSET_000001.digest


def test_the_policy_decision_is_deterministic_and_deny_overrides():
    common = dict(environment_class=APPROVED, target_reasons=(), suspended=False, allowlisted=True,
                  failed_preconditions=("approval_missing_or_mismatched",), ledger_healthy=True)
    assert PSET_000001.decide(risk_class=MODERATE, **common).outcome == REQUIRE_APPROVAL
    assert PSET_000001.decide(risk_class=HIGH, **common).outcome == REQUIRE_APPROVAL
    assert PSET_000001.decide(risk_class="LOW", **common).outcome == REQUIRE_APPROVAL
    for change, reason in ((dict(risk_class=CRITICAL), "risk_critical"), (dict(risk_class="UNKNOWN"), "risk_unknown"),
                           (dict(risk_class="WHATEVER"), "risk_unknown"), (dict(ledger_healthy=False), "ledger_degraded"),
                           (dict(suspended=True), "automation_suspended"), (dict(allowlisted=False), "action_not_allowlisted"),
                           (dict(environment_class=UNAPPROVED), "environment_not_approved"),
                           (dict(failed_preconditions=("evidence_stale", "approval_missing_or_mismatched")), "evidence_stale")):
        args = {**common, "risk_class": MODERATE, **change}
        out = PSET_000001.decide(**args)
        assert out.outcome == BLOCK and reason in out.reasons, change
    assert PSET_000001.decide(**{**common, "risk_class": MODERATE}) == PSET_000001.decide(**{**common, "risk_class": MODERATE})


# ------------------------------------------------------------------------------------------ the Gateway end to end (G1-G5)
def test_a_moderate_update_requires_approval_and_creates_a_digest_v2_request(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.propose()
    assert (d.outcome, d.state, d.risk_class, d.environment_class) == (REQUIRE_APPROVAL, "PENDING_APPROVAL", MODERATE, APPROVED)
    op = env.op(d.operation_id)
    assert op["approval_request_id"] == d.approval_request_id and op["approval_digest_version"] == 2
    assert op["authorisation_outcome"] == REQUIRE_APPROVAL and op["authorisation_decision_id"] == d.decision_id
    assert op["policy_set_version"] == "PSET-000001" and op["policy_set_digest"] == PSET_000001.digest
    bound = env.base.approvals.store.get_binding_v2(d.approval_request_id)
    assert bound.operation_id == d.operation_id and bound.risk_class == MODERATE and bound.binding["kind"] == "database_update"
    assert bound.binding["requester"] == {"subject": "agent:dataops", "kind": "agent", "on_behalf_of": "ops.user"}
    assert env.events() == ["EV-01", "EV-03", "EV-04", "EV-05", "EV-08"]
    gates = [e.payload.get("primitive_name") for e in env.base.recorder._entries() if e.decision_id == d.decision_id
             and e.payload.get("stage") == "proposal"]
    assert gates == ["no_execution_while_suspended", "action_within_allowlist", "verified_report_and_approval"]


def test_a_high_update_also_requires_approval(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.propose(params(keys=tuple(range(1, 9))))
    assert d.outcome == REQUIRE_APPROVAL and d.risk_class == HIGH


@pytest.mark.parametrize("p,reason", [
    (lambda: params(keys=tuple(range(1, 27))), "risk_critical"),
    (lambda: params(environment_id="prod-main"), "production_target"),
    (lambda: params(database="dataops_sim"), "protected_database"),
    (lambda: params(database="dataops_ecommerce_demo"), "protected_database"),
    (lambda: params(table="orders"), "target_not_approved"),
    (lambda: params(new={"email_hash": "x"}, before={"1": {"email_hash": "h1"}}), "fields_not_permitted"),
])
def test_critical_and_unapproved_targets_are_blocked_and_no_approval_request_exists(tmp_path, p, reason):
    env = make_gateway_env(tmp_path)
    d = env.propose(p())
    assert d.outcome == BLOCK and d.state == "BLOCKED" and reason in d.reasons and d.approval_request_id is None
    assert env.base.approvals.store.list() == []


def test_stale_or_unsupporting_evidence_blocks_through_the_vsl_prenode(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.propose(rep=report(env.clock, collected_at="2020-01-01T00:00:00+00:00"))
    assert d.outcome == BLOCK and "evidence_stale" in d.reasons
    env2 = make_gateway_env(tmp_path, name="h")
    d2 = env2.propose(rep=report(env2.clock, evidence_status="ok"))
    assert d2.outcome == BLOCK and "evidence_does_not_support_action" in d2.reasons
    env3 = make_gateway_env(tmp_path, name="i")
    d3 = env3.propose(evidence_refs=["E9"])
    assert d3.outcome == BLOCK and "evidence_not_cited_or_unknown" in d3.reasons
    env4 = make_gateway_env(tmp_path, name="j")
    d4 = env4.propose(rep=report(env4.clock, status="inconclusive"))
    assert d4.outcome == BLOCK and "report_status_not_actionable" in d4.reasons


def test_suspension_blocks_new_proposals(tmp_path):
    env = make_gateway_env(tmp_path)
    env.base.recorder.mark_suspended_locally()
    d = env.propose()
    assert d.outcome == BLOCK and "automation_suspended" in d.reasons


def test_a_duplicate_proposal_returns_the_open_operation_unchanged(tmp_path):
    env = make_gateway_env(tmp_path)
    first = env.propose()
    again = env.propose()
    assert not again.created and again.operation_id == first.operation_id and env.operations.count() == 1
    assert len(env.base.approvals.store.list()) == 1


def test_a_ledger_failure_during_proposal_blocks_and_degrades(tmp_path):
    env = make_gateway_env(tmp_path)
    fail_ledger_on(env, events={"EV-05"})
    d = env.propose()
    assert d.outcome == BLOCK and d.reasons == ("ledger_commit_failed",) and env.mode.is_degraded()
    assert env.base.approvals.store.list() == []
    env2 = make_gateway_env(tmp_path, name="k")
    fail_ledger_on(env2, outcomes={"approval_requested"})  # the approval service records the request before it exists
    d2 = env2.propose()
    assert d2.outcome == BLOCK and d2.state == "BLOCKED" and env2.base.approvals.store.list() == []


def test_while_the_ledger_is_degraded_nothing_can_be_authorised(tmp_path):
    env = make_gateway_env(tmp_path)
    env.ledger.enter_degraded("test")
    d = env.propose()
    assert d.outcome == BLOCK and "ledger_degraded" in d.reasons


def test_an_unexpected_error_is_never_an_approval(tmp_path, monkeypatch):
    env = make_gateway_env(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("gate failure")

    monkeypatch.setattr(env.governed, "evaluate", boom)
    d = env.propose()
    assert d.outcome == BLOCK and d.reasons == ("governance_error",) and d.state == "BLOCKED"


# ------------------------------------------------------------------------------------------ approval integration (D17)
def test_the_requester_and_on_behalf_of_person_cannot_approve(tmp_path):
    env = make_gateway_env(tmp_path)
    own = env.propose(who="admin.user", on_behalf_of=None)  # a person proposing for themselves
    with pytest.raises(ApprovalDenied) as err:
        env.approve(own.approval_request_id, "admin")
    assert err.value.code == "requester_cannot_approve"
    instructed = env.propose(params(keys=(3,), new={"status": "closed"}, before={"3": {"status": "active"}}),
                             who="agent:dataops", on_behalf_of="admin.user")
    with pytest.raises(ApprovalDenied) as err:
        env.approve(instructed.approval_request_id, "admin")  # the person who instructed the agent
    assert err.value.code == "instructing_person_cannot_approve"


def test_a_recovery_approver_cannot_approve_a_database_update(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.propose()
    with pytest.raises(ApprovalDenied) as err:
        env.approve(d.approval_request_id, "approver")
    assert err.value.code == "not_permitted"
    assert env.approve(d.approval_request_id, "admin").status == "approved"


def test_v1_and_policy_authorisation_paths_refuse_a_database_update(tmp_path):
    env = make_gateway_env(tmp_path)
    action = validate_database_update("apply_database_update", params())
    with pytest.raises(ApprovalDenied) as err:
        env.base.approvals.create_request(incident_id="INC-1", action=action, evidence_refs=["E1"], reason="r",
                                          governance_state="active", report_status="issue_identified")
    assert err.value.code == "unknown_action"
    d = env.propose()
    with pytest.raises(ApprovalDenied) as err:
        env.base.approvals.authorise_by_policy(d.approval_request_id, PolicyDecision(True, "low", "R1"))
    assert err.value.code == "policy_does_not_allow"


def test_a_database_update_binding_must_match_its_typed_parameters(tmp_path):
    from app.recovery.approvals import evidence_digest, idempotency_key
    from tests.recovery_support import fresh_evidence
    env = make_gateway_env(tmp_path)
    action = validate_database_update("apply_database_update", params())
    meta = fresh_evidence(("E1",))
    from datetime import timedelta
    binding = {"v": 2, "operation_id": "op-" + "2" * 32, "kind": "database_update", "action_type": "apply_database_update",
               "environment": {"id": ENV_ID, "class": "non_production_approved"},
               "target": {"server_ref": "sim", "database": DB, "schema": SCHEMA, "table": "other_table"},
               "scope": {"permitted_fields": ["status"], "key_columns": [KEY], "key_values": [1]},
               "parameters": dict(action.parameters), "expected_before_digest": "e" * 64, "evidence_refs": ["E1"],
               "evidence_set_digest": evidence_digest(meta), "report_status": "issue_identified", "risk_class": "MODERATE",
               "risk_rule": "R2M1", "risk_policy_version": "risk-policy-v2", "policy_set_version": "PSET-000001",
               "policy_set_digest": "a" * 64, "requester": {"subject": "agent:x", "kind": "agent", "on_behalf_of": None},
               "expires_at": (env.clock.now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "idempotency_key": idempotency_key("INC-1", action.action_type, action.parameters, action.target)}
    with pytest.raises(ApprovalDenied) as err:
        env.base.approvals.create_request_v2(binding=binding, incident_id="INC-1", action=action, reason="r",
                                             governance_state="active", evidence_meta=meta)
    assert err.value.code == "binding_action_mismatch"


def test_params_model_is_frozen_and_strict():
    with pytest.raises(ValidationError):
        ApplyDatabaseUpdateParams.model_validate({**params(), "key_values": ["1"], "expected_before": {"1": {"status": "on_hold"}},
                                                  "database": 5})
