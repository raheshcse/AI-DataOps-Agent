"""AGT-PN-07 Data handling (Phase 8.6): a deterministic check BEFORE any model/provider egress.

The VSL gates run in the backend; this check runs where the model call is made, so it is an application-level control with the
same shape as a PreNode (a list of failure codes; empty means every precondition holds). It is NOT a compiled VSL gate and the
report says so. Backend output is untrusted data: it may reach a model only redacted, bounded, and only from capabilities the
registry marks ``llm_permitted``. Raw credentials and row values never qualify.
"""

from __future__ import annotations

import json
from typing import Any

from app.assistant.redaction import redact_secrets

MAX_EGRESS_BYTES = 24_000
_SECRET_KEYS = ("password", "passwd", "secret", "token", "api_key", "apikey", "authorization", "credential", "connection_string")


def _walk(value: Any, depth: int = 0):
    if depth > 8:
        yield "too_deep", None
        return
    if isinstance(value, dict):
        for k, v in value.items():
            yield "key", str(k)
            yield from _walk(v, depth + 1)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _walk(v, depth + 1)
    elif isinstance(value, str):
        yield "str", value


def egress_failures(payload: Any) -> tuple[str, ...]:
    """Reasons ``payload`` may not be sent to a model. Empty means it may."""
    try:
        text = json.dumps(payload, default=str)
    except (TypeError, ValueError):
        return ("payload_not_serialisable",)
    out: list[str] = []
    if len(text.encode("utf-8")) > MAX_EGRESS_BYTES:
        out.append("payload_too_large")
    for kind, item in _walk(payload):
        if kind == "too_deep":
            out.append("payload_too_deep")
        elif kind == "key" and any(s in item.lower() for s in _SECRET_KEYS):
            out.append("secret_like_field")
        elif kind == "str" and redact_secrets(item).changed:
            out.append("unredacted_secret")
    return tuple(dict.fromkeys(out))
