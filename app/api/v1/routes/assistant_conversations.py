"""Assistant conversations (Phase 10.1): the server-side API behind the Streamlit dashboard today and the React frontend later.

* Identity: a conversation belongs to the verified token SUBJECT (``Caller.subject``), never to anything the client sends. With no
  verifiable subject the route fails closed (403). ``dev_static`` authentication is a development verifier, not production identity:
  production use needs a real identity provider that yields a stable, unique subject per person (see docs/phase10-1-assistant-service.md).
* Authority: the routes grant NOTHING. Reads happen through the platform's own endpoints with the caller's own credential, so each
  role sees exactly what it could already see. The message endpoint never executes, submits, approves or cancels an operation.
* Another user's conversation is indistinguishable from a missing one (404).
* Messages are bounded (2,000 characters), history is paged, a repeated ``Idempotency-Key`` replays the stored answer, and sending is
  rate limited per person. No streaming: poll ``GET`` for the history.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Path, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from app.api.v1.errors import ApiError
from app.api.v1.security import Caller, authenticated, get_services
from app.assistant.backend import InternalApi, seg
from app.assistant.schemas import (CONVERSATION_ID, ConversationCreate, DraftDecision, ConversationOut, ConversationPage, MessageIn, MessageOut, MessagePage,
                                   SendResult)
from app.assistant.service import DraftForbidden, DraftNotFound, RateLimited, handle_message, resolve_draft
from app.persistence import StoreError
from app.persistence.assistant_conversations import (ConversationFull, ConversationNotFound, IdempotencyConflict, TooManyConversations)
from app.services.container import Services

router = APIRouter(tags=["assistant-conversations"], prefix="/assistant/conversations")
ConversationId = Path(pattern=CONVERSATION_ID)
IdempotencyKey = Header(default=None, alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_.:-]{8,64}$")


def _runtime(services: Services) -> Any:
    runtime = getattr(services, "assistant", None)
    if runtime is None:
        raise ApiError(503, "assistant_unavailable", "The assistant service is not available.")
    return runtime


def _owner(caller: Caller, runtime: Any = None) -> str:
    """The verified subject, or a refusal. Role names are never identities, and a subject the operator declared to be a SHARED credential
    (``ASSISTANT_SHARED_SUBJECTS``) is refused unless ``ASSISTANT_ALLOW_SHARED_DEV_IDENTITY`` is set (single-user development only)."""
    subject = caller.subject
    if not isinstance(subject, str) or not subject or len(subject) > 64 or subject in caller.identity.roles:
        raise ApiError(403, "identity_required", "A verified user identity is required for conversations.")
    if runtime is not None and subject in runtime.shared_subjects and not runtime.allow_shared:
        raise ApiError(403, "shared_identity_not_allowed",
                       "This credential is declared to be shared by several people, so private conversations cannot be kept for it.")
    return subject


def _out(row: dict[str, Any], runtime: Any, services: Services, owner: str) -> ConversationOut:
    """The conversation plus how far its owner identity can be trusted. Set here from server facts, never from the client."""
    return ConversationOut(**row, owner_scope="shared_service" if owner in runtime.shared_subjects else "principal",
                           authentication=str(getattr(services, "auth_status", "unknown")))


@contextmanager
def _mapped():
    """Translate the store's and the service's fixed exceptions into the API's one error shape."""
    try:
        yield
    except ConversationNotFound:
        raise ApiError(404, "conversation_not_found", "No such conversation.") from None
    except ConversationFull:
        raise ApiError(409, "conversation_full", "This conversation is full. Start a new one.") from None
    except TooManyConversations:
        raise ApiError(409, "too_many_conversations", "You have too many active conversations. Clear one first.") from None
    except IdempotencyConflict:
        raise ApiError(409, "idempotency_conflict", "That Idempotency-Key was already used for a different message.") from None
    except RateLimited as exc:
        raise ApiError(429, "rate_limited", "Too many messages. Try again shortly.", headers={"Retry-After": str(exc.retry_after)}) from None
    except StoreError:
        raise ApiError(503, "assistant_store_unavailable", "The conversation store is not available.") from None


@router.post("", response_model=ConversationOut, status_code=201)
async def create_conversation(body: ConversationCreate | None = None, caller: Caller = Depends(authenticated()),
                              services: Services = Depends(get_services)) -> ConversationOut:
    runtime = _runtime(services)
    owner = _owner(caller, runtime)
    with _mapped():
        row = await run_in_threadpool(runtime.store.create, owner, body.title if body else None)
    return _out(row, runtime, services, owner)


@router.get("", response_model=ConversationPage)
async def list_conversations(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=10000), include_archived: bool = False,
                             caller: Caller = Depends(authenticated()), services: Services = Depends(get_services)) -> ConversationPage:
    runtime = _runtime(services)
    owner = _owner(caller, runtime)
    with _mapped():
        rows, total = await run_in_threadpool(lambda: runtime.store.list_conversations(owner, limit=limit, offset=offset,
                                                                                       include_archived=include_archived))
    return ConversationPage(items=[_out(r, runtime, services, owner) for r in rows], total=total, limit=limit, offset=offset)


@router.get("/{conversation_id}", response_model=MessagePage)
async def get_conversation(conversation_id: str = ConversationId, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=10000),
                           caller: Caller = Depends(authenticated()), services: Services = Depends(get_services)) -> MessagePage:
    runtime = _runtime(services)
    owner = _owner(caller, runtime)
    with _mapped():
        conv = await run_in_threadpool(runtime.store.get, owner, conversation_id)
        items, total = await run_in_threadpool(lambda: runtime.store.messages(owner, conversation_id, limit=limit, offset=offset))
    return MessagePage(conversation=_out(conv, runtime, services, owner), items=[MessageOut(**m) for m in items], total=total, limit=limit, offset=offset)


@router.post("/{conversation_id}/messages", response_model=SendResult)
async def send_message(request: Request, response: Response, body: MessageIn, background: BackgroundTasks, conversation_id: str = ConversationId,
                       idempotency_key: str | None = IdempotencyKey, caller: Caller = Depends(authenticated()),
                       services: Services = Depends(get_services)) -> SendResult:
    """Understand one message and answer it from backend data. Nothing is executed, submitted, approved or cancelled here."""
    runtime = _runtime(services)
    owner = _owner(caller, runtime)
    with _mapped():
        result = await handle_message(runtime, services=services, app=request.app, caller=caller, conversation_id=conversation_id,
                                      text=body.content, request_id=getattr(request.state, "request_id", "unknown"), background=background,
                                      idempotency_key=idempotency_key)
    response.status_code = 200 if result["replayed"] else 201
    return SendResult(conversation=_out(result["conversation"], runtime, services, owner), user_message=MessageOut(**result["user"]),
                      assistant_message=MessageOut(**result["assistant"]), replayed=result["replayed"])


MessageId = Path(pattern=r"^msg-[0-9a-f]{32}$")


@router.post("/{conversation_id}/messages/{message_id}/draft", response_model=SendResult)
async def decide_incident_draft(body: DraftDecision, response: Response, request: Request, conversation_id: str = ConversationId,
                                message_id: str = MessageId, caller: Caller = Depends(authenticated()),
                                services: Services = Depends(get_services)) -> SendResult:
    """Confirm or discard an incident DRAFT the assistant showed. ``confirm`` creates the incident through the existing incident store
    (once, as the caller; the caller's role needs ``incident:create``) and reports the real result; it starts no investigation and creates no
    operation. The draft text comes from the stored message, never from this request. ``discard`` creates nothing."""
    runtime = _runtime(services)
    owner = _owner(caller, runtime)
    try:
        with _mapped():
            result = await resolve_draft(runtime, services=services, caller=caller, conversation_id=conversation_id, message_id=message_id,
                                         action=body.action, request_id=getattr(request.state, "request_id", "unknown"))
    except ApiError as exc:
        if exc.code == "idempotency_conflict":
            raise ApiError(409, "draft_already_resolved", "That draft was already confirmed or discarded.") from None
        raise
    except DraftNotFound:
        raise ApiError(404, "draft_not_found", "That message is not an incident draft in this conversation.") from None
    except DraftForbidden:
        raise ApiError(403, "forbidden", "You do not have permission to create incidents.") from None
    response.status_code = 200 if result["replayed"] else 201
    return SendResult(conversation=_out(result["conversation"], runtime, services, owner), user_message=MessageOut(**result["user"]),
                      assistant_message=MessageOut(**result["assistant"]), replayed=result["replayed"])


@router.delete("/{conversation_id}", response_model=ConversationOut)
async def clear_conversation(conversation_id: str = ConversationId, caller: Caller = Depends(authenticated()),
                             services: Services = Depends(get_services)) -> ConversationOut:
    """Archive the conversation and blank its stored messages. The rows stay (counts and sequence remain truthful); the content is gone."""
    runtime = _runtime(services)
    owner = _owner(caller, runtime)
    with _mapped():
        row = await run_in_threadpool(runtime.store.clear, owner, conversation_id)
    return _out(row, runtime, services, owner)


@router.get("/{conversation_id}/focus")
async def conversation_focus(request: Request, conversation_id: str = ConversationId, caller: Caller = Depends(authenticated()),
                             services: Services = Depends(get_services)) -> dict[str, Any]:
    """The incident / operation the conversation is about, with its CURRENT recorded status read live from the platform as the caller.
    This is how a client polls an investigation or an operation without asking the assistant again."""
    runtime = _runtime(services)
    owner = _owner(caller, runtime)
    with _mapped():
        recent = await run_in_threadpool(runtime.store.recent, owner, conversation_id, 6)
    focus: dict[str, str] = {}
    for m in reversed(recent):
        f = (m.get("meta") or {}).get("focus")
        if m["role"] == "assistant" and isinstance(f, dict):
            focus = {k: v for k, v in f.items() if k in ("incident_id", "operation_id") and isinstance(v, str)}
            break
    api = InternalApi(request.app, caller.credential, getattr(request.state, "request_id", "unknown"))
    out: dict[str, Any] = {"conversation_id": conversation_id, "incident": None, "investigations": [], "operation": None}
    if focus.get("incident_id"):
        s = await api.get(f"/incidents/{seg(focus['incident_id'])}/status")
        out["incident"] = s.data if s.ok else {"incident_id": focus["incident_id"], "error": s.code or s.kind}
        i = await api.get(f"/incidents/{seg(focus['incident_id'])}/investigations")
        out["investigations"] = (i.data or [])[:5] if i.ok and isinstance(i.data, list) else []
    if focus.get("operation_id"):
        o = await api.get(f"/operations/{seg(focus['operation_id'])}")
        out["operation"] = o.data if o.ok else {"operation_id": focus["operation_id"], "error": o.code or o.kind}
    return out
