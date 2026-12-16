"""Deterministic screening before any model call (Phase 8.4 steps 1 and 2).

The model is never asked whether a request is allowed. SQL, commands, code, arbitrary URLs and requests to change something are
recognised by the existing router's rules and refused with no model involved. Text that looks like an instruction aimed at an
AI is flagged, and a flagged message is answered by the deterministic router alone: the model does not see it.
This reduces risk; it does not claim to eliminate prompt injection. The real boundary is that the model has no write path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.agent.safety import find_injection_markers
from app.assistant import router
from app.assistant.redaction import sanitise

Verdict = Literal["ok", "refuse", "injection"]


@dataclass(frozen=True)
class Screen:
    verdict: Verdict
    intent: str | None = None                 # the refusal intent when verdict == "refuse"
    markers: tuple[str, ...] = ()
    reason: str = ""


def screen(message: str) -> Screen:
    text = " ".join((message or "").split())
    det = router.route(text)                  # no identifiers needed: SQL, command and action requests do not depend on them
    if det.kind in (router.SQL_REQUEST, router.UNSAFE_REQUEST, router.ACTION_REQUEST):
        return Screen("refuse", det.kind, reason=det.note)
    markers = tuple(find_injection_markers(text))
    if markers:
        return Screen("injection", markers=markers, reason="the message contains instruction-like text aimed at an AI")
    return Screen("ok")


def clean_for_model(text: str, limit: int, *, backend_data: bool = False) -> str:
    """Redact secrets (before capping), collapse whitespace and cap the length of anything stored or sent to a provider."""
    return sanitise(text, limit, backend_data=backend_data)
