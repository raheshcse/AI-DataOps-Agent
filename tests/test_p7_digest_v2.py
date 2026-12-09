"""Milestone 7.1 B: approval digest v2 (Phase 6 document 3): canonical form, closed schema, domain-separated digest,
key-identified seal, verification, invalidation, single use. Existing v1 behaviour is covered by the unchanged suites."""

import copy
import hashlib
import json
import threading
from datetime import timedelta

import pytest

from app.recovery import ApprovalDenied, ApprovalService, ApprovalSigner, validate_action
from app.recovery import approval_integrity as ai
from app.recovery.approvals import canonical_json as v1_canonical_json
from app.recovery.approvals import evidence_digest, idempotency_key
from tests.recovery_support import TOKENS, fresh_evidence, make_auth, make_env, sqlite_update

ACT = validate_action("rerun_pipeline", {"pipeline_id": "order_ingestion"})
POLICY = ("PSET-000001", "a" * 64)


def binding_for(env, meta, **over):
    b = {
        "v": 2, "operation_id": "op-" + "1" * 32, "kind": "recovery_action", "action_type": ACT.action_type,
        "environment": {"id": "sim-test", "class": "non_production_approved"},
        "target": {"server_ref": None, "database": "dataops_sim_test", "schema": None, "table": None}, "scope": {},
        "parameters": dict(ACT.parameters), "expected_before_digest": None, "evidence_refs": ["E1"],
        "evidence_set_digest": evidence_digest(meta), "report_status": "issue_identified", "risk_class": "HIGH",
        "risk_rule": "R2_rerun_ingestion_writes_orders", "risk_policy_version": "risk-policy-v1",
        "policy_set_version": POLICY[0], "policy_set_digest": POLICY[1],
        "requester": {"subject": "agent:dataops", "kind": "agent", "on_behalf_of": "viewer.user"},
        "expires_at": (env.clock.now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "idempotency_key": idempotency_key("INV-1", ACT.action_type, ACT.parameters, ACT.target)}
    b.update(over)
    return b


def create(env, **over):
    meta = fresh_evidence(("E1",))
    binding = binding_for(env, meta, **over)
    rec = env.approvals.create_request_v2(binding=binding, incident_id="INV-1", action=ACT, reason="why",
                                          governance_state="active", evidence_meta=meta)
    return rec, binding


def approved(env, **over):
    rec, binding = create(env, **over)
    env.approvals.approve(rec.request_id, TOKENS["admin"], "checked")
    return rec, binding


def digest(binding):
    return ai.binding_digest_v2(binding)


# ------------------------------------------------------------------------------------------ canonical form
def test_canonical_json_is_identical_to_v1(tmp_path):
    value = {"b": [3, "é"], "a": {"z": None, "y": True}}
    assert ai.canonical_json(value) == v1_canonical_json(value)


def test_digest_is_domain_separated_sha256_of_the_canonical_binding(tmp_path):
    env = make_env(tmp_path)
    b = binding_for(env, fresh_evidence(("E1",)))
    expected = hashlib.sha256(b"vsl.approval.digest.v2\n" + ai.canonical_json(ai.canonical_binding(b)).encode("ascii")).hexdigest()
    assert digest(b) == expected and len(expected) == 64
    assert expected != hashlib.sha256(ai.canonical_json(ai.canonical_binding(b)).encode("ascii")).hexdigest()


def test_unicode_is_nfc_normalised_and_set_like_arrays_are_sorted(tmp_path):
    env = make_env(tmp_path)
    meta = fresh_evidence(("E1", "E2"))
    composed = binding_for(env, meta, evidence_refs=["E2", "E1"], parameters={"pipeline_id": "order_ingestion", "note": "café"})
    decomposed = binding_for(env, meta, evidence_refs=["E1", "E2"], parameters={"pipeline_id": "order_ingestion", "note": "café"})
    assert digest(composed) == digest(decomposed)


@pytest.mark.parametrize("change,code", [
    (lambda b: b.update(extra=1), "unknown_field"),
    (lambda b: b.pop("policy_set_version"), "missing_field"),
    (lambda b: b["parameters"].update(limit=1.5), "float_not_allowed"),
    (lambda b: b.update(risk_class="CRITICAL"), "risk_not_approvable"),
    (lambda b: b.update(risk_class="UNKNOWN"), "risk_not_approvable"),
    (lambda b: b["environment"].update({"class": "production"}), "environment_not_approved"),
    (lambda b: b["requester"].update(subject="dataops"), "agent_subject_needs_prefix"),
    (lambda b: b["requester"].update(kind="human", subject="agent:dataops"), "human_subject_reserved_prefix"),
    (lambda b: b["requester"].update(on_behalf_of="policy:x"), "invalid_value"),
    (lambda b: b.update(evidence_refs=["E1", "E1"]), "duplicate_entry"),
    (lambda b: b.update(v=1), "wrong_version"),
    (lambda b: b.update(kind="database_update"), "missing_value"),  # an update needs schema, table, scope
    (lambda b: b["target"].update(database="x; DROP TABLE y"), "invalid_value"),
])
def test_the_schema_is_closed_and_fails_closed(tmp_path, change, code):
    env = make_env(tmp_path)
    b = binding_for(env, fresh_evidence(("E1",)))
    change(b)
    with pytest.raises(ai.BindingError) as err:
        ai.canonical_binding(b)
    assert err.value.code == code


def test_a_database_update_binding_requires_scope_table_and_before_digest(tmp_path):
    env = make_env(tmp_path)
    b = binding_for(env, fresh_evidence(("E1",)), kind="database_update", action_type="apply_database_update",
                    target={"server_ref": "sim", "database": "dataops_sim_test", "schema": "dbo", "table": "orders"},
                    scope={"permitted_fields": ["status"], "key_columns": ["order_id"], "key_values": [{"order_id": 2}, {"order_id": 1}]},
                    expected_before_digest="b" * 64)
    canon = ai.canonical_binding(b)
    assert canon["scope"]["key_values"] == [{"order_id": 1}, {"order_id": 2}]


# ------------------------------------------------------------------------------------------ create
def test_v2_request_is_stored_with_its_binding_and_recorded(tmp_path):
    env = make_env(tmp_path)
    rec, binding = create(env)
    bound = env.store.get_binding_v2(rec.request_id)
    assert bound.binding_digest_v2 == digest(binding) and bound.operation_id == binding["operation_id"]
    assert rec.requested_by == "agent:dataops" and bound.on_behalf_of == "viewer.user" and bound.seal_v2 is None
    entry = env.recorder.get_entry(rec.ledger_request_entry)
    assert entry.payload["digest_version"] == "2" and entry.payload["binding_digest_v2"] == bound.binding_digest_v2
    assert entry.payload["policy_set_version"] == POLICY[0] and entry.payload["operation_id"] == binding["operation_id"]


@pytest.mark.parametrize("over,code", [
    ({"parameters": {"pipeline_id": "order_validation"}}, "binding_action_mismatch"),
    ({"evidence_set_digest": "evd-" + "0" * 40}, "binding_evidence_mismatch"),
    ({"expires_at": "2000-01-01T00:00:00Z"}, "invalid_expiry"),
    ({"risk_class": "CRITICAL"}, "invalid_binding"),
])
def test_create_refuses_a_binding_that_does_not_match(tmp_path, over, code):
    env = make_env(tmp_path)
    with pytest.raises(ApprovalDenied) as err:
        create(env, **over)
    assert err.value.code == code and env.store.list() == []


def test_create_refuses_an_expiry_beyond_24_hours(tmp_path):
    env = make_env(tmp_path)
    with pytest.raises(ApprovalDenied) as err:
        create(env, expires_at=(env.clock.now + timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert err.value.code == "invalid_expiry"


def test_a_database_update_binding_cannot_carry_a_recovery_action(tmp_path):
    """Milestone 7.4 superseded "not available yet": the database_update kind now exists, but ONLY for actions in the
    separate database-update catalogue. A recovery action bound as a database update is still refused."""
    env = make_env(tmp_path)
    with pytest.raises(ApprovalDenied) as err:
        create(env, kind="database_update", target={"server_ref": None, "database": "d", "schema": "s", "table": "t"},
               scope={"permitted_fields": ["a"], "key_columns": ["k"], "key_values": [1]}, expected_before_digest="b" * 64)
    assert err.value.code == "kind_action_mismatch"


# ------------------------------------------------------------------------------------------ valid use
def test_valid_v2_approval_is_sealed_with_a_key_id_and_consumed_once(tmp_path):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    bound = env.store.get_binding_v2(rec.request_id)
    assert bound.seal_v2 and bound.seal_kid == env.approvals.signer.key_id and bound.seal_kid.startswith("k-")
    assert env.approvals.check(rec.request_id).state == "approved_valid"
    spent = env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=digest(binding),
                                     operation_id=binding["operation_id"], active_policy=POLICY, current_binding=binding)
    assert spent.status == "consumed"


def test_replay_is_refused(tmp_path):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    args = dict(expected_digest_v2=digest(binding), operation_id=binding["operation_id"], active_policy=POLICY)
    env.approvals.consume_v2(rec.request_id, "dec-1", **args)
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.consume_v2(rec.request_id, "dec-2", **args)
    assert err.value.code == "consumed"


def test_concurrent_consumption_has_exactly_one_winner(tmp_path):
    for _ in range(5):
        env = make_env(tmp_path / f"r{_}")
        rec, binding = approved(env)
        args = dict(expected_digest_v2=digest(binding), operation_id=binding["operation_id"], active_policy=POLICY)
        results, barrier = [], threading.Barrier(8)

        def worker(i):
            barrier.wait()
            try:
                env.approvals.consume_v2(rec.request_id, f"dec-{i}", **args)
                results.append("won")
            except ApprovalDenied:
                results.append("lost")
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert results.count("won") == 1


def test_v1_consume_cannot_spend_a_v2_approval(tmp_path):
    env = make_env(tmp_path)
    rec, _ = approved(env)
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.consume(rec.request_id, "dec-1", rec.binding_digest)
    assert err.value.code == "digest_v2_requires_consume_v2" and env.store.get(rec.request_id).status == "approved"


# ------------------------------------------------------------------------------------- invalidation
@pytest.mark.parametrize("field,value,reason", [
    ("target", {"server_ref": None, "database": "other_test", "schema": None, "table": None}, "target_changed"),
    ("environment", {"id": "other-env", "class": "non_production_approved"}, "target_changed"),
    ("parameters", {"pipeline_id": "reporting_prep"}, "parameters_changed"),
    ("risk_class", "MODERATE", "risk_class_changed"),
    ("policy_set_version", "PSET-000002", "policy_set_changed"),
    ("evidence_refs", ["E1", "E9"], "evidence_changed"),
])
def test_a_changed_operation_invalidates_the_approval(tmp_path, field, value, reason):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    current = copy.deepcopy(binding)
    current[field] = value
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=digest(binding),
                                 operation_id=binding["operation_id"], active_policy=POLICY, current_binding=current)
    assert err.value.code == reason and env.store.get(rec.request_id).status == "approved"


def test_a_new_active_policy_set_invalidates_the_approval(tmp_path):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    for active in (("PSET-000002", POLICY[1]), (POLICY[0], "c" * 64)):
        with pytest.raises(ApprovalDenied) as err:
            env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=digest(binding),
                                     operation_id=binding["operation_id"], active_policy=active)
        assert err.value.code == "policy_set_changed"
    assert env.store.get(rec.request_id).status == "approved"


def test_wrong_expected_digest_or_operation_is_refused(tmp_path):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    for d, op in ((("0" * 64), binding["operation_id"]), (digest(binding), "op-" + "2" * 32)):
        with pytest.raises(ApprovalDenied) as err:
            env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=d, operation_id=op, active_policy=POLICY)
        assert err.value.code == "binding_mismatch"


def test_an_expired_approval_is_refused(tmp_path):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    env.clock.advance(minutes=31)
    assert env.approvals.check(rec.request_id).state == "expired"
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.consume_v2(rec.request_id, "dec-1", expected_digest_v2=digest(binding),
                                 operation_id=binding["operation_id"], active_policy=POLICY)
    assert err.value.code == "expired"


def test_expiry_is_exact_to_the_second_in_the_binding(tmp_path):
    env = make_env(tmp_path)
    _, binding = approved(env)
    stored = digest(binding)
    exp = ai.parse_binding_time(binding["expires_at"])
    assert ai.verify_binding_v2(binding, stored, now=exp - timedelta(microseconds=1)) is None
    assert ai.verify_binding_v2(binding, stored, now=exp) == "expired"


# ------------------------------------------------------------------------------------- tampering
def test_editing_the_stored_binding_is_detected(tmp_path):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    edited = dict(ai.canonical_binding(binding), risk_class="LOW")
    sqlite_update(env.db_path, "UPDATE approval_bindings_v2 SET binding_json = ? WHERE request_id = ?",
                  (json.dumps(edited), rec.request_id))
    assert env.approvals.check(rec.request_id).reason == "binding_mismatch"


def test_editing_binding_and_recomputing_the_digest_breaks_the_seal(tmp_path):
    env = make_env(tmp_path)
    rec, binding = approved(env)
    edited = dict(ai.canonical_binding(binding), parameters={"pipeline_id": "order_ingestion"},
                  policy_set_digest="d" * 64)
    sqlite_update(env.db_path, "UPDATE approval_bindings_v2 SET binding_json = ?, binding_digest_v2 = ?, policy_set_digest = ? "
                  "WHERE request_id = ?", (json.dumps(edited), digest(edited), "d" * 64, rec.request_id))
    assert env.approvals.check(rec.request_id).reason == "seal_invalid"


def test_a_seal_from_another_key_is_refused(tmp_path):
    env = make_env(tmp_path)
    rec, _ = approved(env)
    other = ApprovalService(env.store, ApprovalSigner("another-signing-key-" + "y" * 32), make_auth(), env.recorder, clock=env.clock)
    assert other.check(rec.request_id).reason == "seal_invalid"


def test_tampering_with_the_pending_binding_blocks_the_decision(tmp_path):
    env = make_env(tmp_path)
    rec, binding = create(env)
    sqlite_update(env.db_path, "UPDATE approval_bindings_v2 SET on_behalf_of = NULL WHERE request_id = ?", (rec.request_id,))
    with pytest.raises(ApprovalDenied) as err:
        env.approvals.approve(rec.request_id, TOKENS["admin"], "x")
    assert err.value.code == "binding_mismatch"
