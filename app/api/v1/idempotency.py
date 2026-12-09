"""``Idempotency-Key`` handling for mutating routes (Phase 6 document 8 §1; migration 4).

The same key from the same caller on the same route and resource returns the stored response with
``Idempotent-Replay: true``; the same key with a different body is ``409 idempotency_conflict``. Only successful responses
are stored: a refused request has changed nothing, so repeating it simply re-evaluates (every decision is itself
state-guarded and single-use).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Awaitable, Callable

from fastapi.responses import JSONResponse

from app.api.v1.errors import ApiError
from app.persistence.idempotency import KEY_PATTERN
from app.services.container import Services


def run_idempotent(services: Services, *, caller: str, route: str, key: str | None, payload: dict[str, Any],
                   action: Callable[[], tuple[int, Any]]) -> JSONResponse:
    store = services.idempotency
    if store is None:
        raise ApiError(503, "idempotency_unavailable", "Request de-duplication is not available in this configuration.")
    if key is None:
        raise ApiError(400, "idempotency_key_required", "This request needs an Idempotency-Key header.")
    if not KEY_PATTERN.match(key):
        raise ApiError(400, "invalid_idempotency_key", "The Idempotency-Key must be 16 to 64 characters: letters, digits, - or _.")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    stored = store.lookup(caller, route, key)
    if stored is not None:
        if stored.request_digest != digest:
            raise ApiError(409, "idempotency_conflict", "This Idempotency-Key was already used for a different request.")
        return JSONResponse(stored.body, status_code=stored.status_code, headers={"Idempotent-Replay": "true"})
    status, body = action()
    store.save(caller, route, key, digest, status, body)
    return JSONResponse(body, status_code=status)


async def run_idempotent_async(services: Services, *, caller: str, route: str, key: str | None, payload: dict[str, Any],
                               action: Callable[[], Awaitable[tuple[int, Any]]]) -> JSONResponse:
    """``run_idempotent`` for an async action (the Gateway's propose and execute routes). Same rules, same storage."""
    store = services.idempotency
    if store is None:
        raise ApiError(503, "idempotency_unavailable", "Request de-duplication is not available in this configuration.")
    if key is None:
        raise ApiError(400, "idempotency_key_required", "This request needs an Idempotency-Key header.")
    if not KEY_PATTERN.match(key):
        raise ApiError(400, "invalid_idempotency_key", "The Idempotency-Key must be 16 to 64 characters: letters, digits, - or _.")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    stored = store.lookup(caller, route, key)
    if stored is not None:
        if stored.request_digest != digest:
            raise ApiError(409, "idempotency_conflict", "This Idempotency-Key was already used for a different request.")
        return JSONResponse(stored.body, status_code=stored.status_code, headers={"Idempotent-Replay": "true"})
    status, body = await action()
    store.save(caller, route, key, digest, status, body)
    return JSONResponse(body, status_code=status)
