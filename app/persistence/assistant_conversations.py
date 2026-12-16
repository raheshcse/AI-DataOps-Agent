"""Durable assistant conversations (Phase 10.1, migration 8).

* Every conversation belongs to ONE owner: the authenticated token subject taken from the verified auth context by the API layer. The
  store never accepts an owner from a request body, and every read and write names the owner. Another owner's conversation is
  indistinguishable from a missing one (``ConversationNotFound``), so an identifier cannot be probed.
* Messages are numbered in sequence. Appending allocates the number inside one ``BEGIN IMMEDIATE`` transaction, so concurrent writers
  (several API workers) can never produce a duplicate or a gap.
* History is bounded: at most ``MAX_MESSAGES`` per conversation and ``MAX_ACTIVE`` active conversations per owner. Nothing is
  silently dropped: reaching a bound is a refusal the caller reports.
* "Clear" archives the conversation and blanks its stored content in place (an UPDATE). There is no row removal anywhere in this module.
* A replayed ``Idempotency-Key`` returns the stored answer instead of running the message again; the same key with a different message
  is a conflict.
* Model-call metadata (task, model, prompt version, tokens, latency, result) is recorded WITHOUT prompts, answers or secrets.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from typing import Any

from app.persistence.database import OperationsDatabase, StoreError

MAX_MESSAGES = 400
MAX_ACTIVE = 50
MAX_TITLE = 80


class ConversationNotFound(Exception):
    """Missing, archived-and-cleared, or owned by someone else: the three are deliberately indistinguishable."""


class ConversationFull(Exception):
    """The conversation reached MAX_MESSAGES."""


class TooManyConversations(Exception):
    """The owner already has MAX_ACTIVE active conversations."""


class IdempotencyConflict(Exception):
    """The key was already used for a different message."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _conv(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["conversation_id"], "title": row["title"], "status": row["status"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "message_count": int(row["message_count"])}


def _msg(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["message_id"], "seq": int(row["seq"]), "role": row["role"], "created_at": row["created_at"],
            "content": row["content"], "intent": row["intent"], "blocks": json.loads(row["blocks_json"] or "[]"),
            "meta": json.loads(row["meta_json"]) if row["meta_json"] else None}


class AssistantConversationStore:
    def __init__(self, database: OperationsDatabase) -> None:
        self._db = database

    # ------------------------------------------------------------------------------------------------------ conversations
    def create(self, owner: str, title: str | None = None) -> dict[str, Any]:
        owner = self._owner(owner)
        now = _now()
        cid = "cnv-" + uuid.uuid4().hex
        title = (title or "New conversation").strip()[:MAX_TITLE] or "New conversation"
        try:
            with closing(self._db.connect()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    active = conn.execute("SELECT COUNT(*) FROM assistant_conversations WHERE owner_subject = ? AND status = 'active'",
                                          (owner,)).fetchone()[0]
                    if active >= MAX_ACTIVE:
                        raise TooManyConversations()
                    conn.execute("INSERT INTO assistant_conversations (conversation_id, owner_subject, title, status, created_at, "
                                 "updated_at) VALUES (?, ?, ?, 'active', ?, ?)", (cid, owner, title, now, now))
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        return {"id": cid, "title": title, "status": "active", "created_at": now, "updated_at": now, "message_count": 0}

    def get(self, owner: str, conversation_id: str) -> dict[str, Any]:
        owner = self._owner(owner)
        try:
            with closing(self._db.connect()) as conn:
                row = conn.execute("SELECT * FROM assistant_conversations WHERE conversation_id = ? AND owner_subject = ?",
                                   (conversation_id, owner)).fetchone()
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        if row is None:
            raise ConversationNotFound()
        return _conv(row)

    def list_conversations(self, owner: str, *, limit: int = 20, offset: int = 0, include_archived: bool = False) -> tuple[list[dict[str, Any]], int]:
        owner = self._owner(owner)
        where = "owner_subject = ?" + ("" if include_archived else " AND status = 'active'")
        try:
            with closing(self._db.connect()) as conn:
                total = conn.execute(f"SELECT COUNT(*) FROM assistant_conversations WHERE {where}", (owner,)).fetchone()[0]
                rows = conn.execute(f"SELECT * FROM assistant_conversations WHERE {where} ORDER BY updated_at DESC, conversation_id "
                                    "LIMIT ? OFFSET ?", (owner, max(1, min(limit, 100)), max(0, offset))).fetchall()
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        return [_conv(r) for r in rows], int(total)

    def clear(self, owner: str, conversation_id: str) -> dict[str, Any]:
        """Archive the conversation and blank every stored message body, the replay keys and the title. The owner stays; the rows stay
        (so sequence numbers and counts remain truthful); the content is gone. Idempotent."""
        owner = self._owner(owner)
        now = _now()
        try:
            with closing(self._db.connect()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute("SELECT * FROM assistant_conversations WHERE conversation_id = ? AND owner_subject = ?",
                                       (conversation_id, owner)).fetchone()
                    if row is None:
                        raise ConversationNotFound()
                    conn.execute("UPDATE assistant_messages SET content = NULL, blocks_json = '[]', meta_json = NULL "
                                 "WHERE conversation_id = ?", (conversation_id,))
                    conn.execute("UPDATE assistant_message_keys SET request_digest = 'cleared' WHERE conversation_id = ?", (conversation_id,))
                    conn.execute("UPDATE assistant_conversations SET status = 'archived', title = 'Cleared conversation', "
                                 "updated_at = ?, cleared_at = ? WHERE conversation_id = ?", (now, now, conversation_id))
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        return self.get(owner, conversation_id)

    # ---------------------------------------------------------------------------------------------------------- messages
    def messages(self, owner: str, conversation_id: str, *, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        self.get(owner, conversation_id)                     # ownership check first
        try:
            with closing(self._db.connect()) as conn:
                total = conn.execute("SELECT COUNT(*) FROM assistant_messages WHERE conversation_id = ?", (conversation_id,)).fetchone()[0]
                rows = conn.execute("SELECT * FROM assistant_messages WHERE conversation_id = ? ORDER BY seq LIMIT ? OFFSET ?",
                                    (conversation_id, max(1, min(limit, 200)), max(0, offset))).fetchall()
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        return [_msg(r) for r in rows], int(total)

    def message(self, owner: str, conversation_id: str, message_id: str) -> dict[str, Any] | None:
        """One stored message of the caller's own conversation, or ``None``. Ownership is checked first (404 for another person's)."""
        self.get(owner, conversation_id)
        try:
            with closing(self._db.connect()) as conn:
                row = conn.execute("SELECT * FROM assistant_messages WHERE conversation_id = ? AND message_id = ?",
                                   (conversation_id, message_id)).fetchone()
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        return _msg(row) if row else None

    def recent(self, owner: str, conversation_id: str, count: int = 6) -> list[dict[str, Any]]:
        self.get(owner, conversation_id)
        try:
            with closing(self._db.connect()) as conn:
                rows = conn.execute("SELECT * FROM assistant_messages WHERE conversation_id = ? ORDER BY seq DESC LIMIT ?",
                                    (conversation_id, max(1, min(count, 50)))).fetchall()
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        return [_msg(r) for r in reversed(rows)]

    def replay(self, owner: str, conversation_id: str, key: str, digest: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """The stored (user, assistant) pair for a key used before, ``None`` for a new key. A reused key with another message conflicts."""
        self.get(owner, conversation_id)
        try:
            with closing(self._db.connect()) as conn:
                k = conn.execute("SELECT * FROM assistant_message_keys WHERE conversation_id = ? AND idempotency_key = ?",
                                 (conversation_id, key)).fetchone()
                if k is None:
                    return None
                if k["request_digest"] != digest:
                    raise IdempotencyConflict()
                rows = {r["message_id"]: _msg(r) for r in conn.execute(
                    "SELECT * FROM assistant_messages WHERE message_id IN (?, ?)", (k["user_message_id"], k["assistant_message_id"]))}
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        return rows[k["user_message_id"]], rows[k["assistant_message_id"]]

    def append_exchange(self, owner: str, conversation_id: str, *, user_text: str, assistant: dict[str, Any],
                        key: str | None = None, digest: str = "") -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        """Store the user message and the assistant answer as ONE transaction with consecutive sequence numbers."""
        owner = self._owner(owner)
        now = _now()
        ids = ("msg-" + uuid.uuid4().hex, "msg-" + uuid.uuid4().hex)
        try:
            with closing(self._db.connect()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute("SELECT * FROM assistant_conversations WHERE conversation_id = ? AND owner_subject = ? "
                                       "AND status = 'active'", (conversation_id, owner)).fetchone()
                    if row is None:
                        raise ConversationNotFound()
                    if int(row["message_count"]) + 2 > MAX_MESSAGES:
                        raise ConversationFull()
                    seq = int(row["next_seq"])
                    conn.execute("INSERT INTO assistant_messages (message_id, conversation_id, seq, role, created_at, content, intent, "
                                 "blocks_json, meta_json) VALUES (?, ?, ?, 'user', ?, ?, NULL, '[]', NULL)",
                                 (ids[0], conversation_id, seq, now, user_text))
                    conn.execute("INSERT INTO assistant_messages (message_id, conversation_id, seq, role, created_at, content, intent, "
                                 "blocks_json, meta_json) VALUES (?, ?, ?, 'assistant', ?, NULL, ?, ?, ?)",
                                 (ids[1], conversation_id, seq + 1, now, assistant.get("intent"),
                                  json.dumps(assistant.get("blocks", []), ensure_ascii=True),
                                  json.dumps(assistant["meta"], ensure_ascii=True) if assistant.get("meta") else None))
                    title = row["title"]
                    if title == "New conversation":
                        title = " ".join(user_text.split())[:MAX_TITLE] or title
                    conn.execute("UPDATE assistant_conversations SET next_seq = ?, message_count = message_count + 2, updated_at = ?, "
                                 "title = ? WHERE conversation_id = ?", (seq + 2, now, title, conversation_id))
                    if key:
                        conn.execute("INSERT INTO assistant_message_keys (conversation_id, idempotency_key, request_digest, user_message_id, "
                                     "assistant_message_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                                     (conversation_id, key, digest, ids[0], ids[1], now))
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
        except sqlite3.IntegrityError as exc:
            if key:                                           # a concurrent request with the same key won the race: replay its answer
                replay = self.replay(owner, conversation_id, key, digest)
                if replay is not None:
                    return self.get(owner, conversation_id), replay[0], replay[1]
            raise StoreError("assistant_store_failed") from exc
        except sqlite3.Error as exc:
            raise StoreError("assistant_store_failed") from exc
        user = {"id": ids[0], "seq": seq, "role": "user", "created_at": now, "content": user_text, "intent": None, "blocks": [], "meta": None}
        reply = {"id": ids[1], "seq": seq + 1, "role": "assistant", "created_at": now, "content": None, "intent": assistant.get("intent"),
                 "blocks": assistant.get("blocks", []), "meta": assistant.get("meta")}
        return self.get(owner, conversation_id), user, reply

    # ------------------------------------------------------------------------------------------------------ model calls
    def record_model_call(self, **fields: Any) -> None:
        """Metadata only: no prompt, no answer, no secret. A failure to record never changes the answer."""
        cols = ("conversation_id", "request_id", "task", "intent", "provider", "model", "prompt_version", "started_at", "completed_at",
                "prompt_tokens", "completion_tokens", "estimated", "est_cost_usd", "result", "error_kind", "latency_ms")
        values = [fields.get(c) for c in cols]
        try:
            with closing(self._db.connect()) as conn:
                conn.execute(f"INSERT INTO assistant_model_calls (call_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
                             ("mc-" + uuid.uuid4().hex, *values))
        except sqlite3.Error:
            return

    def model_calls(self, owner: str, conversation_id: str) -> list[dict[str, Any]]:
        self.get(owner, conversation_id)
        with closing(self._db.connect()) as conn:
            rows = conn.execute("SELECT * FROM assistant_model_calls WHERE conversation_id = ? ORDER BY started_at", (conversation_id,))
            return [dict(r) for r in rows]

    @staticmethod
    def _owner(owner: str) -> str:
        """Fail closed: no identity, no conversation. The owner must be the verified token subject (1-64 safe characters)."""
        if not isinstance(owner, str) or not owner or len(owner) > 64 or not all(c.isalnum() or c in "_.@-" for c in owner):
            raise ConversationNotFound()
        return owner
