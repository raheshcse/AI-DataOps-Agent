"""Operation record store (Phase 6 document 4): one row per protected operation in the OperationsStore database.

Operational state, NOT the authoritative governance ledger (D24). Approvals and execution claims stay in the separate
approval store (decision OD6-01: keep separate); this record only references them by id.

Three independent layers keep the state valid (Phase 6 document 4 §7): this module checks the transition table before
writing; every write is conditional on the expected state and version; and migration 2's triggers refuse any other change
made by any other writer. Every transition appends an ``operation_events`` row in the same transaction.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

from app.operations.model import InvalidOperation, NewOperation, is_operation_id, new_operation_id
from app.operations.states import OPEN_STATES, PROPOSED, STATES, TERMINAL_STATES, InvalidTransition, transition_allowed
from app.persistence.database import OperationsDatabase, StoreError
from app.persistence.governance_store import OutboxEvent, insert_outbox_rows

log = logging.getLogger(__name__)

_JSON_COLUMNS = ("evidence_refs_json", "target_json", "scope_json", "parameters_json", "before_image_json",
                 "invariant_result_json", "executor_result_json", "ledger_entry_ids_json", "ledger_receipts_json")
# Columns a transition may also set, with their closed value sets (anything else is refused). Identity, binding and
# evidence columns are never changed by a transition.
_TRANSITION_DETAILS: dict[str, frozenset[str] | None] = {
    "uncertain_kind": frozenset({"interrupted", "unrecorded_success", "unrecorded_failure", "verification_unavailable",
                                 "verification_mismatch"}),
    "execution_status": frozenset({"not_run", "granted", "started", "committed", "rolled_back", "unknown"}),
    "verification_status": frozenset({"not_run", "passed", "failed", "inconclusive", "unavailable"}),
    "failure_code": None,  # a reason code, checked with _CODE
    # Milestones 7.4 to 7.7: what the Gateway and the governed executor record on the operation. Codes, ids, digests and
    # timestamps only (checked with _CODE), two bounded JSON documents (checked as JSON), and closed value sets.
    "authorisation_decision_id": None, "claim_id": None, "grant_id": None, "approved_by": None, "decided_at": None,
    "execution_started_at": None, "execution_finished_at": None, "verification_digest": None, "after_image_digest": None,
    "authorisation_outcome": frozenset({"ALLOW_AUTONOMOUS", "REQUIRE_APPROVAL", "BLOCK"}),
    "ledger_commit_state": frozenset({"not_recorded", "committed", "pending_outbox", "degraded"}),
    "executor_result_json": "json", "invariant_result_json": "json",
}
_MAX_JSON = 2000
_CODE = re.compile(r"^[A-Za-z0-9_.:@-]{1,64}$")  # reason codes and actor subjects: no free text


class OperationNotFound(Exception):
    pass


class StaleOperation(Exception):
    """The record is no longer in the state or version the caller read. Nothing was changed."""


class TargetBusy(Exception):
    """Another operation is already executing, verifying or uncertain on the same target (EXEC-010, FAIL-006)."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


class OperationRecordStore:
    def __init__(self, database: OperationsDatabase, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self.database = database
        self.clock = clock

    # ------------------------------------------------------------------------------------------ plumbing
    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self.database.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def _now(self) -> str:
        return _ts(self.clock())

    # ------------------------------------------------------------------------------------------ create
    def create(self, new: NewOperation, *, actor: str) -> tuple[dict[str, Any], bool]:
        """Create an operation in PROPOSED. Idempotent: while an operation with the same derived ``idempotency_key`` is
        still open (UNCERTAIN included), the existing record is returned with ``created`` False and nothing is written."""
        new.validate()
        _check_reason(actor, "actor")
        now, operation_id = self._now(), new_operation_id()
        row = {
            "operation_id": operation_id, "kind": new.kind, "action_type": new.action_type, "state": PROPOSED,
            "state_reason": "proposal_accepted", "version": 1, "proposal_digest": new.proposal_digest,
            "reason_text": new.reason_text, "evidence_refs_json": _dumps(sorted(new.evidence_refs)),
            "evidence_set_digest": new.evidence_set_digest, "report_status": new.report_status,
            "requested_by": new.requested_by, "requester_kind": new.requester_kind, "on_behalf_of": new.on_behalf_of,
            "incident_id": new.incident_id, "investigation_id": new.investigation_id, "recovery_id": new.recovery_id,
            "conversation_id": new.conversation_id, "turn_id": new.turn_id, "agent_id": new.agent_id,
            "environment_id": new.environment_id, "environment_class": new.environment_class,
            "target_json": _dumps(dict(new.target)), "scope_json": _dumps(dict(new.scope)),
            "parameters_json": _dumps(dict(new.parameters)), "expected_before_digest": new.expected_before_digest,
            "before_image_json": None if new.before_image is None else _dumps(dict(new.before_image)),
            "risk_class": new.risk_class, "risk_rule": new.risk_rule, "risk_policy_version": new.risk_policy_version,
            "policy_set_version": new.policy_set_version, "policy_set_digest": new.policy_set_digest,
            "idempotency_key": new.idempotency_key, "created_at": now, "updated_at": now, "expires_at": new.expires_at,
        }
        cols = ",".join(row)
        try:
            with self._tx() as conn:
                conn.execute(f"INSERT INTO operations ({cols}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
                conn.execute("INSERT INTO operation_events (operation_id, from_state, to_state, reason_code, actor, occurred_at) "
                             "VALUES (?, NULL, ?, 'proposal_accepted', ?, ?)", (operation_id, PROPOSED, actor, now))
        except sqlite3.IntegrityError as exc:
            existing = self._open_by_key(new.idempotency_key)
            if existing is not None:
                return existing, False
            raise StoreError("operation_rejected_by_database") from exc
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc
        log.info("operation created", extra={"operation_id": operation_id, "kind": new.kind, "risk_class": new.risk_class})
        record = self.get(operation_id)
        assert record is not None
        return record, True

    # ------------------------------------------------------------------------------------------ reads
    def get(self, operation_id: str) -> dict[str, Any] | None:
        if not is_operation_id(operation_id):
            return None
        with self._read() as conn:
            row = conn.execute("SELECT * FROM operations WHERE operation_id = ?", (operation_id,)).fetchone()
        return _decode(row)

    def list(self, *, state: str | None = None, incident_id: str | None = None, limit: int = 25, offset: int = 0) -> list[dict[str, Any]]:
        if state is not None and state not in STATES:
            raise InvalidOperation("state")
        if not (1 <= limit <= 100 and 0 <= offset <= 10000):
            raise InvalidOperation("paging")
        where, args = [], []
        if state is not None:
            where.append("state = ?"); args.append(state)
        if incident_id is not None:
            where.append("incident_id = ?"); args.append(incident_id)
        sql = "SELECT * FROM operations" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY created_at, operation_id LIMIT ? OFFSET ?"
        with self._read() as conn:
            rows = conn.execute(sql, (*args, limit, offset)).fetchall()
        return [_decode(r) for r in rows]  # type: ignore[misc]

    def open_operations(self, limit: int = 500) -> list[dict[str, Any]]:
        """Non-terminal operations, oldest change first (UNCERTAIN included: it is open but only a person may close it)."""
        states = sorted(OPEN_STATES)
        with self._read() as conn:
            rows = conn.execute(f"SELECT * FROM operations WHERE state IN ({','.join('?' * len(states))}) "
                                "ORDER BY updated_at, operation_id LIMIT ?", (*states, limit)).fetchall()
        return [_decode(r) for r in rows]  # type: ignore[misc]

    def get_by_approval(self, approval_request_id: str) -> dict[str, Any] | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM operations WHERE approval_request_id = ?", (approval_request_id,)).fetchone()
        return _decode(row)

    def count(self, *, state: str | None = None, incident_id: str | None = None) -> int:
        if state is not None and state not in STATES:
            raise InvalidOperation("state")
        where, args = [], []
        if state is not None:
            where.append("state = ?"); args.append(state)
        if incident_id is not None:
            where.append("incident_id = ?"); args.append(incident_id)
        with self._read() as conn:
            return int(conn.execute("SELECT count(*) FROM operations" + (" WHERE " + " AND ".join(where) if where else ""),
                                    args).fetchone()[0])

    def events(self, operation_id: str) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute("SELECT * FROM operation_events WHERE operation_id = ? ORDER BY event_id", (operation_id,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------------------------------ changes
    def transition(self, operation_id: str, *, to_state: str, reason: str, actor: str, expected_state: str,
                   expected_version: int, details: dict[str, str] | None = None,
                   outbox: "list[OutboxEvent] | tuple[OutboxEvent, ...]" = ()) -> dict[str, Any]:
        """Move one operation to ``to_state``. Refuses any pair outside the permitted table (InvalidTransition), a record
        that changed since it was read (StaleOperation), and a second in-flight operation on one target (TargetBusy)."""
        _check_reason(reason, "reason")
        _check_reason(actor, "actor")
        extra = dict(details or {})
        _check_details(extra)
        if to_state not in STATES or not transition_allowed(expected_state, to_state):
            raise InvalidTransition(expected_state, to_state)
        now = self._now()
        completed = now if to_state in TERMINAL_STATES else None
        try:
            with self._tx() as conn:
                row = conn.execute("SELECT state, version FROM operations WHERE operation_id = ?", (operation_id,)).fetchone()
                if row is None:
                    raise OperationNotFound(operation_id)
                if row["state"] != expected_state or row["version"] != expected_version:
                    raise StaleOperation(operation_id)
                sets = "".join(f", {col} = ?" for col in extra)  # column names come from the closed table above
                cur = conn.execute(
                    "UPDATE operations SET state = ?, state_reason = ?, version = version + 1, updated_at = ?, "
                    f"completed_at = COALESCE(?, completed_at){sets} WHERE operation_id = ? AND state = ? AND version = ?",
                    (to_state, reason, now, completed, *extra.values(), operation_id, expected_state, expected_version))
                if cur.rowcount != 1:
                    raise StaleOperation(operation_id)
                conn.execute("INSERT INTO operation_events (operation_id, from_state, to_state, reason_code, actor, occurred_at) "
                             "VALUES (?, ?, ?, ?, ?, ?)", (operation_id, expected_state, to_state, reason, actor, now))
                if outbox:  # transactional outbox: the evidence of this change is written with it, or not at all
                    insert_outbox_rows(conn, list(outbox), now)
        except sqlite3.IntegrityError as exc:
            if "ux_operations_inflight_target" in str(exc) or "operations.environment_id, operations.target_json" in str(exc):
                raise TargetBusy(operation_id) from exc
            if "invalid_operation_transition" in str(exc):
                raise InvalidTransition(expected_state, to_state) from exc
            raise StoreError("operation_rejected_by_database") from exc
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc
        log.info("operation transition", extra={"operation_id": operation_id, "from_state": expected_state,
                                                "to_state": to_state, "reason_code": reason})
        record = self.get(operation_id)
        assert record is not None
        return record

    def annotate(self, operation_id: str, *, expected_version: int, details: dict[str, str]) -> dict[str, Any]:
        """Record governance facts on an operation WITHOUT a state change (closed columns only, same checks as
        ``transition``). Used for the ledger commit state and the authorisation facts of a proposal."""
        extra = dict(details)
        if not extra:
            raise InvalidOperation("details")
        _check_details(extra)
        sets = ", ".join(f"{col} = ?" for col in extra)  # column names come from the closed table
        try:
            with self._tx() as conn:
                cur = conn.execute(f"UPDATE operations SET {sets}, version = version + 1, updated_at = ? "
                                   "WHERE operation_id = ? AND version = ?",
                                   (*extra.values(), self._now(), operation_id, expected_version))
                if cur.rowcount != 1:
                    raise StaleOperation(operation_id)
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc
        record = self.get(operation_id)
        assert record is not None
        return record

    def attach_approval(self, operation_id: str, *, approval_request_id: str, digest_version: int, expected_version: int) -> dict[str, Any]:
        """Associate the approval request created for this operation. Once only; the approval store stays authoritative."""
        if digest_version not in (1, 2) or not isinstance(approval_request_id, str) or not approval_request_id.startswith("apr-"):
            raise InvalidOperation("approval_request_id")
        try:
            with self._tx() as conn:
                cur = conn.execute(
                    "UPDATE operations SET approval_request_id = ?, approval_digest_version = ?, version = version + 1, updated_at = ? "
                    "WHERE operation_id = ? AND version = ? AND approval_request_id IS NULL",
                    (approval_request_id, digest_version, self._now(), operation_id, expected_version))
                if cur.rowcount != 1:
                    raise StaleOperation(operation_id)
        except sqlite3.IntegrityError as exc:
            raise StoreError("approval_already_linked") from exc
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc
        record = self.get(operation_id)
        assert record is not None
        return record

    # ------------------------------------------------------------------------------------------ helpers
    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        conn = self.database.connect()
        try:
            yield conn
        except sqlite3.Error as exc:
            raise StoreError("storage_error") from exc
        finally:
            conn.close()

    def _open_by_key(self, key: str) -> dict[str, Any] | None:
        open_states = sorted(OPEN_STATES)
        with self._read() as conn:
            row = conn.execute(f"SELECT * FROM operations WHERE idempotency_key = ? AND state IN ({','.join('?' * len(open_states))})",
                               (key, *open_states)).fetchone()
        return _decode(row)


def _check_details(extra: dict[str, Any]) -> None:
    for col, value in extra.items():
        if col not in _TRANSITION_DETAILS:
            raise InvalidOperation(col)
        allowed = _TRANSITION_DETAILS[col]
        if allowed == "json":
            if not isinstance(value, str) or len(value) > _MAX_JSON:
                raise InvalidOperation(col)
            try:
                json.loads(value)
            except ValueError:
                raise InvalidOperation(col) from None
        elif allowed is None:
            if not _CODE.match(str(value)):
                raise InvalidOperation(col)
        elif value not in allowed:
            raise InvalidOperation(col)


def _check_reason(value: object, name: str) -> None:
    if not isinstance(value, str) or not _CODE.match(value):
        raise InvalidOperation(name)


def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for col in _JSON_COLUMNS:
        raw = out.pop(col)
        out[col[: -len("_json")]] = json.loads(raw) if raw else None
    return out
