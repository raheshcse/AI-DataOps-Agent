# Phase 8.3: Conversation Context and Memory Design

## What is remembered (session only)
Per conversation: the last messages (redacted, ≤1000 chars each, ≤200 kept), and a **focus**: the last intent, the subject (incident/operation id), the identifiers listed in the last result (≤10), and a bounded **result digest** (≤3 tables × `max_explain_rows` rows, cell text capped, ≤16 key/value pairs). Not stored: tokens, headers, raw backend bodies, SQL, anything outside what the screen already showed.

## Identity and isolation
The platform has a shared viewer token and **no per-user identity**. A `SessionOwner` is a random opaque token created per browser session. Conversations are keyed `(owner, conversation_id)`; each browser session builds its own store; a mismatch raises `ConversationAccessDenied`. This isolates sessions, **not users**: two people sharing one browser session share it.

## Lifecycle
Created lazily; touched on each turn; **expires** after `ASSISTANT_CONTEXT_TTL_SECONDS` (default 3600) of inactivity, in which case the next open returns an empty conversation marked `expired` and a follow-up gets an explicit "context has expired" question; **cleared** by the *Clear conversation* button (removes the store's references; it is not a claim about interpreter memory until garbage collection); gone when the session ends.

## Using context
* Deterministic first: a message with a reference marker and no identifier of its own resolves through the focus (ordinals: first/second/third/last; pronouns for a single candidate). More than one candidate and no ordinal ⇒ a question listing them. An item the backend no longer lists ⇒ "name it again".
* Follow-ups map to `REPORT`/`INCIDENT`/`OPERATION` only, never to an investigation.
* For the model, only a bounded slice is sent: ≤`context_max_turns` turns, 200 chars each, trimmed to `context_max_chars`, plus focus ids.

## Failure behaviour
Store unavailable ⇒ the question is answered without context and the reply says context is unavailable. Model failure with context present ⇒ the deterministic follow-up still works (it needs no model).

## Persistent memory: deliberately not built
`open_store("persistent")` raises `PersistenceNotAvailable`. Prerequisites before it can exist: a verified per-user principal (Phase 8.0), a retention/deletion policy and a user-facing delete, encryption at rest for stored text, an access-audit trail, and a decision on what may be stored. Until then the privacy position is simple: nothing survives the session.

## Lifecycle and follow-up order (corrected)
* Every turn runs housekeeping: `purge_expired()` erases the content of conversations past the TTL and leaves an empty `expired` tombstone, so the user is told once that the context expired. Tombstones are removed after twice the TTL. Purging is scoped to its own store and cannot affect another session.
* The meter prunes idle sessions; `close()` forgets one.
* Conversations are keyed by an opaque session owner plus a conversation id. Two conversations in one session do not share context; clearing one leaves the other intact.
* Follow-up resolution runs **before** the keyword anchor, but only when a reference is present *and* the message names no other subject. "Show incidents from the last week" is not a reference; "show the second incident" is. A reference never resolves to an item the backend no longer lists, and never to an investigation.
