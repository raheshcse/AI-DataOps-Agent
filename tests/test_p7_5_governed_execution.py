"""Milestone 7.5: governed execution. Every test uses TEST DOUBLES (in-memory target, simulated writer and read-only
verifier); real writes stay disabled. The questions: can anything run that should not, is anything spent that should not
be, and is every possible-effect outcome reported honestly?"""

import asyncio
import sqlite3

import pytest

from app.gateway.environments import EnvironmentRegistry
from app.gateway.execution import GatewayConfigError, GrantSigner, StatementPlan
from app.gateway.policy_set import Limits, PolicySet
from app.gateway.real import DisabledWriteAdapter, RealWritePrerequisites, UnavailableVerifier
from app.persistence.database import StoreError
from tests.gateway_support import SEED_ROWS, fail_ledger_on, gateway_registry, make_gateway_env, params
from tests.recovery_support import TOKENS, sqlite_update


def unchanged(env, *keys):
    snap = env.target.snapshot()
    return all(snap[k][0] == SEED_ROWS[k] for k in keys)


def approval_status(env, decision):
    return env.base.approvals.store.get(decision.approval_request_id).status


# ------------------------------------------------------------------------------------------ the governed happy path
def test_an_approved_update_executes_once_is_verified_and_fully_evidenced(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation(params(keys=(1, 2)))
    out = env.run(d.operation_id)
    assert (out.state, out.outcome, out.verification_status, out.audit_status) == ("SUCCEEDED", "succeeded", "passed", "complete")
    op = env.op(d.operation_id)
    assert op["execution_status"] == "committed" and op["ledger_commit_state"] == "committed" and op["grant_id"]
    snap = env.target.snapshot()
    assert snap["1"][0]["status"] == snap["2"][0]["status"] == "active" and snap["1"][0]["tier"] == "silver"
    assert approval_status(env, d) == "consumed"
    assert env.base.approvals.store.claim_state(d.approval_request_id) == "succeeded"
    assert env.grants.for_operation(d.operation_id)["state"] == "redeemed"
    assert env.events()[-6:] == ["EV-14", "EV-15", "EV-16", "EV-17", "EV-18", "EV-19"]
    assert env.base.recorder.enforcement(out.decision_id) == "BEFORE_ACTION"  # the gates held before the effect
    again = env.run(d.operation_id)
    assert again.outcome == "refused" and env.target.commits == 1


@pytest.mark.parametrize("prepare", ["pending", "rejected", "cancelled"])
def test_nothing_executes_without_a_valid_human_approval(tmp_path, prepare):
    env = make_gateway_env(tmp_path)
    d = env.propose()
    if prepare == "rejected":
        env.base.approvals.reject(d.approval_request_id, TOKENS["admin"], "no")
    if prepare == "cancelled":
        env.base.approvals.cancel_v2(d.approval_request_id, TOKENS["admin"], "withdrawn")
    out = env.run(d.operation_id)
    assert out.outcome == "refused" and "not_executable_in_state:PENDING_APPROVAL" in out.reasons
    assert env.target.commits == 0


def test_an_approval_rejected_after_the_operation_was_promoted_cannot_execute(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.propose()
    env.approve(d.approval_request_id)
    env.promote(d.operation_id)
    sqlite_update(env.base.db_path, "UPDATE approval_requests SET status = 'rejected' WHERE request_id = ?",
                  (d.approval_request_id,))
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and env.target.commits == 0


def test_an_expired_approval_expires_the_operation_and_spends_nothing(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.clock.advance(minutes=61)
    out = env.run(d.operation_id)
    assert out.state == "EXPIRED" and env.target.commits == 0 and approval_status(env, d) == "approved"


# ------------------------------------------------------------------------------------------ binding: no change after approval
def test_changing_the_parameters_after_approval_blocks_and_leaves_the_approval_unspent(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    tampered = params(new={"status": "closed"}, before={"1": {"status": "on_hold"}})
    import json
    sqlite_update(env.database.path, "UPDATE operations SET parameters_json = ?, version = version + 1 WHERE operation_id = ?",
                  (json.dumps(tampered, sort_keys=True), d.operation_id))
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and "approval_parameters_changed" in out.reasons
    assert unchanged(env, "1") and approval_status(env, d) == "approved"
    assert env.grants.for_operation(d.operation_id) is None


def test_tampering_with_the_stored_approval_blocks(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    sqlite_update(env.base.db_path, "UPDATE approval_requests SET parameters_json = ? WHERE request_id = ?",
                  ('{"x": 1}', d.approval_request_id))
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and out.reasons[0].startswith("approval_") and env.target.commits == 0


def test_a_policy_set_change_after_approval_needs_a_fresh_approval(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation(params(keys=(1, 2)))
    newer = PolicySet(version="PSET-000002", limits=Limits(moderate_max_keys=1))
    env.gateway.policy = env.execution.policy = newer
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and {"policy_set_changed", "risk_class_changed"} <= set(out.reasons)
    assert env.target.commits == 0 and approval_status(env, d) == "approved"
    assert "EV-14" in env.events() and "EV-16" not in env.events()


def test_a_target_removed_from_the_allow_list_cannot_be_written(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.gateway.registry = EnvironmentRegistry(gateway_registry().environments, ())  # the owner withdrew the entry
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and "target_not_approved" in out.reasons and env.target.commits == 0


def test_suspension_at_execution_time_blocks_through_the_vsl_gates(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.base.recorder.mark_suspended_locally()
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and out.reasons and env.target.commits == 0
    assert approval_status(env, d) == "approved"  # refused before the claim: nothing spent


def test_evidence_that_went_stale_after_approval_blocks_at_the_time_of_use(tmp_path):
    from datetime import timedelta
    from tests.gateway_support import report
    env = make_gateway_env(tmp_path)
    old = (env.clock.now - timedelta(minutes=50)).isoformat()   # fresh enough at proposal time (limit 60 minutes)
    d = env.approved_operation(rep=report(env.clock, collected_at=old))
    env.clock.advance(minutes=15)                                # approval still valid; evidence now 65 minutes old
    out = env.run(d.operation_id)
    assert out.state == "BLOCKED" and any("evidence_stale" in r for r in out.reasons)
    assert env.target.commits == 0 and approval_status(env, d) == "approved"


# ------------------------------------------------------------------------------------------ fail closed: real writes disabled
def test_the_production_adapters_refuse_and_nothing_is_spent(tmp_path):
    prereq = RealWritePrerequisites.from_environ({}, approved_targets=0)
    env = make_gateway_env(tmp_path, writer=DisabledWriteAdapter(prereq), verifier=UnavailableVerifier())
    d = env.approved_operation()
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and {"writer_unavailable", "verifier_unavailable"} <= set(out.reasons)
    assert approval_status(env, d) == "approved" and env.base.approvals.store.claim_state(d.approval_request_id) is None
    assert env.grants.for_operation(d.operation_id) is None and env.target.commits == 0


@pytest.mark.parametrize("identity", ["dq_reader", "LAPTOP\\dq_reader", "dataops_app", "sa", "Administrator"])
def test_read_only_and_administrator_identities_can_never_be_the_writer(identity):
    prereq = RealWritePrerequisites(identity, "ref", "ref", 1)
    assert "writer_identity_forbidden" in prereq.missing()


def test_even_with_every_prerequisite_named_the_real_writer_does_not_run():
    prereq = RealWritePrerequisites("svc_dataops_writer", "OWNER-APPROVAL-1", "OWNER-APPROVAL-2", 1)
    assert prereq.missing() == ()
    assert DisabledWriteAdapter(prereq).readiness() == ("real_writer_not_implemented",)


def test_the_grant_key_must_differ_from_the_approval_signing_key():
    with pytest.raises(GatewayConfigError):
        GrantSigner.from_environ({"EXECUTION_GRANT_KEY": "k" * 40}, approval_key="k" * 40)
    with pytest.raises(GatewayConfigError):
        GrantSigner(b"short")
    a = GrantSigner.from_environ({}, approval_key="x" * 40)
    b = GrantSigner.from_environ({}, approval_key="x" * 40)
    assert a.key_id != b.key_id  # no configured key: a random per-process key, never a fixed default


# ------------------------------------------------------------------------------------------ ledger and degraded mode
def test_a_degraded_ledger_refuses_execution_and_changes_nothing(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.ledger.enter_degraded("test")
    out = env.run(d.operation_id)
    assert out.outcome == "refused" and out.reasons == ("ledger_degraded",)
    assert env.op(d.operation_id)["state"] == "APPROVED" and approval_status(env, d) == "approved"


def test_if_the_execution_intent_cannot_be_recorded_the_approval_stays_unspent(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    fail_ledger_on(env, events={"EV-16"})
    out = env.run(d.operation_id)
    assert out.outcome == "blocked" and "ledger_commit_failed" in out.reasons
    assert approval_status(env, d) == "approved"                                   # CP-3: nothing was spent
    assert env.base.approvals.store.claim_state(d.approval_request_id) == "released"
    assert env.grants.for_operation(d.operation_id) is None and env.target.commits == 0 and env.mode.is_degraded()


# ------------------------------------------------------------------------------------------ the single-use grant
def test_a_grant_is_single_use_and_one_per_operation(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.run(d.operation_id)
    grant = env.grants.for_operation(d.operation_id)
    assert not env.grants.redeem(grant["grant_id"], by="x", now="2999-01-01T00:00:00.000000Z")
    with pytest.raises(StoreError):
        env.grants.insert({**grant, "grant_id": "grt-" + "f" * 32, "nonce": "n2"})
    with sqlite3.connect(str(env.database.path)) as c, pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE execution_grants SET state = 'issued' WHERE grant_id = ?", (grant["grant_id"],))


def test_a_grant_sealed_with_another_key_is_refused_before_redemption(tmp_path):
    from app.gateway.doubles import SimulatedWriteAdapter
    env = make_gateway_env(tmp_path)
    env.execution.writer = SimulatedWriteAdapter(env.target, GrantSigner(b"another-key-" + b"z" * 32))
    d = env.approved_operation()
    out = env.run(d.operation_id)
    assert out.state == "FAILED" and "grant_rejected:grant_seal_invalid" in (env.op(d.operation_id)["failure_code"] or "")
    assert env.grants.for_operation(d.operation_id)["state"] == "void" and env.target.commits == 0
    assert out.audit_status == "complete"


def test_the_plan_digest_binds_every_value_the_writer_will_use():
    a = StatementPlan.from_parameters(params())
    b = StatementPlan.from_parameters(params(new={"status": "closed"}, before={"1": {"status": "on_hold"}}))
    assert a.digest != b.digest and len(a.digest) == 64


# ------------------------------------------------------------------------------------------ execution failures, honestly
def test_an_expected_before_mismatch_rolls_back_and_fails_definitely(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.target.interfere("1", "status", "closed")  # someone else changed the row after approval
    out = env.run(d.operation_id)
    op = env.op(d.operation_id)
    assert (out.state, op["execution_status"], op["failure_code"]) == ("FAILED", "rolled_back", "expected_before_mismatch")
    assert env.target.snapshot()["1"][0]["status"] == "closed" and approval_status(env, d) == "consumed"
    assert env.base.approvals.store.claim_state(d.approval_request_id) == "failed" and out.audit_status == "complete"


def test_a_statement_error_before_commit_fails_without_effect(tmp_path):
    env = make_gateway_env(tmp_path, writer_mode="error_before_commit")
    d = env.approved_operation()
    out = env.run(d.operation_id)
    assert out.state == "FAILED" and unchanged(env, "1")


@pytest.mark.parametrize("mode", ["lost_after_commit", "crash_after_redeem"])
def test_a_lost_result_after_redemption_is_uncertain_never_success_or_failure(tmp_path, mode):
    env = make_gateway_env(tmp_path, writer_mode=mode)
    d = env.approved_operation()
    out = env.run(d.operation_id)
    op = env.op(d.operation_id)
    assert out.state == "UNCERTAIN" and op["uncertain_kind"] == "interrupted" and op["execution_status"] == "unknown"
    assert env.base.approvals.store.claim_state(d.approval_request_id) == "uncertain"
    probe = [e.payload.get("probe") for e in env.base.recorder._entries() if e.payload.get("event") == "EV-20"]
    assert probe == (["applied"] if mode == "lost_after_commit" else ["absent"])  # evidence only; the state stays UNCERTAIN
    # the target barrier: no new protected operation on this target until a person reconciles
    second = env.approved_operation(params(keys=(3,), new={"status": "closed"}, before={"3": {"status": "active"}}))
    assert env.run(second.operation_id).reasons == ("target_busy",)


def test_exceeding_the_execution_budget_is_uncertain(tmp_path):
    env = make_gateway_env(tmp_path, policy=PolicySet(limits=Limits(execution_budget_seconds=1)), delay_seconds=1.6)
    d = env.approved_operation()
    out = env.run(d.operation_id)
    assert out.state == "UNCERTAIN" and env.op(d.operation_id)["failure_code"] == "execution_budget_exceeded"


def test_two_concurrent_triggers_produce_exactly_one_effect(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()

    async def both():
        return await asyncio.gather(env.execution.run(d.operation_id, triggered_by="a"),
                                    env.execution.run(d.operation_id, triggered_by="b"))

    first, second = asyncio.run(both())
    assert sorted([first.outcome, second.outcome]) == ["refused", "succeeded"] and env.target.commits == 1


def test_execution_is_never_retried(tmp_path):
    env = make_gateway_env(tmp_path, writer_mode="error_before_commit")
    d = env.approved_operation()
    env.run(d.operation_id)
    env.writer.mode = "normal"
    assert env.run(d.operation_id).outcome == "refused" and env.target.commits == 0
