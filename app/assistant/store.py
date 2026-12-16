"""Conversation storage (Phase 8.3): a small interface and the one implementation that is safe today.

``SessionConversationStore`` keeps conversations in memory for ONE browser session. Isolation is structural: each browser
session builds its own store, every operation also names the owner, and a conversation is found only under that owner, so
another session or user cannot reach it by guessing an identifier.

The owner is an opaque random session token. It is NOT a user: the platform has a shared viewer token and no per-user identity,
so a durable, user-scoped store is deliberately not offered. ``open_store("persistent")`` refuses until Phase 8.0 provides a
trustworthy principal (see PHASE-8.3-CONTEXT-AND-MEMORY-DESIGN.md for the persistent design and its prerequisites).

Retention: content older than the TTL is erased by ``purge_expired`` (called on every assistant turn) or on next access, whichever
comes first. Everything is in this process's memory and disappears when the process or the browser session ends.
"""

from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Protocol

from app.assistant.models import Conversation, Focus, Message


class StoreError(Exception):
    """Base class. Messages are fixed and carry no conversation content."""


class ConversationNotFound(StoreError):
    pass


class ConversationAccessDenied(StoreError):
    pass


class StoreUnavailable(StoreError):
    pass


class PersistenceNotAvailable(StoreError):
    pass


@dataclass(frozen=True)
class SessionOwner:
    """An opaque per-browser-session token. Not an identity, not a credential, never shown or logged."""
    id: str

    @staticmethod
    def new() -> "SessionOwner":
        return SessionOwner(secrets.token_hex(16))

    def __repr__(self) -> str:
        return "SessionOwner(<opaque>)"


class ConversationStore(Protocol):
    def get_or_create(self, owner: SessionOwner, conversation_id: str) -> Conversation: ...
    def append(self, owner: SessionOwner, conversation_id: str, message: Message) -> Conversation: ...
    def set_focus(self, owner: SessionOwner, conversation_id: str, focus: Focus) -> None: ...
    def clear(self, owner: SessionOwner, conversation_id: str) -> None: ...
    def purge_expired(self) -> int: ...


class SessionConversationStore:
    def __init__(self, *, ttl_seconds: int = 3600, max_messages: int = 200,
                 clock: Callable[[], datetime] | None = None):
        self._ttl = timedelta(seconds=ttl_seconds)
        self._max_messages = max_messages
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._data: dict[tuple[str, str], Conversation] = {}
        self.fail = False                                   # test hook: simulate an unavailable store

    def _check(self) -> None:
        if self.fail:
            raise StoreUnavailable("The conversation store is unavailable.")

    def _expired(self, conv: Conversation) -> bool:
        return self._clock() - conv.updated_at > self._ttl

    def _find(self, owner: SessionOwner, conversation_id: str) -> Conversation | None:
        conv = self._data.get((owner.id, conversation_id))
        if conv is not None and conv.owner_id != owner.id:   # defence in depth: the key already includes the owner
            raise ConversationAccessDenied("That conversation belongs to another session.")
        return conv

    def get_or_create(self, owner: SessionOwner, conversation_id: str) -> Conversation:
        """The owner's conversation. One whose time is up (or that housekeeping already emptied) comes back EMPTY and marked
        ``expired`` exactly once, so the assistant can say its context ended instead of silently guessing."""
        with self._lock:
            self._check()
            conv = self._find(owner, conversation_id)
            if conv is not None and (conv.status == "expired" or self._expired(conv)):
                now = self._clock()
                self._data[(owner.id, conversation_id)] = Conversation(id=conversation_id, owner_id=owner.id, status="active",
                                                                       created_at=now, updated_at=now)
                return Conversation(id=conversation_id, owner_id=owner.id, status="expired", created_at=now, updated_at=now)
            if conv is None:
                conv = Conversation(id=conversation_id, owner_id=owner.id, created_at=self._clock(), updated_at=self._clock())
                self._data[(owner.id, conversation_id)] = conv
            return conv.model_copy(deep=True)

    def append(self, owner: SessionOwner, conversation_id: str, message: Message) -> Conversation:
        with self._lock:
            self._check()
            conv = self._find(owner, conversation_id)
            if conv is None:
                raise ConversationNotFound("No such conversation in this session.")
            conv.messages.append(message.model_copy(update={"seq": len(conv.messages) + 1}))
            del conv.messages[: max(0, len(conv.messages) - self._max_messages)]
            conv.status, conv.updated_at = "active", self._clock()
            return conv.model_copy(deep=True)

    def set_focus(self, owner: SessionOwner, conversation_id: str, focus: Focus) -> None:
        with self._lock:
            self._check()
            conv = self._find(owner, conversation_id)
            if conv is None:
                raise ConversationNotFound("No such conversation in this session.")
            conv.focus = focus.model_copy(deep=True)
            conv.updated_at = self._clock()

    def clear(self, owner: SessionOwner, conversation_id: str) -> None:
        """Forget this conversation's messages and focus. This removes the references this store holds; it is not a claim
        about memory the Python runtime may still hold until garbage collection."""
        with self._lock:
            self._check()
            self._find(owner, conversation_id)
            self._data.pop((owner.id, conversation_id), None)

    def purge_expired(self) -> int:
        """Erase the CONTENT of conversations past their TTL, leaving an empty ``expired`` marker so the next turn can say so.
        Markers themselves are removed after a further TTL. Returns the number of conversations whose content was erased.
        Operates only on this store, which belongs to one browser session."""
        with self._lock:
            self._check()
            erased = 0
            for key, conv in list(self._data.items()):
                age = self._clock() - conv.updated_at
                if conv.status == "expired":
                    if age > self._ttl * 2:
                        del self._data[key]
                elif age > self._ttl:
                    self._data[key] = Conversation(id=conv.id, owner_id=conv.owner_id, status="expired",
                                                   created_at=conv.created_at, updated_at=conv.updated_at)
                    erased += 1
            return erased


def open_store(kind: str, *, ttl_seconds: int = 3600, clock: Callable[[], datetime] | None = None) -> ConversationStore:
    if kind == "session":
        return SessionConversationStore(ttl_seconds=ttl_seconds, clock=clock)
    raise PersistenceNotAvailable("Durable conversations are not available: they need a verified user identity (Phase 8.0).")
