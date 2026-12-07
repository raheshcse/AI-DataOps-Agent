"""Milestone 7.1 A: separation of duties is enforced by the backend (D22, Phase 6 document 2 ID-05, ID-06).

A requester, the person who instructed the agent, and any agent or service principal can never decide a request. The
rule is checked at the decision and again whenever the approval is checked or consumed. No user interface is involved.
"""

from dataclasses import dataclass
from datetime import timedelta

import pytest

from app.recovery import ApprovalDenied, validate_action
from app.recovery.approval_integrity import separation_violation
from app.recovery.approvals import evidence_digest, idempotency_key
from app.recovery.auth import Identity
from tests.recovery_support import TOKENS, fresh_evidence, kinds, make_env, sqlite_update

ACT = validate_action("rerun_pipeline", {"pipeline_id": "order_ingestion"})


def new_request(env, **kw):
    args = dict(incident_id="INV-1", action=ACT, evidence_refs=("E1",), reason="why", governance_state="active",
                report_status="issue_identified")
    args.update(kw)
    return env.approvals.create_request(**args)


def v2_request(env, *, requester="agent:dataops", requester_kind="agent", on_behalf_of="viewer.user"):
    meta = fresh_evidence(("E1",))
    binding = {
        "v": 2, "operation_id": "op-" + "1" * 32, "kind": "recovery_action", "action_type": ACT.action_type,
        "environment": {"id": "sim-test", "class": "non_production_approved"},
        "target": {"server_ref": None, "database": "dataops_sim_test", "schema": None, "table": None}, "scope": {},
        "parameters": dict(ACT.parameters), "expected_before_digest": None, "evidence_refs": ["E1"],
        "evidence_set_digest": evidence_digest(meta), "report_status": "issue_identified", "risk_class": "HIGH",
        "risk_rule": "R2_rerun_ingestion_writes_orders", "risk_policy_version": "risk-policy-v1",
        "policy_set_version": "PSET-000001", "policy_set_digest": "a" * 64,
        "requester": {"subject": requester, "kind": requester_kind, "on_behalf_of": on_behalf_of},
        "expires_at": (env.clock.now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "idempotency_key": idempotency_key("INV-1", ACT.action_type, ACT.parameters, ACT.target)}
    return env.approvals.create_request_v2(binding=binding, incident_id="INV-1", action=ACT, reason="why",
                                           governance_state="active", evidence_meta=meta)


@dataclass
class FixedAuthenticator:
    """Authenticates any credential as one fixed identity (used to model a principal the dev authenticator cannot issue)."""
    identity: Identity

    def authenticate(self, credential):
        return self.identity

    def current_roles(self, subject):
        return self.identity.roles


def refused_codes(env):
    return [e.payload.get("code") for e in env.recorder.ledger.store.all_entries() if e.payload.get("outcome") == "approval_attempt_refused"]


# ---------------------------------------------------------------------------------------- the rule itself
@pytest.mark.parametrize("approver,requested,behalf,expected", [
    ("admin.user", "admin.user", None, "requester_cannot_approve"),
    ("Admin.User", " admin.user ", None, "requester_cannot_approve"),
    ("admin.user", "agent:dataops", "ADMIN.user", "instructing_person_cannot_approve"),
    ("agent:dataops", "someone", None, "agent_cannot_approve"),
    ("service:gateway", "someone", None, "agent_cannot_approve"),
    ("admin.user", "agent:dataops", "viewer.user", None),
    ("policy:risk-policy-v1", "agent", None, None),
])
def test_separation_rule(approver, requested, behalf, expected):
    assert separation_violation(approver, requested, behalf) == expected


# ------------------------------------------------------------------------------------------- at decision
def test_requester_cannot_approve_their_own_request(tmp_path):
    env = make_env(tmp_path)
    rec = new_request(env, requested_by="admin.user")
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.approve(rec.request_id, TOKENS["admin"], "mine")
    assert err.value.code == "requester_cannot_approve"
    assert env.store.get(rec.request_id).status == "pending" and env.store.get(rec.request_id).seal is None
    assert refused_codes(env) == ["requester_cannot_approve"]


def test_requester_cannot_reject_their_own_request_either(tmp_path):
    env = make_env(tmp_path)
    rec = new_request(env, requested_by="admin.user")
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.reject(rec.request_id, TOKENS["admin"], "mine")
    assert err.value.code == "requester_cannot_approve" and env.store.get(rec.request_id).status == "pending"


def test_instructing_person_cannot_approve_what_they_asked_the_agent_to_do(tmp_path):
    env = make_env(tmp_path)
    rec = v2_request(env, on_behalf_of="admin.user")
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.approve(rec.request_id, TOKENS["admin"], "I asked for it")
    assert err.value.code == "instructing_person_cannot_approve"
    assert env.store.get(rec.request_id).status == "pending" and env.store.get_binding_v2(rec.request_id).seal_v2 is None


def test_agent_principal_cannot_approve_even_with_an_approver_role(tmp_path):
    agent = FixedAuthenticator(Identity("agent:dataops", frozenset({"recovery_admin"})))
    env = make_env(tmp_path, auth=agent)
    rec = new_request(env)
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.approve(rec.request_id, "any-credential-0123456789abcdef", "self")
    assert err.value.code == "not_permitted" and env.store.get(rec.request_id).status == "pending"


def test_agent_cannot_approve_its_own_operation(tmp_path):
    agent = FixedAuthenticator(Identity("agent:dataops", frozenset({"recovery_admin"})))
    env = make_env(tmp_path, auth=agent)
    rec = v2_request(env, requester="agent:dataops", on_behalf_of=None)
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.approve(rec.request_id, "any-credential-0123456789abcdef", "self")
    assert err.value.code == "not_permitted"


@pytest.mark.parametrize("token,code", [("viewer", "not_permitted"), (None, "unauthenticated")])
def test_unauthorised_identity_is_refused(tmp_path, token, code):
    env = make_env(tmp_path)
    rec = new_request(env)
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.approve(rec.request_id, TOKENS[token] if token else "not-a-real-token-0123456789", "x")
    assert err.value.code == code and env.store.get(rec.request_id).status == "pending"


def test_a_different_permitted_person_can_approve(tmp_path):
    env = make_env(tmp_path)
    rec = new_request(env, requested_by="operator.user")
    approved = env.approvals.approve(rec.request_id, TOKENS["admin"], "checked")
    assert approved.status == "approved" and approved.decided_by == "admin.user"
    assert env.approvals.check(rec.request_id).state == "approved_valid"


def test_existing_workflow_requests_keep_working(tmp_path):
    """Recovery requests made by the existing workflow keep requested_by='agent' and are approved exactly as before (D14)."""
    env = make_env(tmp_path)
    rec = new_request(env)  # default requested_by, as the recovery workflow uses
    assert rec.requested_by == "agent"
    assert env.approvals.approve(rec.request_id, TOKENS["approver"], "ok").status == "approved"
    assert "approval_attempt_refused" not in kinds(env)


# --------------------------------------------------------------------------- re-checked at check and consume
def test_separation_is_rechecked_when_the_approval_is_used(tmp_path):
    """If the stored requester is changed after the decision (a bug, a migration, a direct edit), the approval stops being
    usable: check() reports it and consume() refuses it. The v1 digest does not cover requested_by, so only this catches it."""
    env = make_env(tmp_path)
    rec = new_request(env, requested_by="operator.user")
    env.approvals.approve(rec.request_id, TOKENS["admin"], "checked")
    sqlite_update(env.db_path, "UPDATE approval_requests SET requested_by = 'admin.user' WHERE request_id = ?", (rec.request_id,))
    verdict = env.approvals.check(rec.request_id)
    assert (verdict.state, verdict.reason) == ("invalid", "requester_cannot_approve")
    with pytest.raises(ApprovalDenied):
        env.approvals.consume(rec.request_id, "dec-1", rec.binding_digest)
    assert env.store.get(rec.request_id).status == "approved"  # not spent
