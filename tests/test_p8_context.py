"""Phase 8.3: session-scoped conversation context and the store. No network."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from dashboard import chat_engine as engine
from dashboard.assistant.context import ContextManager
from dashboard.assistant.models import Message
from dashboard.assistant.store import (ConversationNotFound, PersistenceNotAvailable, SessionConversationStore, SessionOwner,
                                        StoreUnavailable, open_store)
from tests.assistant_support import FakeClient, SECRET, config


class Clock:
    def __init__(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


def fresh(ttl=3600, **cfg):
    clock = Clock()
    store = SessionConversationStore(ttl_seconds=ttl, clock=clock)
    owner = SessionOwner.new()
    return clock, store, owner, ContextManager(store, owner, config(**cfg))


def reply_for(text, client=None):
    return engine.answer(client or FakeClient(), text)


def test_messages_keep_their_order_and_are_numbered():
    _, store, owner, ctx = fresh()
    conv = ctx.load("c1")
    ctx.record(conv, user_text="list incidents", reply=reply_for("list incidents"), intent="incidents", subject=None)
    out = ctx.load("c1")
    assert [m.role for m in out.messages] == ["user", "assistant"] and [m.seq for m in out.messages] == [1, 2]
    assert out.focus.last_intent == "incidents" and [r.id for r in out.focus.candidates] == ["INC-1001", "INC-1002"]


def test_one_session_cannot_read_or_clear_another_sessions_conversation():
    _, store, owner, ctx = fresh()
    ctx.record(ctx.load("c1"), user_text="list incidents", reply=reply_for("list incidents"), intent="incidents", subject=None)
    other = ContextManager(store, SessionOwner.new(), config())
    assert other.load("c1").messages == []                       # same id, different owner: empty
    other.clear("c1")
    assert len(ctx.load("c1").messages) == 2                      # untouched


def test_owner_token_is_opaque():
    owner = SessionOwner.new()
    assert owner.id not in repr(owner) and len(owner.id) >= 32


def test_expired_conversation_is_dropped_and_reported():
    clock, store, owner, ctx = fresh(ttl=60)
    ctx.record(ctx.load("c1"), user_text="list incidents", reply=reply_for("list incidents"), intent="incidents", subject=None)
    clock.advance(61)
    conv = ctx.load("c1")
    assert conv.status == "expired" and conv.messages == [] and conv.focus.last_intent is None
    assert store.purge_expired() == 0


def test_clear_removes_messages_and_focus():
    _, store, owner, ctx = fresh()
    ctx.record(ctx.load("c1"), user_text="x", reply=reply_for("list incidents"), intent="incidents", subject=None)
    ctx.clear("c1")
    assert ctx.load("c1").messages == [] and ctx.load("c1").focus.last_intent is None


def test_stored_text_is_redacted_and_bounded_and_never_holds_raw_secrets():
    _, store, owner, ctx = fresh()
    long = "list incidents " + "x" * 5000 + " " + SECRET
    r = engine.Reply(markdown="ok " + SECRET + "y" * 3000, intent="incidents")
    ctx.record(ctx.load("c1"), user_text=long, reply=r, intent="incidents", subject=None)
    for m in ctx.load("c1").messages:
        assert SECRET not in m.text and len(m.text) <= 1000


def test_model_context_is_bounded_and_excludes_credentials():
    _, store, owner, ctx = fresh(context_max_turns=2, context_max_chars=500)
    for i in range(10):
        ctx.record(ctx.load("c1"), user_text=f"show failed runs {i} {SECRET}", reply=reply_for("failed runs"), intent="runs", subject=None)
    out = ctx.model_context(ctx.load("c1"))
    assert len(str(out)) <= 700 and SECRET not in str(out) and len(out["recent"]) <= 4


def test_store_failure_is_an_exception_the_caller_can_absorb():
    _, store, owner, ctx = fresh()
    store.fail = True
    with pytest.raises(StoreUnavailable):
        ctx.load("c1")


def test_unknown_conversation_cannot_be_appended_to():
    _, store, owner, _ = fresh()
    with pytest.raises(ConversationNotFound):
        store.append(owner, "ghost", Message(seq=1, role="user", text="x"))


def test_persistent_store_fails_closed():
    with pytest.raises(PersistenceNotAvailable):
        open_store("persistent")


# ------------------------------------------------------------------------------------------------ follow-ups
def _with_incidents(ids=("INC-1001", "INC-1002")):
    _, store, owner, ctx = fresh()
    client = FakeClient(incidents=ids)
    ctx.record(ctx.load("c1"), user_text="list incidents", reply=reply_for("list incidents", client), intent="incidents", subject=None)
    return ctx, ctx.load("c1")


def test_ordinal_follow_up_resolves_to_a_listed_incident():
    ctx, conv = _with_incidents()
    f = ctx.resolve_followup(conv, "show the second one", incident_ids=["INC-1001", "INC-1002"], operation_ids=[])
    assert f.intent.kind == "incident" and f.intent.subject == "INC-1002"


def test_ambiguous_reference_asks_instead_of_guessing():
    ctx, conv = _with_incidents()
    f = ctx.resolve_followup(conv, "tell me about that incident", incident_ids=["INC-1001", "INC-1002"], operation_ids=[])
    assert f.intent is None and "INC-1001" in f.question and "INC-1002" in f.question


def test_single_candidate_follow_up_never_starts_an_investigation():
    ctx, conv = _with_incidents(("INC-1001",))
    f = ctx.resolve_followup(conv, "investigate that incident", incident_ids=["INC-1001"], operation_ids=[])
    assert f.intent.kind in ("incident", "report") and f.intent.kind != "investigate"


def test_follow_up_for_an_item_the_backend_no_longer_lists_asks_again():
    ctx, conv = _with_incidents(("INC-1001",))
    f = ctx.resolve_followup(conv, "the first one", incident_ids=[], operation_ids=[])
    assert f.intent is None and "INC-1001" in f.question


def test_message_with_its_own_identifier_is_not_treated_as_a_follow_up():
    ctx, conv = _with_incidents()
    assert ctx.resolve_followup(conv, "show that INC-1001", incident_ids=["INC-1001", "INC-1002"], operation_ids=[]) is None
