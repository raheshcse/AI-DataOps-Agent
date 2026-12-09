"""VerbaLedger service for the protected path (Phase 7 milestone 7.7; Phase 6 document 7 §4 to §7).

* ``commit``: a verified ledger write (via the port). If it fails, the service enters ledger-degraded mode and re-raises;
  the caller fails closed (CP-1 to CP-3: nothing happens; CP-4: the operation becomes UNCERTAIN).
* The transactional outbox: post-effect events are written to ``ledger_outbox`` in the same SQLite transaction as the
  operation change they describe, then ``drain`` publishes them oldest first. A delivery whose event id is already in the
  ledger (an earlier attempt committed, but marking it delivered failed) is marked delivered without a second write, so
  duplicate delivery cannot create a second record. Delivery stops at the first failure to keep the order.
* Ledger-degraded mode is persisted. While degraded, no new authorisation and no new execution claim is possible. Only a
  person with the governance permission can end it, and only when the ledger verifies and the outbox is empty (EV-33).
  No timer ends it.
* ``evidence_for`` correlates everything recorded about one operation and reports an honest audit status: ``complete``
  only when every event is in a ledger that verifies and nothing is pending. Pending or unverifiable evidence is never
  reported as complete.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from vsl_core.exceptions import AutomationDeniedException

from app.governance.ledger import GovernanceLedgerError
from app.governance.ledger_port import LedgerEvent, LedgerPort, Receipt, new_event_id
from app.persistence.database import StoreError
from app.persistence.governance_store import LedgerModeStore, OutboxEvent, OutboxStore
from app.recovery.approval_integrity import has_reserved_prefix
from app.recovery.auth import PERM_RE_ENABLE, is_permitted

LEDGER_DECISION = "ledger-mode"


class LedgerUnavailable(Exception):
    """A required ledger commit failed. The service is now in ledger-degraded mode. ``code`` is safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RecoveryRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DrainReport:
    delivered: int
    already_present: int
    failed: int
    remaining: int
    stopped_reason: str | None = None


def outbox_event(event: LedgerEvent, *, as_action: str | None = None) -> OutboxEvent:
    """The outbox form of a ledger event (same event id, so delivery is idempotent). ``as_action`` marks an event that is
    delivered as vsl-core's action record (the effect itself, EV-17)."""
    event.validate()
    payload = {k: (list(v) if isinstance(v, tuple) else v) for k, v in event.fields.items()}
    if as_action:
        payload["as_action"] = as_action
    return OutboxEvent(event_id=event.event_id, decision_id=event.decision_id, event_code=event.event_code,
                       outcome=event.outcome, payload=payload, operation_id=event.operation_id, caused_by=event.caused_by)


class LedgerService:
    def __init__(self, port: LedgerPort, outbox: OutboxStore, mode: LedgerModeStore, *, authenticator: Any = None) -> None:
        self.port, self.outbox, self.mode, self.auth = port, outbox, mode, authenticator

    # ------------------------------------------------------------------------------------------ health
    def degraded(self) -> bool:
        return self.mode.is_degraded()

    def healthy(self) -> bool:
        """New authorisations and claims need this: not degraded AND the chain verifies now."""
        if self.mode.is_degraded():
            return False
        return self.port.verify().ok

    # ------------------------------------------------------------------------------------------ commits
    def commit(self, event: LedgerEvent, *, as_action: str | None = None) -> Receipt:
        try:
            return self.port.commit(event, as_action=as_action)
        except AutomationDeniedException:
            raise
        except GovernanceLedgerError as exc:
            self.enter_degraded("ledger_commit_failed")
            raise LedgerUnavailable("ledger_commit_failed") from exc

    def enter_degraded(self, reason: str) -> None:
        """Persist the degraded flag first (so it holds even if the next write fails), then queue EV-32 in the outbox."""
        try:
            if not self.mode.is_degraded():
                self.mode.set("degraded", reason=reason, changed_by="gateway")
        except StoreError:
            pass  # the store's own read failure is already treated as degraded by is_degraded()
        try:
            self.outbox.add([outbox_event(LedgerEvent("EV-32", LEDGER_DECISION, None, {"reason": reason}))])
        except StoreError:
            pass  # the degraded flag is what matters; EV-32 is best effort while the ledger is down

    # ------------------------------------------------------------------------------------------ outbox
    def drain(self, limit: int = 500) -> DrainReport:
        """Publish pending outbox events oldest first. Requires the ledger to verify. Stops at the first failure."""
        if not self.port.verify().ok:
            return DrainReport(0, 0, 0, self.outbox.counts()["pending"], "ledger_not_verifiable")
        delivered = present = 0
        for row in self.outbox.pending(limit):
            existing = self.port.find_event(row["event_id"])
            if existing is not None:  # an earlier attempt reached the ledger: never write it twice
                self.outbox.mark_delivered(row["event_id"], existing.entry_id)
                present += 1
                continue
            payload = dict(row.get("payload") or {})
            as_action = payload.pop("as_action", None)
            event = LedgerEvent(row["event_code"], row["decision_id"], row.get("operation_id"), payload,
                                row.get("caused_by"), row["event_id"])
            try:
                receipt = self.port.commit(event, as_action=as_action)
            except AutomationDeniedException:
                raise
            except GovernanceLedgerError:
                self.outbox.note_failure(row["event_id"], "ledger_commit_failed")
                if not self.mode.is_degraded():
                    self.mode.set("degraded", reason="outbox_delivery_failed", changed_by="gateway")
                return DrainReport(delivered, present, 1, self.outbox.counts()["pending"], "delivery_failed")
            self.outbox.mark_delivered(row["event_id"], receipt.entry_id)
            delivered += 1
        return DrainReport(delivered, present, 0, self.outbox.counts()["pending"])

    def pending_for(self, operation_id: str) -> int:
        return sum(1 for r in self.outbox.for_operation(operation_id) if r["state"] == "pending")

    # ------------------------------------------------------------------------------------------ recovery (EV-33)
    def recover(self, credential: object, reason: str = "ledger_recovered") -> dict[str, Any]:
        """End ledger-degraded mode. A person with the governance permission only; the ledger must verify and the
        outbox must be empty after a final drain. Never automatic."""
        identity = self.auth.authenticate(credential) if self.auth is not None else None
        if identity is None:
            raise RecoveryRefused("unauthenticated")
        if has_reserved_prefix(identity.subject) or not is_permitted(identity.roles, PERM_RE_ENABLE):
            raise RecoveryRefused("not_permitted")
        if not self.mode.is_degraded():
            raise RecoveryRefused("not_degraded")
        verified = self.port.verify()
        if not verified.ok:
            raise RecoveryRefused(verified.reason)
        report = self.drain()
        if report.remaining:
            raise RecoveryRefused("outbox_not_drained")
        try:
            receipt = self.port.commit(LedgerEvent("EV-33", LEDGER_DECISION, None,
                                                   {"recovered_by": _code(identity.subject), "reason": _code(reason)}))
        except AutomationDeniedException:
            raise
        except GovernanceLedgerError as exc:
            raise RecoveryRefused("ledger_commit_failed") from exc
        self.mode.set("normal", reason="ledger_recovered", changed_by=_code(identity.subject))
        return {"mode": "normal", "entry_id": receipt.entry_id, "delivered": report.delivered + report.already_present}

    # ------------------------------------------------------------------------------------------ reads
    def status(self) -> dict[str, Any]:
        verified = self.port.verify()
        try:
            mode = self.mode.get()
        except StoreError:
            mode = {"mode": "degraded", "reason": "ledger_mode_unreadable", "since": None, "changed_by": None}
        return {"mode": mode["mode"], "reason": mode["reason"], "since": mode["since"], "backend": self.port.backend,
                "chain_verified": verified.ok, "verify_reason": verified.reason, "entries": verified.entries,
                "outbox": self.outbox.counts()}

    def evidence_for(self, operation_id: str) -> dict[str, Any]:
        verified = self.port.verify()
        entries = self.port.entries_for_operation(operation_id) if verified.ok else []
        outbox_rows = self.outbox.for_operation(operation_id)
        pending = [r for r in outbox_rows if r["state"] == "pending"]
        decisions = sorted({e["decision_id"] for e in entries if e.get("decision_id")})
        if not verified.ok:
            status = "unverifiable"
        elif pending:
            status = "incomplete_pending_outbox"
        elif not entries:
            status = "no_evidence"
        else:
            status = "complete"
        return {"operation_id": operation_id, "audit_status": status, "chain_verified": verified.ok,
                "verify_reason": verified.reason, "decision_ids": decisions,
                "ledger_entries": [{"entry_id": e["entry_id"], "sequence": e["sequence"], "entry_type": e["entry_type"],
                                    "decision_id": e["decision_id"], "caused_by": e["caused_by"],
                                    "event": e["payload"].get("event"), "outcome": e["payload"].get("outcome"),
                                    "timestamp": e["timestamp"]} for e in entries],
                "outbox": [{"event_id": r["event_id"], "event_code": r["event_code"], "state": r["state"],
                            "attempts": r["attempts"], "last_error": r.get("last_error")} for r in outbox_rows]}


def _code(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.:@-]", "_", str(value))[:64]
    return cleaned or "unknown"


__all__ = ["DrainReport", "LedgerService", "LedgerUnavailable", "RecoveryRefused", "new_event_id", "outbox_event"]
