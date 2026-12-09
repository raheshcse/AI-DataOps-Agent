"""Approval requests: lifecycle, exact-action binding, sealing, durable storage and atomic consumption.

Lifecycle (``status``)::

    pending --approve--> approved --consume--> consumed
       |  \\--reject--> rejected          (approved/pending also -> expired when past expires_at)
       \\--cancel--> cancelled

* **Binding.** ``binding_digest`` = SHA-256 of the canonical JSON (sorted keys, no spaces, ASCII) of
  ``{v, incident_id, action_type, parameters, target, evidence_refs(sorted), report_status}``. It is recomputed from the
  stored fields whenever an approval is approved, checked or consumed, so editing any of them is detected.
* **Authenticity.** A digest alone proves nothing, so an approval also carries ``seal`` = HMAC-SHA256 under a
  server-held key over ``{request_id, binding_digest, approver, decided_at, expires_at, decision}``. Without
  the key (or with a forged row) the seal fails and the approval is unusable. Missing/short key = no approvals.
* **Atomicity.** Consumption is one conditional ``UPDATE ... WHERE status='approved' AND expires_at>now AND
  ledger_decision_entry IS NOT NULL``; exactly one concurrent caller can see ``rowcount == 1``.
* **Durability.** SQLite file (standard library). State survives a restart. This is a local single-host
  store, not a distributed one.
* **Ledger.** Every transition is written to the governance ledger with ``caused_by`` links; an approval whose
  decision could not be recorded is unusable (``ledger_decision_entry`` stays NULL).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from app.governance.ledger import GovernanceLedgerError, GovernanceRecorder
from app.governance.policy import EvidenceMeta
from app.operations.catalogue import DATABASE_UPDATE_ACTIONS, KIND as DATABASE_UPDATE_KIND, validate_database_update
from app.recovery.actions import ACTIONS, ActionRejected, ValidatedAction, validate_action
from app.recovery.approval_integrity import (
    BindingError,
    binding_digest_v2,
    canonical_binding,
    has_reserved_prefix,
    key_id,
    normalise_subject,
    parse_binding_time,
    seal_body_v2,
    separation_violation,
    verify_binding_v2,
)
from app.recovery.auth import ApprovalConfigError, Authenticator, Identity, is_permitted
from app.recovery.risk_policy import POLICY_PRINCIPAL, POLICY_PRINCIPAL_PREFIX, PolicyDecision

PENDING, APPROVED, REJECTED, EXPIRED, CANCELLED, CONSUMED = (
    "pending", "approved", "rejected", "expired", "cancelled", "consumed")
STATUSES = (PENDING, APPROVED, REJECTED, EXPIRED, CANCELLED, CONSUMED)

DEFAULT_APPROVAL_DB = Path(__file__).resolve().parents[2] / "data" / "approvals.sqlite3"
DEFAULT_TTL = timedelta(minutes=30)
MAX_TTL = timedelta(hours=24)
MIN_KEY_BYTES = 32

_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_REF_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,40}$")
_REQ_RE = re.compile(r"^apr-[0-9a-f]{32}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


class ApprovalDenied(Exception):
    """An approval operation was refused. ``code`` is a stable machine-readable reason; no secrets inside."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def binding_digest(incident_id: str, action_type: str, parameters: Mapping[str, Any], target: str,
                   evidence_refs: tuple[str, ...] | list[str], report_status: str) -> str:
    payload = {"v": 1, "incident_id": incident_id, "action_type": action_type, "parameters": dict(parameters),
               "target": target, "evidence_refs": sorted(evidence_refs), "report_status": report_status}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _ts(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("naive datetime")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clean(text: object, limit: int) -> str:
    return _CTRL_RE.sub(" ", str(text))[:limit].strip()


# ------------------------------------------------------------------------------------------------- sealing
class ApprovalSigner:
    def __init__(self, key: str | bytes) -> None:
        raw = key.encode("utf-8") if isinstance(key, str) else key
        if len(raw) < MIN_KEY_BYTES:
            raise ApprovalConfigError(f"the approval signing key must be at least {MIN_KEY_BYTES} bytes")
        self._key = raw

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> "ApprovalSigner":
        key = environ.get("APPROVAL_SIGNING_KEY", "")
        if not key:
            raise ApprovalConfigError("APPROVAL_SIGNING_KEY is not set")
        return cls(key)

    def seal(self, *, request_id: str, digest: str, approver: str, decided_at: str, expires_at: str,
             decision: str) -> str:
        body = canonical_json({"request_id": request_id, "binding_digest": digest, "approver": approver,
                               "decided_at": decided_at, "expires_at": expires_at, "decision": decision})
        return hmac.new(self._key, body.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify(self, seal: str | None, **fields: str) -> bool:
        if not isinstance(seal, str):
            return False
        return hmac.compare_digest(seal, self.seal(**fields))

    # -- digest v2 (Phase 6 DG-06): the body carries a key id so a later key rotation can tell seals apart
    @property
    def key_id(self) -> str:
        return key_id(self._key)

    def seal_v2(self, **fields: str) -> str:
        return hmac.new(self._key, seal_body_v2(kid=self.key_id, **fields), hashlib.sha256).hexdigest()

    def verify_v2(self, seal: str | None, kid: str | None, **fields: str) -> bool:
        if not isinstance(seal, str) or kid != self.key_id:  # unknown key: fail closed
            return False
        return hmac.compare_digest(seal, self.seal_v2(**fields))


# --------------------------------------------------------------------------------------------------- record
@dataclass(frozen=True)
class ApprovalRecord:
    request_id: str
    incident_id: str
    action_type: str
    parameters: dict[str, Any]
    target: str
    evidence_refs: tuple[str, ...]
    reason: str
    expected_effect: str
    risk: str
    governance_state: str
    report_status: str
    binding_digest: str
    requested_by: str
    created_at: str
    expires_at: str
    status: str
    decided_by: str | None = None
    decided_at: str | None = None
    decision_reason: str | None = None
    seal: str | None = None
    consumed_at: str | None = None
    consumed_by_decision: str | None = None
    ledger_request_entry: str | None = None
    ledger_decision_entry: str | None = None

    def recomputed_digest(self) -> str:
        return binding_digest(self.incident_id, self.action_type, self.parameters, self.target, self.evidence_refs,
                              self.report_status)

    def summary(self) -> dict[str, Any]:
        """Safe to show/log: no seal, no credentials."""
        return {"request_id": self.request_id, "incident_id": self.incident_id, "action_type": self.action_type,
                "parameters": self.parameters, "target": self.target, "evidence_refs": list(self.evidence_refs),
                "reason": self.reason, "expected_effect": self.expected_effect, "risk": self.risk,
                "governance_state": self.governance_state, "report_status": self.report_status,
                "binding_digest": self.binding_digest,
                "created_at": self.created_at, "expires_at": self.expires_at, "status": self.status,
                "decided_by": self.decided_by, "decision_reason": self.decision_reason}


_COLUMNS = ("request_id", "incident_id", "action_type", "parameters_json", "target", "evidence_json", "reason",
            "expected_effect", "risk", "governance_state", "report_status", "binding_digest", "requested_by", "created_at",
            "expires_at", "status", "decided_by", "decided_at", "decision_reason", "seal", "consumed_at",
            "consumed_by_decision", "ledger_request_entry", "ledger_decision_entry")
_SCHEMA = f"""CREATE TABLE IF NOT EXISTS approval_requests (
    request_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, action_type TEXT NOT NULL, parameters_json TEXT NOT NULL,
    target TEXT NOT NULL, evidence_json TEXT NOT NULL, reason TEXT NOT NULL, expected_effect TEXT NOT NULL,
    risk TEXT NOT NULL, governance_state TEXT NOT NULL, report_status TEXT NOT NULL, binding_digest TEXT NOT NULL, requested_by TEXT NOT NULL,
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL, status TEXT NOT NULL, decided_by TEXT, decided_at TEXT,
    decision_reason TEXT, seal TEXT, consumed_at TEXT, consumed_by_decision TEXT, ledger_request_entry TEXT,
    ledger_decision_entry TEXT)"""


def _from_row(row: sqlite3.Row) -> ApprovalRecord:
    values = dict(row)
    return ApprovalRecord(
        request_id=values["request_id"], incident_id=values["incident_id"], action_type=values["action_type"],
        parameters=json.loads(values["parameters_json"]), target=values["target"],
        evidence_refs=tuple(json.loads(values["evidence_json"])), reason=values["reason"],
        expected_effect=values["expected_effect"], risk=values["risk"], governance_state=values["governance_state"],
        report_status=values["report_status"], binding_digest=values["binding_digest"], requested_by=values["requested_by"],
        created_at=values["created_at"], expires_at=values["expires_at"], status=values["status"],
        decided_by=values["decided_by"], decided_at=values["decided_at"], decision_reason=values["decision_reason"],
        seal=values["seal"], consumed_at=values["consumed_at"], consumed_by_decision=values["consumed_by_decision"],
        ledger_request_entry=values["ledger_request_entry"], ledger_decision_entry=values["ledger_decision_entry"])


# Additive tables (CREATE IF NOT EXISTS: no ALTER, existing files keep working).
_EVIDENCE_SCHEMA = """CREATE TABLE IF NOT EXISTS approval_evidence (
    request_id TEXT PRIMARY KEY, investigation_id TEXT NOT NULL, evidence_json TEXT NOT NULL, recorded_at TEXT NOT NULL)"""
# One row per attempt to run an operation. A partial unique index lets at most one 'claimed' or 'uncertain' row exist per key.
# Digest v2 (Phase 6 document 3). One row per v2 approval, keyed by the request it binds. The approval's status lifecycle stays
# in approval_requests (one source of truth); this row holds only what v2 binds and its seal. Rows without one are v1.
_BINDING_V2_SCHEMA = """CREATE TABLE IF NOT EXISTS approval_bindings_v2 (
    request_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL UNIQUE, digest_version INTEGER NOT NULL CHECK (digest_version = 2),
    binding_json TEXT NOT NULL, binding_digest_v2 TEXT NOT NULL, on_behalf_of TEXT, risk_class TEXT NOT NULL,
    policy_set_version TEXT NOT NULL, policy_set_digest TEXT NOT NULL, seal_kid TEXT, seal_v2 TEXT, created_at TEXT NOT NULL)"""


@dataclass(frozen=True)
class BindingV2:
    """The stored v2 binding of one approval request."""
    request_id: str
    operation_id: str
    binding: dict[str, Any]
    binding_digest_v2: str
    on_behalf_of: str | None
    risk_class: str
    policy_set_version: str
    policy_set_digest: str
    seal_kid: str | None
    seal_v2: str | None

    def digest_matches(self) -> bool:
        try:
            return binding_digest_v2(self.binding) == self.binding_digest_v2
        except BindingError:
            return False

    def consistent_with(self, record: "ApprovalRecord") -> bool:
        """The columns copied out of the binding (and the v1 row fields) still say what the binding says."""
        b = self.binding
        try:
            return (b["operation_id"] == self.operation_id and b["risk_class"] == self.risk_class
                    and b["policy_set_version"] == self.policy_set_version and b["policy_set_digest"] == self.policy_set_digest
                    and b["requester"]["on_behalf_of"] == self.on_behalf_of
                    and normalise_subject(b["requester"]["subject"]) == normalise_subject(record.requested_by)
                    and _ts(parse_binding_time(b["expires_at"])) == record.expires_at
                    and b["action_type"] == record.action_type
                    and canonical_json(b["parameters"]) == canonical_json(record.parameters)
                    and sorted(b["evidence_refs"]) == sorted(record.evidence_refs) and b["report_status"] == record.report_status)
        except (KeyError, TypeError, ValueError):
            return False


_CLAIM_SCHEMA = """CREATE TABLE IF NOT EXISTS execution_claims (
    claim_id INTEGER PRIMARY KEY AUTOINCREMENT, idempotency_key TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE,
    decision_id TEXT NOT NULL, state TEXT NOT NULL, claimed_at TEXT NOT NULL, finished_at TEXT)"""
_CLAIM_INDEX = """CREATE UNIQUE INDEX IF NOT EXISTS one_open_claim_per_key ON execution_claims(idempotency_key)
    WHERE state IN ('claimed', 'uncertain')"""
CLAIM_BLOCKING_STATES = ("claimed", "uncertain")


def evidence_digest(meta: "tuple[EvidenceMeta, ...]") -> str:
    """Tamper-evidence for the stored evidence metadata. The digest is written into the hash-chained ledger when the request is
    made and recomputed from the stored rows before execution, so editing a row afterwards is detected. It proves the rows are
    unchanged since the request was made; it does not prove the original timestamps were truthful or signed."""
    rows = sorted([m.evidence_id, m.tool, m.status, m.collected_at, m.investigation_id] for m in meta)
    return "evd-" + hashlib.sha256(canonical_json(rows).encode("utf-8")).hexdigest()[:40]


def idempotency_key(incident_id: str, action_type: str, parameters: Mapping[str, Any], target: str) -> str:
    """Stable identity of an OPERATION: the same incident, action, parameters and target always give the same key, whatever the
    request id, evidence or time. It is derived (never supplied by a caller) and is recorded in the ledger."""
    return "idem-" + hashlib.sha256(canonical_json([incident_id, action_type, dict(parameters), target]).encode()).hexdigest()[:40]


def _spec(action_type: str) -> Any:
    """The catalogue entry of an approvable action: the existing recovery catalogue (unchanged, D14) or the separate
    database-update catalogue (milestone 7.4). Which paths may use which catalogue is enforced by the callers."""
    return ACTIONS.get(action_type) or DATABASE_UPDATE_ACTIONS.get(action_type)


def _validate(action_type: object, parameters: object) -> ValidatedAction:
    if isinstance(action_type, str) and action_type in DATABASE_UPDATE_ACTIONS:
        return validate_database_update(action_type, parameters)
    return validate_action(action_type, parameters)


class SqliteApprovalStore:
    """One short-lived connection per call; writes use ``BEGIN IMMEDIATE`` so they serialise across processes."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_APPROVAL_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute(_SCHEMA)
            conn.execute(_EVIDENCE_SCHEMA)
            conn.execute(_CLAIM_SCHEMA)
            conn.execute(_CLAIM_INDEX)
            conn.execute(_BINDING_V2_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def insert(self, rec: ApprovalRecord) -> None:
        values = (rec.request_id, rec.incident_id, rec.action_type, canonical_json(rec.parameters), rec.target,
                  canonical_json(list(rec.evidence_refs)), rec.reason, rec.expected_effect, rec.risk,
                  rec.governance_state, rec.report_status, rec.binding_digest, rec.requested_by, rec.created_at, rec.expires_at,
                  rec.status, rec.decided_by, rec.decided_at, rec.decision_reason, rec.seal, rec.consumed_at,
                  rec.consumed_by_decision, rec.ledger_request_entry, rec.ledger_decision_entry)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(f"INSERT INTO approval_requests ({','.join(_COLUMNS)}) VALUES ({','.join('?' * len(_COLUMNS))})", values)
            conn.execute("COMMIT")

    def insert_with_binding_v2(self, rec: ApprovalRecord, bound: BindingV2, created_at: str) -> None:
        """Insert a request and its v2 binding in ONE transaction, so a v2 request can never exist without its binding."""
        values = (rec.request_id, rec.incident_id, rec.action_type, canonical_json(rec.parameters), rec.target,
                  canonical_json(list(rec.evidence_refs)), rec.reason, rec.expected_effect, rec.risk,
                  rec.governance_state, rec.report_status, rec.binding_digest, rec.requested_by, rec.created_at, rec.expires_at,
                  rec.status, rec.decided_by, rec.decided_at, rec.decision_reason, rec.seal, rec.consumed_at,
                  rec.consumed_by_decision, rec.ledger_request_entry, rec.ledger_decision_entry)
        with closing(self._connect()) as conn:  # a failure before COMMIT leaves nothing: closing rolls the transaction back
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(f"INSERT INTO approval_requests ({','.join(_COLUMNS)}) VALUES ({','.join('?' * len(_COLUMNS))})", values)
            conn.execute("INSERT INTO approval_bindings_v2 (request_id, operation_id, digest_version, binding_json, binding_digest_v2, "
                         "on_behalf_of, risk_class, policy_set_version, policy_set_digest, created_at) VALUES (?,?,2,?,?,?,?,?,?,?)",
                         (rec.request_id, bound.operation_id, canonical_json(bound.binding), bound.binding_digest_v2,
                          bound.on_behalf_of, bound.risk_class, bound.policy_set_version, bound.policy_set_digest, created_at))
            conn.execute("COMMIT")

    def get_binding_v2(self, request_id: str) -> BindingV2 | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM approval_bindings_v2 WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        return BindingV2(request_id=row["request_id"], operation_id=row["operation_id"], binding=json.loads(row["binding_json"]),
                         binding_digest_v2=row["binding_digest_v2"], on_behalf_of=row["on_behalf_of"], risk_class=row["risk_class"],
                         policy_set_version=row["policy_set_version"], policy_set_digest=row["policy_set_digest"],
                         seal_kid=row["seal_kid"], seal_v2=row["seal_v2"])

    def decide_v2_atomic(self, request_id: str, fields: dict[str, Any], kid: str, seal: str, decided_at: str) -> bool:
        """Approve a v2 request: the status change and the v2 seal are written in ONE transaction (both tables live in this
        file), so a crash can never leave a seal on an undecided request, nor an approval without its seal. False (and
        nothing written) unless the request was still pending, unexpired and unsealed."""
        assignments = ", ".join(f"{col} = ?" for col in fields)
        with closing(self._connect()) as conn:  # a failure before COMMIT leaves nothing: closing rolls the transaction back
            conn.execute("BEGIN IMMEDIATE")
            decided = conn.execute(f"UPDATE approval_requests SET {assignments} WHERE request_id = ? AND status = ? AND expires_at > ?",
                                   (*fields.values(), request_id, PENDING, decided_at))
            sealed = conn.execute("UPDATE approval_bindings_v2 SET seal_kid = ?, seal_v2 = ? WHERE request_id = ? AND seal_v2 IS NULL",
                                  (kid, seal, request_id)) if decided.rowcount == 1 else None
            if sealed is None or sealed.rowcount != 1:
                conn.execute("ROLLBACK")
                return False
            conn.execute("COMMIT")
            return True

    def revert_v2_decision(self, request_id: str, seal: str) -> bool:
        """Undo our own v2 approval whose ledger record failed: status back to pending and our seal removed, together."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            reverted = conn.execute("UPDATE approval_requests SET status = ?, seal = NULL, decided_by = NULL, decided_at = NULL "
                                    "WHERE request_id = ? AND status = ? AND ledger_decision_entry IS NULL", (PENDING, request_id, APPROVED))
            unsealed = conn.execute("UPDATE approval_bindings_v2 SET seal_kid = NULL, seal_v2 = NULL WHERE request_id = ? AND seal_v2 = ?",
                                    (request_id, seal)) if reverted.rowcount == 1 else None
            if unsealed is None or unsealed.rowcount != 1:
                conn.execute("ROLLBACK")
                return False
            conn.execute("COMMIT")
            return True

    # -- evidence metadata (bound to the request at creation, re-read at execution)
    def put_evidence(self, request_id: str, investigation_id: str, meta: tuple[EvidenceMeta, ...], recorded_at: str) -> None:
        payload = canonical_json([[m.evidence_id, m.tool, m.status, m.collected_at, m.investigation_id] for m in meta])
        with closing(self._connect()) as conn:
            conn.execute("INSERT OR IGNORE INTO approval_evidence (request_id, investigation_id, evidence_json, recorded_at) VALUES (?,?,?,?)",
                         (request_id, investigation_id, payload, recorded_at))

    def get_evidence(self, request_id: str) -> tuple[str, tuple[EvidenceMeta, ...]] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT investigation_id, evidence_json FROM approval_evidence WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        return row["investigation_id"], tuple(EvidenceMeta(*item) for item in json.loads(row["evidence_json"]))

    # -- execution claims (idempotency)
    def claim_execution(self, key: str, request_id: str, decision_id: str, now: str) -> bool:
        """Atomically claim the right to run this operation. False if the same operation is in flight or has an unreconciled
        uncertain outcome. The unique index makes this safe across threads and processes."""
        with closing(self._connect()) as conn:
            try:
                conn.execute("INSERT INTO execution_claims (idempotency_key, request_id, decision_id, state, claimed_at) VALUES (?,?,?, 'claimed', ?)",
                             (key, request_id, decision_id, now))
            except sqlite3.IntegrityError:
                return False
        return True

    def finish_claim(self, request_id: str, state: str, now: str) -> bool:
        """claimed -> succeeded | failed | uncertain, or 'released' (nothing was done). Only an open claim can change."""
        if state not in ("succeeded", "failed", "uncertain", "released"):
            raise ValueError("unknown claim state")
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute("UPDATE execution_claims SET state = ?, finished_at = ? WHERE request_id = ? AND state IN ('claimed')",
                               (state, now, request_id))
            conn.execute("COMMIT")
            return cur.rowcount == 1

    def mark_claim_uncertain(self, request_id: str, now: str) -> bool:
        return self.finish_claim(request_id, "uncertain", now)

    def claim_state(self, request_id: str) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT state FROM execution_claims WHERE request_id = ?", (request_id,)).fetchone()
        return row["state"] if row else None

    def open_claim_for_key(self, key: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT request_id, decision_id, state, claimed_at FROM execution_claims WHERE idempotency_key = ? AND state IN ('claimed','uncertain')", (key,)).fetchone()
        return dict(row) if row else None

    def release_uncertain(self, key: str, now: str) -> bool:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute("UPDATE execution_claims SET state = 'reconciled', finished_at = ? WHERE idempotency_key = ? AND state = 'uncertain'", (now, key))
            conn.execute("COMMIT")
            return cur.rowcount == 1

    def get(self, request_id: str) -> ApprovalRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM approval_requests WHERE request_id = ?", (request_id,)).fetchone()
        return _from_row(row) if row else None

    def list(self, status: str | None = None) -> list[ApprovalRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM approval_requests" + (" WHERE status = ?" if status else "")
                                + " ORDER BY created_at", (status,) if status else ()).fetchall()
        return [_from_row(r) for r in rows]

    def update_where(self, request_id: str, set_values: dict[str, Any], where_sql: str, where_args: tuple[Any, ...]) -> bool:
        """Atomic conditional update. True iff exactly one row matched the condition and was changed."""
        assignments = ", ".join(f"{col} = ?" for col in set_values)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(f"UPDATE approval_requests SET {assignments} WHERE request_id = ? AND {where_sql}",
                               (*set_values.values(), request_id, *where_args))
            conn.execute("COMMIT")
            return cur.rowcount == 1


# ------------------------------------------------------------------------------------------------- service
@dataclass(frozen=True)
class ApprovalCheck:
    """Read-only verdict on a request. ``state`` is 'approved_valid' only when every check passes."""
    state: str   # approved_valid | pending | rejected | expired | cancelled | consumed | invalid | missing
    reason: str
    record: ApprovalRecord | None = None


class ApprovalService:
    def __init__(self, store: SqliteApprovalStore, signer: ApprovalSigner, authenticator: Authenticator,
                 recorder: GovernanceRecorder, *, clock: Callable[[], datetime] = _utcnow,
                 ttl: timedelta = DEFAULT_TTL, policy_checker: Callable[[ApprovalRecord], bool] | None = None) -> None:
        if not timedelta(0) < ttl <= MAX_TTL:
            raise ApprovalConfigError("approval ttl must be positive and at most 24 hours")
        self.store, self.signer, self.auth, self.recorder = store, signer, authenticator, recorder
        self.clock, self.ttl = clock, ttl
        self.policy_checker = policy_checker  # re-validates a policy authorisation each time it is used

    # -- creation ------------------------------------------------------------------------------------
    def create_request(self, *, incident_id: str, action: ValidatedAction, evidence_refs: list[str] | tuple[str, ...],
                       reason: str, governance_state: str, report_status: str, requested_by: str = "agent",
                       caused_by: str | None = None, decision_id: str | None = None, evidence_meta: tuple[EvidenceMeta, ...] = (),
                       investigation_id: str = "") -> ApprovalRecord:
        if action.action_type not in ACTIONS:  # a database update can only be approved through a digest-v2 binding
            raise ApprovalDenied("unknown_action")
        record = self._new_record(incident_id=incident_id, action=action, evidence_refs=evidence_refs, reason=reason,
                                  governance_state=governance_state, report_status=report_status, requested_by=requested_by)
        return self._register(record, caused_by=caused_by, decision_id=decision_id, evidence_meta=evidence_meta,
                              investigation_id=investigation_id)

    def create_request_v2(self, *, binding: Mapping[str, Any], incident_id: str, action: ValidatedAction, reason: str,
                          governance_state: str, caused_by: str | None = None, decision_id: str | None = None,
                          evidence_meta: tuple[EvidenceMeta, ...] = (), investigation_id: str = "") -> ApprovalRecord:
        """Create a request bound by digest v2 (Phase 6 document 3). The binding is built by trusted backend code; it is
        validated against the closed schema and must agree with the validated action and the evidence it cites.

        Only ``recovery_action`` kinds from the existing catalogue can be created here: the database-update action and its
        permission (D17) arrive with the Gateway milestones. Nothing in the existing recovery workflow calls this method,
        so existing recovery approvals stay on v1 (OD6-07)."""
        try:
            canon = canonical_binding(binding)
        except BindingError as exc:
            raise ApprovalDenied("invalid_binding", str(exc)) from exc
        catalogue = DATABASE_UPDATE_ACTIONS if canon["kind"] == DATABASE_UPDATE_KIND else ACTIONS
        if canon["action_type"] not in catalogue:
            raise ApprovalDenied("kind_action_mismatch", canon["kind"])
        if canon["kind"] == DATABASE_UPDATE_KIND and not _database_update_binding_matches(canon, action):
            raise ApprovalDenied("binding_action_mismatch")
        if canon["action_type"] != action.action_type or canonical_json(canon["parameters"]) != canonical_json(dict(action.parameters)):
            raise ApprovalDenied("binding_action_mismatch")
        if canon["evidence_set_digest"] != evidence_digest(tuple(evidence_meta)):
            raise ApprovalDenied("binding_evidence_mismatch")
        expires = parse_binding_time(canon["expires_at"])
        now = self.clock()
        if not now < expires <= now + MAX_TTL:
            raise ApprovalDenied("invalid_expiry")
        record = self._new_record(incident_id=incident_id, action=action, evidence_refs=canon["evidence_refs"], reason=reason,
                                  governance_state=governance_state, report_status=canon["report_status"],
                                  requested_by=canon["requester"]["subject"], expires_at=expires)
        bound = BindingV2(request_id=record.request_id, operation_id=canon["operation_id"], binding=canon,
                          binding_digest_v2=binding_digest_v2(canon), on_behalf_of=canon["requester"]["on_behalf_of"],
                          risk_class=canon["risk_class"], policy_set_version=canon["policy_set_version"],
                          policy_set_digest=canon["policy_set_digest"], seal_kid=None, seal_v2=None)
        if not bound.consistent_with(record):
            raise ApprovalDenied("binding_action_mismatch")
        return self._register(record, caused_by=caused_by, decision_id=decision_id, evidence_meta=evidence_meta,
                              investigation_id=investigation_id, bound=bound)

    def _new_record(self, *, incident_id: str, action: ValidatedAction, evidence_refs: Any, reason: str, governance_state: str,
                    report_status: str, requested_by: str, expires_at: datetime | None = None) -> ApprovalRecord:
        if not isinstance(incident_id, str) or not _ID_RE.match(incident_id):
            raise ApprovalDenied("invalid_incident_id")
        refs = tuple(evidence_refs)
        if len(refs) > 20 or not all(isinstance(r, str) and _REF_RE.match(r) for r in refs):
            raise ApprovalDenied("invalid_evidence_refs")
        spec = _spec(action.action_type)
        if spec is None:
            raise ApprovalDenied("unknown_action")
        again = _validate(action.action_type, action.parameters)  # defence in depth: never trust the caller's object
        if again != action:
            raise ApprovalDenied("action_not_normalised")
        if not isinstance(report_status, str) or not _ID_RE.match(report_status):
            raise ApprovalDenied("invalid_report_status")
        now = self.clock()
        request_id = "apr-" + uuid.uuid4().hex
        return ApprovalRecord(
            request_id=request_id, incident_id=incident_id, action_type=action.action_type,
            parameters=dict(action.parameters), target=action.target, evidence_refs=refs, reason=_clean(reason, 500),
            expected_effect=action.expected_effect, risk=action.risk, governance_state=_clean(governance_state, 40), report_status=report_status,
            binding_digest=binding_digest(incident_id, action.action_type, action.parameters, action.target, refs,
                                          report_status),
            requested_by=_clean(requested_by, 64), created_at=_ts(now),
            expires_at=_ts(expires_at if expires_at is not None else now + self.ttl), status=PENDING)

    def _register(self, record: ApprovalRecord, *, caused_by: str | None, decision_id: str | None,
                  evidence_meta: tuple[EvidenceMeta, ...], investigation_id: str, bound: "BindingV2 | None" = None) -> ApprovalRecord:
        """Record the request in the ledger FIRST, then store it. A v2 request is stored together with its binding."""
        v2 = {} if bound is None else {"digest_version": "2", "binding_digest_v2": bound.binding_digest_v2,
                                       "operation_id": bound.operation_id, "risk_class": bound.risk_class,
                                       "policy_set_version": bound.policy_set_version}
        entry = self.recorder.monitor(decision_id=decision_id or record.request_id, drift=False, caused_by=caused_by,
                                      outcome="approval_requested", request_id=record.request_id, action=record.action_type,
                                      target=record.target, risk=record.risk, binding_digest=record.binding_digest,
                                      expires_at=record.expires_at,
                                      idempotency_key=idempotency_key(record.incident_id, record.action_type, record.parameters, record.target),
                                      evidence_digest=evidence_digest(tuple(evidence_meta)), **v2)
        record = replace(record, ledger_request_entry=entry.entry_id)
        if bound is None:
            self.store.insert(record)
        else:
            self.store.insert_with_binding_v2(record, bound, record.created_at)
        self.store.put_evidence(record.request_id, investigation_id, tuple(evidence_meta), record.created_at)
        return record

    # -- decisions -----------------------------------------------------------------------------------
    def _authorise(self, request_id: str, credential: object) -> tuple[ApprovalRecord, Identity]:
        if not isinstance(request_id, str) or not _REQ_RE.match(request_id):
            raise ApprovalDenied("not_found")
        record = self.store.get(request_id)
        if record is None:
            raise ApprovalDenied("not_found")
        identity = self.auth.authenticate(credential)
        if identity is None:
            self._note_attempt(record, "unauthenticated", None)
            raise ApprovalDenied("unauthenticated")
        if identity.subject.startswith(POLICY_PRINCIPAL_PREFIX) or has_reserved_prefix(identity.subject):  # never a policy, agent or service principal
            self._note_attempt(record, "not_permitted", identity.subject)
            raise ApprovalDenied("not_permitted")
        spec = _spec(record.action_type)
        if spec is None or not is_permitted(identity.roles, spec.permission):
            self._note_attempt(record, "not_permitted", identity.subject)
            raise ApprovalDenied("not_permitted")
        return record, identity

    def reconcile_uncertain(self, request_id: str, credential: object, reason: str) -> None:
        """A person confirms they have checked the real state after an UNCERTAIN outcome, which re-opens that operation to a new
        request. It needs the same permission as approving that action. It executes nothing, and there is deliberately no
        HTTP route for it yet (a person with service access only)."""
        record, identity = self._authorise(request_id, credential)
        if self.store.claim_state(request_id) != "uncertain":
            raise ApprovalDenied("not_uncertain")
        key = idempotency_key(record.incident_id, record.action_type, record.parameters, record.target)
        if not self.store.release_uncertain(key, _ts(self.clock())):
            raise ApprovalDenied("not_uncertain")
        self.recorder.monitor(decision_id=record.request_id, drift=False, caused_by=record.ledger_request_entry,
                              outcome="idempotency_claim_reconciled", request_id=request_id, idempotency_key=key,
                              reviewer=_clean(identity.subject, 64), reason=_clean(reason, 200))

    def _note_attempt(self, record: ApprovalRecord, code: str, subject: str | None) -> None:
        try:
            self.recorder.monitor(decision_id=record.request_id, drift=False, caused_by=record.ledger_request_entry,
                                  outcome="approval_attempt_refused", request_id=record.request_id, code=code,
                                  subject=_clean(subject or "", 64))
        except GovernanceLedgerError:
            pass  # the refusal itself already happened; failing to log it must not turn into an approval

    def approve(self, request_id: str, credential: object, reason: str = "") -> ApprovalRecord:
        return self._decide(request_id, credential, reason, approve=True)

    def reject(self, request_id: str, credential: object, reason: str = "") -> ApprovalRecord:
        return self._decide(request_id, credential, reason, approve=False)

    def _decide(self, request_id: str, credential: object, reason: str, *, approve: bool) -> ApprovalRecord:
        record, identity = self._authorise(request_id, credential)
        bound = self.store.get_binding_v2(request_id)
        violation = separation_violation(identity.subject, record.requested_by, bound.on_behalf_of if bound else None)
        if violation:  # D22 / Phase 6 ID-05: enforced by the backend, whatever the user interface shows
            self._note_attempt(record, violation, identity.subject)
            raise ApprovalDenied(violation)
        if record.binding_digest != record.recomputed_digest() or (
                bound is not None and not (bound.digest_matches() and bound.consistent_with(record))):
            self._note_attempt(record, "binding_mismatch", identity.subject)
            raise ApprovalDenied("binding_mismatch")
        now = self.clock()
        if record.status == PENDING and _ts(now) >= record.expires_at:
            self.store.update_where(request_id, {"status": EXPIRED}, "status = ?", (PENDING,))
            self._note_attempt(record, "expired", identity.subject)
            raise ApprovalDenied("expired")
        if record.status != PENDING:
            self._note_attempt(record, f"not_pending:{record.status}", identity.subject)
            raise ApprovalDenied("not_pending", record.status)
        decided_at = _ts(now)
        new_status = APPROVED if approve else REJECTED
        fields: dict[str, Any] = {"status": new_status, "decided_by": identity.subject, "decided_at": decided_at,
                                  "decision_reason": _clean(reason, 300)}
        if approve:
            fields["seal"] = self.signer.seal(request_id=request_id, digest=record.binding_digest,
                                              approver=identity.subject, decided_at=decided_at,
                                              expires_at=record.expires_at, decision="approved")
        seal_v2 = None
        if approve and bound is not None:
            seal_v2 = self.signer.seal_v2(request_id=request_id, operation_id=bound.operation_id,
                                          binding_digest=bound.binding_digest_v2, risk_class=bound.risk_class,
                                          policy_set_version=bound.policy_set_version, approver=identity.subject,
                                          decided_at=decided_at, expires_at=bound.binding["expires_at"], decision="approved")
            won = self.store.decide_v2_atomic(request_id, fields, self.signer.key_id, seal_v2, decided_at)
        else:
            won = self.store.update_where(request_id, fields, "status = ? AND expires_at > ?", (PENDING, decided_at))
        if not won:
            raise ApprovalDenied("not_pending", "changed concurrently")
        try:
            entry = self.recorder.monitor(
                decision_id=request_id, drift=False, caused_by=record.ledger_request_entry,
                outcome="approval_granted" if approve else "approval_rejected", request_id=request_id,
                approver=identity.subject, binding_digest=record.binding_digest,
                decision_reason=_clean(reason, 300))
            if not self.store.update_where(request_id, {"ledger_decision_entry": entry.entry_id}, "status = ?", (new_status,)):
                raise GovernanceLedgerError("could not link the decision to its ledger entry")
        except GovernanceLedgerError as exc:
            if seal_v2 is not None:  # v2: status and seal reverted together
                self.store.revert_v2_decision(request_id, seal_v2)
            elif approve:  # best-effort revert; if it fails the approval stays unusable (no ledger_decision_entry)
                self.store.update_where(request_id, {"status": PENDING, "seal": None, "decided_by": None, "decided_at": None},
                                       "status = ? AND ledger_decision_entry IS NULL", (APPROVED,))
            raise ApprovalDenied("ledger_error", type(exc).__name__) from exc
        updated = self.store.get(request_id)
        assert updated is not None
        return updated

    def authorise_by_policy(self, request_id: str, decision: PolicyDecision) -> ApprovalRecord:
        """Record a POLICY authorisation (not a human one) for a pending request. Only a decision the versioned risk policy
        allowed is accepted. It is bound, sealed, expiring and single-use exactly like a human approval, and it is recorded
        in the ledger as ``approval_granted_by_policy`` with the policy version and rule so it can never be mistaken for a person."""
        if not isinstance(request_id, str) or not _REQ_RE.match(request_id):
            raise ApprovalDenied("not_found")
        record = self.store.get(request_id)
        if record is None:
            raise ApprovalDenied("not_found")
        if not decision.allowed or decision.risk != "low":
            raise ApprovalDenied("policy_does_not_allow")
        # The policy principal authorises existing recovery actions only (risk-policy-v1). A database update has no
        # automatic authorisation in policy set PSET-000001, whatever decision object a caller passes in.
        if record.action_type not in ACTIONS or self.store.get_binding_v2(request_id) is not None:
            raise ApprovalDenied("policy_does_not_allow")
        if self.policy_checker is None or not self.policy_checker(record):
            raise ApprovalDenied("policy_does_not_allow")
        if record.binding_digest != record.recomputed_digest():
            raise ApprovalDenied("binding_mismatch")
        now = self.clock()
        if record.status != PENDING:
            raise ApprovalDenied("not_pending", record.status)
        if _ts(now) >= record.expires_at:
            raise ApprovalDenied("expired")
        decided_at = _ts(now)
        fields = {"status": APPROVED, "decided_by": POLICY_PRINCIPAL, "decided_at": decided_at,
                  "decision_reason": _clean(f"{decision.version} {decision.rule}", 300),
                  "seal": self.signer.seal(request_id=request_id, digest=record.binding_digest, approver=POLICY_PRINCIPAL,
                                           decided_at=decided_at, expires_at=record.expires_at, decision="approved")}
        if not self.store.update_where(request_id, fields, "status = ? AND expires_at > ?", (PENDING, decided_at)):
            raise ApprovalDenied("not_pending", "changed concurrently")
        try:
            entry = self.recorder.monitor(
                decision_id=request_id, drift=False, caused_by=record.ledger_request_entry,
                outcome="approval_granted_by_policy", request_id=request_id, approver=POLICY_PRINCIPAL,
                policy_version=decision.version, policy_rule=decision.rule, risk_class=decision.risk,
                binding_digest=record.binding_digest)
            if not self.store.update_where(request_id, {"ledger_decision_entry": entry.entry_id}, "status = ?", (APPROVED,)):
                raise GovernanceLedgerError("could not link the decision to its ledger entry")
        except GovernanceLedgerError as exc:
            self.store.update_where(request_id, {"status": PENDING, "seal": None, "decided_by": None, "decided_at": None},
                                    "status = ? AND ledger_decision_entry IS NULL", (APPROVED,))
            raise ApprovalDenied("ledger_error", type(exc).__name__) from exc
        updated = self.store.get(request_id)
        assert updated is not None
        return updated

    def count_policy_authorisations(self, incident_id: str, action_type: str, target: str, *, excluding: str = "") -> int:
        return sum(1 for r in self.store.list() if r.request_id != excluding and r.incident_id == incident_id
                   and r.action_type == action_type and r.target == target and r.decided_by == POLICY_PRINCIPAL)

    def cancel(self, request_id: str, credential: object, reason: str = "") -> ApprovalRecord:
        record, identity = self._authorise(request_id, credential)
        if record.status not in (PENDING, APPROVED):
            raise ApprovalDenied("not_cancellable", record.status)
        if not self.store.update_where(request_id, {"status": CANCELLED, "decided_by": identity.subject,
                                                    "decision_reason": _clean(reason, 300)},
                                       "status IN (?, ?)", (PENDING, APPROVED)):
            raise ApprovalDenied("not_cancellable", "changed concurrently")
        self.recorder.monitor(decision_id=request_id, drift=False, caused_by=record.ledger_request_entry,
                              outcome="approval_cancelled", request_id=request_id, approver=identity.subject)
        return self.store.get(request_id)  # type: ignore[return-value]

    def is_v2(self, request_id: str) -> bool:
        return isinstance(request_id, str) and bool(_REQ_RE.match(request_id)) and self.store.get_binding_v2(request_id) is not None

    def cancel_v2(self, request_id: str, credential: object, reason: str = "") -> ApprovalRecord:
        """Withdraw a v2 request before any execution claim (Phase 6 AP-09). Allowed to the requester or the person who
        instructed the agent (their own request) and to a person holding the action's approval permission. Never for v1
        recovery approvals (D14), never after a claim exists, never by a policy or service principal."""
        if not isinstance(request_id, str) or not _REQ_RE.match(request_id):
            raise ApprovalDenied("not_found")
        record = self.store.get(request_id)
        if record is None:
            raise ApprovalDenied("not_found")
        bound = self.store.get_binding_v2(request_id)
        if bound is None:
            raise ApprovalDenied("not_available_for_v1")
        identity = self.auth.authenticate(credential)
        if identity is None:
            self._note_attempt(record, "unauthenticated", None)
            raise ApprovalDenied("unauthenticated")
        who = normalise_subject(identity.subject)
        own = who in {normalise_subject(record.requested_by), normalise_subject(bound.on_behalf_of)} - {""}
        spec = _spec(record.action_type)
        if who.startswith(("policy:", "service:")) or not (own or (
                not has_reserved_prefix(identity.subject) and spec is not None and is_permitted(identity.roles, spec.permission))):
            self._note_attempt(record, "not_permitted", identity.subject)
            raise ApprovalDenied("not_permitted")
        if record.status not in (PENDING, APPROVED) or self.store.claim_state(request_id) is not None:
            raise ApprovalDenied("not_cancellable", record.status)
        if not self.store.update_where(request_id, {"status": CANCELLED, "decided_by": identity.subject,
                                                    "decision_reason": _clean(reason, 300)},
                                       "status = ? AND consumed_at IS NULL", (record.status,)):
            raise ApprovalDenied("not_cancellable", "changed concurrently")
        try:
            self.recorder.monitor(decision_id=request_id, drift=False, caused_by=record.ledger_request_entry,
                                  outcome="approval_cancelled", request_id=request_id, approver=identity.subject,
                                  digest_version="2", operation_id=bound.operation_id, own_request=str(own).lower())
        except GovernanceLedgerError as exc:  # the cancellation must be recorded to stand: restore the previous state
            self.store.update_where(request_id, {"status": record.status, "decided_by": record.decided_by,
                                                 "decision_reason": record.decision_reason}, "status = ?", (CANCELLED,))
            raise ApprovalDenied("ledger_error", type(exc).__name__) from exc
        return self.store.get(request_id)  # type: ignore[return-value]

    def expire_if_due(self, request_id: str) -> bool:
        """Mark a v2 request ``expired`` once it is past ``expires_at`` (Phase 6 AP-08), so expiry is visible and final.
        The time-of-use checks stay authoritative; this only records what is already true. v1 recovery approvals are left
        to their existing lazy handling (D14). Never touches a request that has an execution claim. The change stands only
        if the ledger records it."""
        record = self.store.get(request_id) if isinstance(request_id, str) and _REQ_RE.match(request_id) else None
        if record is None or record.status not in (PENDING, APPROVED) or self.store.get_binding_v2(request_id) is None:
            return False
        now = _ts(self.clock())
        if now < record.expires_at or self.store.claim_state(request_id) is not None:
            return False
        if not self.store.update_where(request_id, {"status": EXPIRED}, "status = ? AND expires_at <= ? AND consumed_at IS NULL",
                                       (record.status, now)):
            return False
        try:
            self.recorder.monitor(decision_id=request_id, drift=False, caused_by=record.ledger_request_entry,
                                  outcome="approval_expired", request_id=request_id, previous_status=record.status)
        except GovernanceLedgerError:
            self.store.update_where(request_id, {"status": record.status}, "status = ?", (EXPIRED,))
            raise
        return True

    # -- verification (read-only) ----------------------------------------------------------------------
    def check(self, request_id: str) -> ApprovalCheck:
        record = self.store.get(request_id) if isinstance(request_id, str) and _REQ_RE.match(request_id) else None
        if record is None:
            return ApprovalCheck("missing", "no such request")
        if record.binding_digest != record.recomputed_digest():
            return ApprovalCheck("invalid", "binding_mismatch", record)
        bound = self.store.get_binding_v2(record.request_id)
        if bound is not None and not (bound.digest_matches() and bound.consistent_with(record)):
            return ApprovalCheck("invalid", "binding_mismatch", record)
        if validate_action_safely(record) is None:
            return ApprovalCheck("invalid", "action_no_longer_valid", record)
        now = _ts(self.clock())
        simple = {PENDING: "pending", REJECTED: "rejected", CANCELLED: "cancelled", CONSUMED: "consumed",
                  EXPIRED: "expired"}
        if record.status in (PENDING, APPROVED) and now >= record.expires_at:
            return ApprovalCheck("expired", "past expires_at", record)
        if record.status in simple:
            return ApprovalCheck(simple[record.status], record.status, record)
        if record.status != APPROVED:
            return ApprovalCheck("invalid", "unknown_status", record)
        if not record.decided_by or not record.decided_at or not self.signer.verify(
                record.seal, request_id=record.request_id, digest=record.binding_digest, approver=record.decided_by,
                decided_at=record.decided_at, expires_at=record.expires_at, decision="approved"):
            return ApprovalCheck("invalid", "seal_invalid", record)
        if not record.decided_by.startswith(POLICY_PRINCIPAL_PREFIX):  # re-checked at claim and consume, not only at decision
            violation = separation_violation(record.decided_by, record.requested_by, bound.on_behalf_of if bound else None)
            if violation:
                return ApprovalCheck("invalid", violation, record)
        if bound is not None and not self.signer.verify_v2(
                bound.seal_v2, bound.seal_kid, request_id=record.request_id, operation_id=bound.operation_id,
                binding_digest=bound.binding_digest_v2, risk_class=bound.risk_class,
                policy_set_version=bound.policy_set_version, approver=record.decided_by, decided_at=record.decided_at,
                expires_at=bound.binding["expires_at"], decision="approved"):
            return ApprovalCheck("invalid", "seal_invalid", record)
        if not record.ledger_decision_entry:
            return ApprovalCheck("invalid", "decision_not_recorded", record)
        spec = _spec(record.action_type)
        if record.decided_by.startswith(POLICY_PRINCIPAL_PREFIX):
            if record.decided_by != POLICY_PRINCIPAL or self.policy_checker is None or not self.policy_checker(record):
                return ApprovalCheck("invalid", "policy_no_longer_permits", record)
        elif not is_permitted(self.auth.current_roles(record.decided_by), spec.permission):
            return ApprovalCheck("invalid", "approver_no_longer_permitted", record)
        try:
            if self._terminal_since(record.ledger_request_entry):
                return ApprovalCheck("invalid", "governance_state_changed_since_request", record)
        except GovernanceLedgerError:
            return ApprovalCheck("invalid", "ledger_unreadable", record)
        return ApprovalCheck("approved_valid", "ok", record)

    def _terminal_since(self, request_entry_id: str | None) -> bool:
        """True if a TERMINAL ledger entry was written after the request (ordered by chain sequence)."""
        entries = self.recorder._entries()  # noqa: SLF001 - same package; one read of the chain
        anchor = next((e.sequence for e in entries if e.entry_id == request_entry_id), None)
        if anchor is None:
            return True  # the request is not in the ledger: not provably current, so unusable
        return any(e.entry_type.value == "TERMINAL" and e.sequence > anchor for e in entries)

    def consume(self, request_id: str, decision_id: str, expected_digest: str) -> ApprovalRecord:
        """Atomically spend an approval. Raises ``ApprovalDenied`` unless this caller won the single use."""
        verdict = self.check(request_id)
        if verdict.state != "approved_valid" or verdict.record is None:
            raise ApprovalDenied(verdict.state, verdict.reason)
        if self.store.get_binding_v2(request_id) is not None:
            raise ApprovalDenied("digest_v2_requires_consume_v2")
        if not hmac.compare_digest(verdict.record.binding_digest, expected_digest):
            raise ApprovalDenied("binding_mismatch", "approval is for a different action")
        now = _ts(self.clock())
        won = self.store.update_where(
            request_id, {"status": CONSUMED, "consumed_at": now, "consumed_by_decision": _clean(decision_id, 64)},
            "status = ? AND expires_at > ? AND ledger_decision_entry IS NOT NULL AND binding_digest = ?",
            (APPROVED, now, expected_digest))
        if not won:
            raise ApprovalDenied("consumed", "approval already used or no longer valid")
        return self.store.get(request_id)  # type: ignore[return-value]

    def consume_v2(self, request_id: str, decision_id: str, *, expected_digest_v2: str, operation_id: str,
                   active_policy: tuple[str, str], current_binding: Mapping[str, Any] | None = None) -> ApprovalRecord:
        """Atomically spend a v2 approval. Everything ``check`` verifies, plus (Phase 6 document 3 §4 and §6): the expected
        v2 digest and operation id, the ACTIVE policy set (version and digest), and, when given, the operation rebuilt from
        current server state. The final UPDATE re-asserts the v2 predicates, so exactly one caller can win."""
        verdict = self.check(request_id)
        if verdict.state != "approved_valid" or verdict.record is None:
            raise ApprovalDenied(verdict.state, verdict.reason)
        bound = self.store.get_binding_v2(request_id)
        if bound is None:
            raise ApprovalDenied("not_a_v2_approval")
        problem = verify_binding_v2(bound.binding, bound.binding_digest_v2, now=self.clock(), active_policy=active_policy,
                                    current_binding=current_binding)
        if problem:
            raise ApprovalDenied(problem)  # expired, policy_set_changed, target_changed, ...
        if not (hmac.compare_digest(bound.binding_digest_v2, expected_digest_v2) and hmac.compare_digest(bound.operation_id, operation_id)):
            raise ApprovalDenied("binding_mismatch", "approval is for a different operation")
        now = _ts(self.clock())
        won = self.store.update_where(
            request_id, {"status": CONSUMED, "consumed_at": now, "consumed_by_decision": _clean(decision_id, 64)},
            "status = ? AND expires_at > ? AND ledger_decision_entry IS NOT NULL AND binding_digest = ? AND EXISTS ("
            "SELECT 1 FROM approval_bindings_v2 b WHERE b.request_id = approval_requests.request_id AND b.binding_digest_v2 = ? "
            "AND b.operation_id = ? AND b.policy_set_version = ? AND b.policy_set_digest = ? AND b.seal_v2 IS NOT NULL)",
            (APPROVED, now, verdict.record.binding_digest, expected_digest_v2, operation_id, active_policy[0], active_policy[1]))
        if not won:
            raise ApprovalDenied("consumed", "approval already used or no longer valid")
        return self.store.get(request_id)  # type: ignore[return-value]


def validate_action_safely(record: ApprovalRecord) -> ValidatedAction | None:
    """Re-validate the stored action against the current allowlist and schemas (None if no longer acceptable)."""
    try:
        action = _validate(record.action_type, record.parameters)
    except ActionRejected:
        return None
    return action if action.target == record.target else None


def _database_update_binding_matches(canon: Mapping[str, Any], action: ValidatedAction) -> bool:
    """A database-update binding's target and scope must say exactly what the typed parameters say (defence in depth: the
    Gateway builds both from one validated proposal, so a mismatch is a wiring fault or tampering)."""
    p = action.parameters
    try:
        return (canon["target"]["database"] == p["database"] and canon["target"]["schema"] == p["db_schema"]
                and canon["target"]["table"] == p["table"] and canon["environment"]["id"] == p["environment_id"]
                and canon["scope"]["key_columns"] == [p["key_column"]]
                and canon["scope"]["permitted_fields"] == sorted(p["new_values"])
                and sorted(map(str, canon["scope"]["key_values"])) == sorted(map(str, p["key_values"])))
    except (KeyError, TypeError):
        return False
