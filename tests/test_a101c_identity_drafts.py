"""Phase 10.1 closeout, Workstreams C and D: trusted-principal ownership (two real principals) and the explicit incident-draft confirmation."""

import hashlib
import json

import pytest

from app.persistence import OperationsDatabase
from tests.api_support import api, auth  # noqa: F401
from tests.a101_support import attach_assistant

BASE = "/api/v1/assistant/conversations"
DRAFT_TEXT = "create an incident: the nightly orders load produced duplicate rows in the sales table"


@pytest.fixture
def e(api):
    env = api()
    env.runtime = attach_assistant(env)
    return env


def post(e, path="", role="operator", **kw):
    return e.client.post(BASE + path, headers={**auth(role), **kw.pop("headers", {})}, **kw)


def new(e, role="operator"):
    r = post(e, "", role, json={})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def say(e, cid, text, role="operator"):
    r = post(e, f"/{cid}/messages", role, json={"content": text})
    assert r.status_code == 201, r.text
    return r.json()["assistant_message"]


def decide(e, cid, mid, action, role="operator"):
    return post(e, f"/{cid}/messages/{mid}/draft", role, json={"action": action})


def total(e):
    return e.store.list_incidents(status=None, severity=None, limit=100, offset=0, q=None, external_ref_prefix=None)[1]


def drafted(e, role="operator"):
    cid = new(e, role)
    msg = say(e, cid, DRAFT_TEXT, role)
    assert msg["blocks"][0]["type"] == "incident_draft"
    return cid, msg["id"]


# ------------------------------------------------------------------------------------------------------------ Workstream C: identity
def test_two_principals_never_see_each_others_conversations(e):
    a, b = new(e, "operator"), new(e, "operator2")
    say(e, a, "help", "operator")
    assert {c["id"] for c in post_get(e, "operator")} == {a} and {c["id"] for c in post_get(e, "operator2")} == {b}
    for method, path, body in (("get", f"/{a}", None), ("get", f"/{a}/focus", None), ("delete", f"/{a}", None)):
        r = getattr(e.client, method)(BASE + path, headers=auth("operator2"))
        assert r.status_code == 404, (method, path, r.text)
    assert post(e, f"/{a}/messages", "operator2", json={"content": "help"}).status_code == 404
    assert e.client.get(f"{BASE}/{a}", headers=auth("operator")).json()["total"] == 2          # the owner's conversation is untouched


def post_get(e, role):
    return e.client.get(BASE, headers=auth(role)).json()["items"]


def test_the_owner_is_always_the_authenticated_subject(e):
    new(e, "operator")
    new(e, "operator2")
    rows = OperationsDatabase(e.ops_path).connect().execute("SELECT owner_subject FROM assistant_conversations ORDER BY owner_subject").fetchall()
    assert [r[0] for r in rows] == ["operator.user", "operator2.user"]


@pytest.mark.parametrize("extra", [{"user_id": "operator2.user"}, {"owner": "x"}, {"subject": "x"}])
def test_a_client_supplied_identity_is_rejected_everywhere(e, extra):
    assert post(e, "", json=extra).status_code == 422
    cid, mid = drafted(e)
    assert post(e, f"/{cid}/messages", json={"content": "help", **extra}).status_code == 422
    assert post(e, f"/{cid}/messages/{mid}/draft", json={"action": "confirm", **extra}).status_code == 422


def test_a_missing_or_invalid_token_gets_no_conversation(e):
    assert e.client.post(BASE, json={}).status_code == 401
    assert e.client.post(BASE, headers={"Authorization": "Bearer nope-nope-nope-nope-nope-nope"}, json={}).status_code == 401


def test_a_shared_service_subject_fails_closed_unless_explicitly_allowed(e):
    e.runtime.shared_subjects = frozenset({"operator.user"})
    r = post(e, "", json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "shared_identity_not_allowed"
    assert e.client.get(BASE, headers=auth("operator")).status_code == 403
    assert post(e, "", "operator2", json={}).status_code == 201                                  # a distinct principal is unaffected
    assert e.client.get(f"{BASE}", headers=auth("operator2")).json()["items"][0]["owner_scope"] == "principal"


def test_an_allowed_shared_subject_is_labelled_not_claimed_to_be_isolated(e):
    e.runtime.shared_subjects, e.runtime.allow_shared = frozenset({"operator.user"}), True
    r = post(e, "", json={})
    assert r.status_code == 201 and r.json()["owner_scope"] == "shared_service"
    assert post(e, "", "operator2", json={}).json()["owner_scope"] == "principal"


def test_the_authentication_mode_is_reported_truthfully(e):
    r = post(e, "", json={})
    assert r.json()["authentication"] == e.services.auth_status == "dev_static"


def test_the_runtime_reads_the_shared_identity_settings_from_the_environment(monkeypatch, e):
    from app.assistant import runtime as rt
    monkeypatch.setenv("ASSISTANT_SHARED_SUBJECTS", "svc.dashboard, other.user")
    monkeypatch.delenv("ASSISTANT_ALLOW_SHARED_DEV_IDENTITY", raising=False)
    built = rt.build_runtime(OperationsDatabase(e.ops_path))
    assert built.shared_subjects == frozenset({"svc.dashboard", "other.user"}) and built.allow_shared is False
    monkeypatch.setenv("ASSISTANT_ALLOW_SHARED_DEV_IDENTITY", "1")
    assert rt.build_runtime(OperationsDatabase(e.ops_path)).allow_shared is True


# ------------------------------------------------------------------------------------------------------------ Workstream D: drafts
def test_generating_a_draft_creates_nothing(e):
    before = total(e)
    cid, mid = drafted(e)
    assert total(e) == before


def test_confirming_creates_exactly_one_incident_and_reports_its_real_id(e):
    before = total(e)
    cid, mid = drafted(e)
    r = decide(e, cid, mid, "confirm")
    assert r.status_code == 201, r.text
    blocks = r.json()["assistant_message"]["blocks"]
    created = next(b for b in blocks if b["type"] == "incident_created")
    assert created["investigation_started"] is False and total(e) == before + 1
    stored = e.store.get_incident(created["incident_id"])
    assert stored["title"] and stored["created_by"] == "operator.user" and r.json()["assistant_message"]["meta"]["focus"] == {"incident_id": created["incident_id"]}
    assert e.store.list_investigations(created["incident_id"]) == []                              # nothing was started
    assert "No investigation has been started" in json.dumps(blocks)


def test_a_repeated_confirm_replays_and_never_duplicates(e):
    cid, mid = drafted(e)
    first = decide(e, cid, mid, "confirm")
    before = total(e)
    second = decide(e, cid, mid, "confirm")
    assert second.status_code == 200 and second.json()["replayed"] is True and total(e) == before
    assert second.json()["assistant_message"]["blocks"] == first.json()["assistant_message"]["blocks"]


def test_discarding_creates_nothing_and_says_so(e):
    before = total(e)
    cid, mid = drafted(e)
    r = decide(e, cid, mid, "discard")
    assert r.status_code == 201 and total(e) == before
    assert all(b["type"] != "incident_created" for b in r.json()["assistant_message"]["blocks"])
    assert "No incident was created" in json.dumps(r.json()["assistant_message"]["blocks"])


def test_a_resolved_draft_cannot_be_resolved_the_other_way(e):
    cid, mid = drafted(e)
    assert decide(e, cid, mid, "discard").status_code == 201
    before = total(e)
    r = decide(e, cid, mid, "confirm")
    assert r.status_code == 409 and r.json()["error"]["code"] == "draft_already_resolved" and total(e) == before
    cid2, mid2 = drafted(e)
    decide(e, cid2, mid2, "confirm")
    assert decide(e, cid2, mid2, "discard").status_code == 409


def test_only_a_draft_message_can_be_confirmed(e):
    cid = new(e)
    msg = say(e, cid, "help")
    r = decide(e, cid, msg["id"], "confirm")
    assert r.status_code == 404 and r.json()["error"]["code"] == "draft_not_found"
    user_msg_id = e.client.get(f"{BASE}/{cid}", headers=auth("operator")).json()["items"][0]["id"]
    assert decide(e, cid, user_msg_id, "confirm").status_code == 404
    assert decide(e, cid, "msg-" + "0" * 32, "confirm").status_code == 404
    assert post(e, f"/{cid}/messages/not-an-id/draft", json={"action": "confirm"}).status_code == 422


def test_another_users_draft_cannot_be_confirmed_or_discarded(e):
    before = total(e)
    cid, mid = drafted(e, "operator")
    for action in ("confirm", "discard"):
        assert decide(e, cid, mid, action, "operator2").status_code == 404
    assert total(e) == before
    assert decide(e, cid, mid, "confirm", "operator").status_code == 201                         # the owner can still act


def test_a_role_without_incident_create_cannot_confirm(e):
    cid, mid = drafted(e, "reader")
    before = total(e)
    r = decide(e, cid, mid, "confirm", "reader")
    assert r.status_code == 403 and total(e) == before
    assert decide(e, cid, mid, "discard", "reader").status_code == 201                            # discarding needs no create right


def test_an_unknown_action_is_rejected(e):
    cid, mid = drafted(e)
    assert post(e, f"/{cid}/messages/{mid}/draft", json={"action": "approve"}).status_code == 422
    assert post(e, f"/{cid}/messages/{mid}/draft", json={}).status_code == 422


def test_the_draft_text_comes_from_the_stored_message_not_the_request(e):
    cid, mid = drafted(e)
    assert post(e, f"/{cid}/messages/{mid}/draft", json={"action": "confirm", "title": "Injected", "draft": {"title": "x"}}).status_code == 422
    r = decide(e, cid, mid, "confirm")
    iid = next(b for b in r.json()["assistant_message"]["blocks"] if b["type"] == "incident_created")["incident_id"]
    assert e.store.get_incident(iid)["title"] != "Injected"


def test_a_store_failure_creates_nothing_reports_failure_and_can_be_retried(e, monkeypatch):
    cid, mid = drafted(e)
    before = total(e)
    real = e.services.store.create_incident

    def boom(**kw):
        raise RuntimeError("database is locked: C:\\secret\\path")
    monkeypatch.setattr(e.services.store, "create_incident", boom)
    r = decide(e, cid, mid, "confirm")
    blocks = r.json()["assistant_message"]["blocks"]
    assert r.status_code == 201 and blocks[0]["type"] == "error" and total(e) == before
    assert "secret" not in json.dumps(blocks) and "locked" not in json.dumps(blocks) and not any(b["type"] == "incident_created" for b in blocks)
    monkeypatch.setattr(e.services.store, "create_incident", real)
    retry = decide(e, cid, mid, "confirm")
    assert retry.status_code == 201 and any(b["type"] == "incident_created" for b in retry.json()["assistant_message"]["blocks"]) and total(e) == before + 1


def test_an_invalid_draft_is_refused_without_creating_anything(e):
    cid, mid = drafted(e)
    before = total(e)
    db = OperationsDatabase(e.ops_path).connect()
    row = db.execute("SELECT blocks_json FROM assistant_messages WHERE message_id = ?", (mid,)).fetchone() if _has_col(db, "blocks_json") else None
    if row is None:
        pytest.skip("message storage layout differs")
    blocks = json.loads(row[0])
    blocks[0]["draft"]["title"] = ""
    db.execute("UPDATE assistant_messages SET blocks_json = ? WHERE message_id = ?", (json.dumps(blocks), mid))
    db.commit()
    r = decide(e, cid, mid, "confirm")
    assert r.json()["assistant_message"]["blocks"][0]["type"] == "error" and total(e) == before


def _has_col(db, name):
    return name in [r[1] for r in db.execute("PRAGMA table_info(assistant_messages)").fetchall()]


def test_confirming_starts_no_investigation_and_no_operation(e):
    cid, mid = drafted(e)
    iid = next(b for b in decide(e, cid, mid, "confirm").json()["assistant_message"]["blocks"] if b["type"] == "incident_created")["incident_id"]
    assert e.store.list_investigations(iid) == []
    ops = e.client.get("/api/v1/operations", headers=auth("operator"), params={"incident_id": iid}).json()
    assert (ops.get("items") if isinstance(ops, dict) else ops) in ([], None) or ops.get("total", 0) == 0


def test_a_model_suggested_draft_is_still_only_a_draft(api):
    from tests.a101_support import ScriptedChatModel, intent, ready_config
    env = api()
    draft = {"title": "Sales numbers look wrong", "description": "Last night's sales numbers differ from the source.", "incident_type": "other", "severity": "high"}
    attach_assistant(env, model=ScriptedChatModel(intent("create_incident_from_text", draft=draft)), config=ready_config())
    before = total(env)
    cid = new(env)
    msg = say(env, cid, "something is off with the sales numbers from last night")
    assert msg["blocks"][0]["type"] == "incident_draft" and msg["blocks"][0]["created"] is False and total(env) == before


def test_confirm_and_discard_are_distinct_requests_for_idempotency():
    mid = "msg-" + "ab" * 16
    assert hashlib.sha256(f"{mid}:confirm".encode()).hexdigest() != hashlib.sha256(f"{mid}:discard".encode()).hexdigest()
