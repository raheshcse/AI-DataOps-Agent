"""The VerbaLedger port (Phase 6 document 7 §2; Phase 7 milestone 7.7).

The Gateway, the governed executor and the outbox publisher depend on this small interface, not on a file or on immudb.
``RecorderLedgerPort`` adapts the existing ``GovernanceRecorder`` (the hash-chained JSONL VerbaLedger, or the same file plus
the vsl-core immudb replica when ``LEDGER_BACKEND=immudb`` is configured). A future immudb-native service satisfies the
same interface. Nothing here holds a credential, and nothing here makes immudb mandatory.

Rules this module enforces:
* Every event has a closed event code, a decision id, and (for operation events) the operation id. A record that lacks a
  required identifier is refused before anything is written.
* Payload values are codes, ids, digests, counts and booleans only: no free text, no row values, no secrets (DATA-007).
* ``commit`` is a verified write: the entry is read back from the store and must carry the same event id, or the commit
  fails (ASSUR-004). A failed commit raises ``GovernanceLedgerError``; callers fail closed.
* ``verify`` returning anything but ``ok`` is never treated as verified.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from vsl_core.exceptions import AutomationDeniedException

from app.governance.ledger import GovernanceLedgerError, GovernanceRecorder

# Event codes follow Phase 5 document 8 / Phase 6 document 7 §3. Operation events (EV-01 to EV-23) must name an operation.
EVENT_CODES: dict[str, str] = {
    "EV-01": "operation_proposed", "EV-02": "proposal_validated", "EV-03": "risk_classified", "EV-04": "target_resolved",
    "EV-05": "policy_evaluated", "EV-08": "authorisation_decided", "EV-13": "policy_set_changed",
    "EV-14": "execution_revalidated", "EV-15": "execution_claimed", "EV-16": "execution_intent",
    "EV-17": "execution_result", "EV-18": "verification_result", "EV-19": "operation_final", "EV-20": "operation_uncertain",
    "EV-23": "protected_path_aborted", "EV-32": "ledger_degraded", "EV-33": "ledger_recovered",
}
SYSTEM_EVENTS = frozenset({"EV-32", "EV-33"})

# PROVISIONAL assistant events (Phase 8.6, assessment section 11.4). Owner decision D-6 (the numbering) is NOT yet taken, so these
# codes are INACTIVE: ``LedgerEvent.validate`` refuses them unless the owner sets ASSISTANT_EVENT_CODES_RATIFIED=1. They are a
# separate table so the protected-path vocabulary above is byte-for-byte unchanged. They need a decision id, not an operation id.
ASSISTANT_EVENT_CODES: dict[str, str] = {
    "EV-A01": "agent_invocation_admitted", "EV-A02": "agent_invocation_denied", "EV-A03": "agent_invocation_completed",
    "EV-A04": "agent_invocation_failed", "EV-A05": "agent_policy_lifecycle", "EV-A06": "agent_class_d_attempt",
}
ASSISTANT_RATIFIED_ENV = "ASSISTANT_EVENT_CODES_RATIFIED"


def assistant_events_active(env: Mapping[str, str] | None = None) -> bool:
    import os
    return str((os.environ if env is None else env).get(ASSISTANT_RATIFIED_ENV, "")).strip() == "1"


def event_outcome(code: str) -> str:
    return EVENT_CODES.get(code) or ASSISTANT_EVENT_CODES.get(code, "")
# Events that may be written before any operation exists: a refused proposal (EV-02) and the ledger-mode events.
OPERATION_OPTIONAL = SYSTEM_EVENTS | {"EV-02"}
_CODE = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_RESERVED_KEYS = frozenset({"event", "event_id", "outcome", "operation_id", "drift_detected", "action"})
MAX_FIELDS = 30


def new_event_id() -> str:
    return "evt-" + uuid.uuid4().hex


class LedgerEventInvalid(ValueError):
    """The event would not be a valid record (missing identifier, free text, unknown code). Nothing was written."""


@dataclass(frozen=True)
class LedgerEvent:
    event_code: str
    decision_id: str
    operation_id: str | None
    fields: Mapping[str, Any] = field(default_factory=dict)
    caused_by: str | None = None
    event_id: str = field(default_factory=new_event_id)

    @property
    def outcome(self) -> str:
        return event_outcome(self.event_code)

    def validate(self) -> None:
        assistant = self.event_code in ASSISTANT_EVENT_CODES
        if assistant and not assistant_events_active():
            raise LedgerEventInvalid("assistant_event_codes_not_ratified")
        if self.event_code not in EVENT_CODES and not assistant:
            raise LedgerEventInvalid("unknown_event_code")
        if not re.fullmatch(r"evt-[0-9a-f]{32}", self.event_id or ""):
            raise LedgerEventInvalid("invalid_event_id")
        if not isinstance(self.decision_id, str) or not _CODE.match(self.decision_id):
            raise LedgerEventInvalid("missing_decision_id")
        if self.event_code not in OPERATION_OPTIONAL and not assistant and not (isinstance(self.operation_id, str) and _CODE.match(self.operation_id)):
            raise LedgerEventInvalid("missing_operation_id")
        if self.caused_by is not None and not _CODE.match(str(self.caused_by)):
            raise LedgerEventInvalid("invalid_caused_by")
        if len(self.fields) > MAX_FIELDS:
            raise LedgerEventInvalid("too_many_fields")
        for key, value in self.fields.items():
            if not isinstance(key, str) or not _KEY.match(key) or key in _RESERVED_KEYS:
                raise LedgerEventInvalid("invalid_field_name")
            if value is None or isinstance(value, bool):
                continue
            if isinstance(value, int):
                continue
            if isinstance(value, (list, tuple)) and len(value) <= 25 and all(isinstance(v, str) and _CODE.match(v) for v in value):
                continue
            if not (isinstance(value, str) and _CODE.match(value)):
                raise LedgerEventInvalid("field_value_not_a_code")

    def payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {"event": self.event_code, "event_id": self.event_id, "outcome": self.outcome}
        if self.operation_id is not None:
            body["operation_id"] = self.operation_id
        body.update({k: list(v) if isinstance(v, tuple) else v for k, v in self.fields.items()})
        return body


@dataclass(frozen=True)
class Receipt:
    event_id: str
    entry_id: str
    sequence: int
    entry_hash: str
    backend: str


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    reason: str
    entries: int


HEALTHY, DEGRADED, UNAVAILABLE = "healthy", "degraded", "unavailable"


class LedgerPort(Protocol):
    backend: str

    def commit(self, event: LedgerEvent, *, as_action: str | None = None) -> Receipt: ...

    def read_back(self, receipt: Receipt) -> Mapping[str, Any] | None: ...

    def find_event(self, event_id: str) -> Receipt | None: ...

    def verify(self) -> VerifyResult: ...

    def health(self) -> str: ...

    def entries_for_operation(self, operation_id: str) -> list[dict[str, Any]]: ...


class RecorderLedgerPort:
    """The port over the existing recorder. ``degraded_flag`` (optional) reports the persisted ledger-degraded mode."""

    def __init__(self, recorder: GovernanceRecorder, *, backend: str = "jsonl", degraded_flag: Any = None) -> None:
        self.recorder = recorder
        self.backend = backend
        self._degraded_flag = degraded_flag

    def commit(self, event: LedgerEvent, *, as_action: str | None = None) -> Receipt:
        """Append one event and read it back. ``as_action`` writes it as vsl-core's action record (the effect itself), so
        ``enforcement`` can show the allowing gate decisions came first under the same decision id."""
        event.validate()
        payload = event.payload()
        if as_action:
            payload.pop("action", None)
            entry = self.recorder.action(action_name=as_action, decision_id=event.decision_id, caused_by=event.caused_by,
                                         **{k: v for k, v in payload.items()})
        else:
            entry = self.recorder.monitor(decision_id=event.decision_id, drift=False, caused_by=event.caused_by, **payload)
        stored = self.recorder.get_entry(entry.entry_id)
        if stored is None or (stored.payload or {}).get("event_id") != event.event_id:
            raise GovernanceLedgerError("ledger read-back did not return the committed event")
        return Receipt(event.event_id, stored.entry_id, int(stored.sequence), str(stored.entry_hash), self.backend)

    def read_back(self, receipt: Receipt) -> Mapping[str, Any] | None:
        entry = self.recorder.get_entry(receipt.entry_id)
        if entry is None or (entry.payload or {}).get("event_id") != receipt.event_id:
            return None
        return _as_dict(entry)

    def find_event(self, event_id: str) -> Receipt | None:
        for entry in self.recorder._entries():  # noqa: SLF001 - same package; one read of the chain
            if (entry.payload or {}).get("event_id") == event_id:
                return Receipt(event_id, entry.entry_id, int(entry.sequence), str(entry.entry_hash), self.backend)
        return None

    def verify(self) -> VerifyResult:
        try:
            self.recorder.verify_or_raise()
            count = len(self.recorder._entries())  # noqa: SLF001
        except AutomationDeniedException:
            raise
        except GovernanceLedgerError as exc:
            return VerifyResult(False, _reason(exc), 0)
        return VerifyResult(True, "ok", count)

    def health(self) -> str:
        if not self.verify().ok:
            return UNAVAILABLE
        if self._degraded_flag is not None and self._degraded_flag():
            return DEGRADED
        return HEALTHY

    def entries_for_operation(self, operation_id: str) -> list[dict[str, Any]]:
        return [_as_dict(e) for e in self.recorder._entries()  # noqa: SLF001
                if (e.payload or {}).get("operation_id") == operation_id]

    def entries_for_decision(self, decision_id: str) -> list[dict[str, Any]]:
        return [_as_dict(e) for e in self.recorder._entries() if e.decision_id == decision_id]  # noqa: SLF001


def _as_dict(entry: Any) -> dict[str, Any]:
    kind = getattr(entry.entry_type, "value", str(entry.entry_type))
    return {"entry_id": entry.entry_id, "sequence": int(entry.sequence), "entry_type": kind,
            "decision_id": entry.decision_id, "caused_by": entry.caused_by, "timestamp": str(entry.timestamp),
            "entry_hash": str(entry.entry_hash), "payload": dict(entry.payload or {})}


def _reason(exc: Exception) -> str:
    text = str(exc)
    if "integrity" in text:
        return "hash_chain_broken"
    return "ledger_unreadable"
