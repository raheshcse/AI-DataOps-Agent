"""SQLite connection handling and explicit, forward-only, NON-destructive schema migrations.

* Only ``sqlite:///`` URLs are accepted. Any other scheme (including SQL Server) is refused, so this layer can
  never be pointed at ``dataops_sim``.
* Migrations only ever CREATE. There is no DROP, DELETE or TRUNCATE anywhere in this package (a test enforces it),
  and opening the database never resets anything.
* SQLite is single-host and has coarse write locking. Fine for local development and a single API process; it is
  NOT a multi-instance production database (see the Phase 8 document).
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlparse

DEFAULT_OPS_DB = Path(__file__).resolve().parents[2] / "data" / "operations.sqlite3"


class DatabaseConfigError(Exception):
    """The operational database URL is unusable. The message never contains credentials."""


class StoreError(Exception):
    """A storage failure. Carries a safe, generic reason only (never driver text or SQL)."""

    def __init__(self, reason: str = "storage_error") -> None:
        self.reason = reason
        super().__init__(reason)


def database_path_from_url(url: str | None) -> Path:
    """``sqlite:///relative.db`` / ``sqlite:////abs/path.db`` / ``sqlite:///C:/path.db`` -> Path. None -> default."""
    if url is None or not url.strip():
        return DEFAULT_OPS_DB
    parsed = urlparse(url.strip())
    if parsed.scheme != "sqlite" or parsed.netloc:
        raise DatabaseConfigError("DATABASE_URL must be a sqlite:/// URL (other databases are not supported in Phase 8)")
    raw = unquote(parsed.path)
    if raw.startswith("/") and len(raw) > 2 and raw[2] == ":":  # sqlite:///C:/x.db -> /C:/x.db
        raw = raw[1:]
    elif raw.startswith("//"):                                    # sqlite:////abs/x.db -> //abs/x.db
        raw = raw[1:]
    elif raw.startswith("/"):                                     # sqlite:///rel.db -> /rel.db  (relative)
        raw = raw[1:]
    if not raw or raw == ":memory:":
        raise DatabaseConfigError("DATABASE_URL must name a database file (in-memory databases are not supported)")
    return Path(raw)


_MIGRATION_1 = """
CREATE TABLE incidents (
    incident_id   TEXT PRIMARY KEY,
    external_ref  TEXT,
    idempotency_key TEXT,
    title         TEXT NOT NULL,
    description   TEXT NOT NULL,
    incident_type TEXT NOT NULL,
    severity      TEXT NOT NULL CHECK (severity IN ('low','medium','high','critical')),
    status        TEXT NOT NULL CHECK (status IN ('new','investigating','investigated','investigation_failed')),
    created_by    TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_incidents_external_ref ON incidents(external_ref) WHERE external_ref IS NOT NULL;
CREATE UNIQUE INDEX ux_incidents_idempotency ON incidents(idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX ix_incidents_status_created ON incidents(status, created_at);

CREATE TABLE investigations (
    investigation_id TEXT PRIMARY KEY,
    incident_id   TEXT NOT NULL REFERENCES incidents(incident_id),
    status        TEXT NOT NULL CHECK (status IN ('pending','running','completed','failed')),
    mode          TEXT NOT NULL,
    requested_by  TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    started_at    TEXT,
    completed_at  TEXT,
    report_status TEXT,
    summary       TEXT,
    report_json   TEXT,
    evidence_refs_json TEXT,
    error_kind    TEXT,
    error_message TEXT
);
CREATE UNIQUE INDEX ux_investigations_one_active ON investigations(incident_id) WHERE status IN ('pending','running');
CREATE INDEX ix_investigations_incident ON investigations(incident_id, created_at);

CREATE TABLE recoveries (
    recovery_id   TEXT PRIMARY KEY,
    incident_id   TEXT NOT NULL REFERENCES incidents(incident_id),
    investigation_id TEXT REFERENCES investigations(investigation_id),
    approval_request_id TEXT,
    action_type   TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    status        TEXT NOT NULL,
    execution_status TEXT NOT NULL DEFAULT 'not_run',
    reasons_json  TEXT NOT NULL DEFAULT '[]',
    decision_id   TEXT,
    ledger_entry_ids_json TEXT NOT NULL DEFAULT '[]',
    verified_outcome TEXT NOT NULL DEFAULT 'not_applicable'
        CHECK (verified_outcome IN ('verified','not_verified','unknown','not_applicable')),
    requested_by  TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    started_at    TEXT,
    completed_at  TEXT
);
CREATE UNIQUE INDEX ux_recoveries_request ON recoveries(approval_request_id) WHERE approval_request_id IS NOT NULL;
CREATE UNIQUE INDEX ux_recoveries_one_active ON recoveries(incident_id) WHERE status IN ('awaiting_approval','resuming');
CREATE INDEX ix_recoveries_incident ON recoveries(incident_id, created_at);

CREATE TABLE ticket_associations (
    association_id TEXT PRIMARY KEY,
    incident_id   TEXT NOT NULL UNIQUE REFERENCES incidents(incident_id),
    provider      TEXT NOT NULL,
    repository    TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('creating','creation_unconfirmed','creation_failed','open','closed')),
    external_id   TEXT,
    external_number INTEGER,
    url           TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    last_sync_at  TEXT,
    last_sync_result TEXT
);
CREATE UNIQUE INDEX ux_ticket_external ON ticket_associations(provider, repository, external_number)
    WHERE external_number IS NOT NULL;

CREATE TABLE ticket_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id TEXT NOT NULL REFERENCES incidents(incident_id),
    operation   TEXT NOT NULL,
    outcome     TEXT NOT NULL,
    error_kind  TEXT,
    at          TEXT NOT NULL
);
CREATE INDEX ix_ticket_events_incident ON ticket_events(incident_id, event_id);
"""

# Migration 2 (Phase 7 milestone 7.1): the operation record of Phase 6 document 4. Additive only: no existing table changes.
# The 27 transitions are literal here on purpose (a released migration never changes); a test proves they equal
# app.operations.states.TRANSITIONS. Triggers enforce the transition table, creation in PROPOSED, the version counter,
# immutable identity columns and unchangeable history rows, independently of application code. Row removal is refused
# by the protective triggers of migration 3.
_MIGRATION_2 = """
CREATE TABLE operations (
    operation_id      TEXT PRIMARY KEY CHECK (length(operation_id) = 35 AND substr(operation_id, 1, 3) = 'op-'),
    kind              TEXT NOT NULL CHECK (kind IN ('recovery_action','database_update')),
    action_type       TEXT NOT NULL,
    state             TEXT NOT NULL CHECK (state IN ('PROPOSED','VALIDATING','AUTHORISED','PENDING_APPROVAL','APPROVED','REJECTED','BLOCKED','EXECUTING','VERIFYING','SUCCEEDED','FAILED','UNCERTAIN','EXPIRED','CANCELLED')),
    state_reason      TEXT NOT NULL,
    version           INTEGER NOT NULL DEFAULT 1,
    proposal_digest   TEXT NOT NULL,
    reason_text       TEXT,
    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
    evidence_set_digest TEXT NOT NULL,
    report_status     TEXT NOT NULL,
    requested_by      TEXT NOT NULL,
    requester_kind    TEXT NOT NULL CHECK (requester_kind IN ('human','agent')),
    on_behalf_of      TEXT,
    incident_id       TEXT REFERENCES incidents(incident_id),
    investigation_id  TEXT REFERENCES investigations(investigation_id),
    recovery_id       TEXT REFERENCES recoveries(recovery_id),
    conversation_id   TEXT,
    turn_id           TEXT,
    agent_id          TEXT,
    environment_id    TEXT NOT NULL,
    environment_class TEXT NOT NULL CHECK (environment_class IN ('production','non_production_approved','non_production_unapproved','unknown')),
    target_json       TEXT NOT NULL,
    scope_json        TEXT NOT NULL DEFAULT '{}',
    parameters_json   TEXT NOT NULL DEFAULT '{}',
    expected_before_digest TEXT,
    before_image_json TEXT,
    risk_class        TEXT NOT NULL CHECK (risk_class IN ('LOW','MODERATE','HIGH','CRITICAL','UNKNOWN')),
    risk_rule         TEXT NOT NULL,
    risk_policy_version TEXT NOT NULL,
    policy_set_version TEXT NOT NULL,
    policy_set_digest TEXT NOT NULL,
    authorisation_decision_id TEXT,
    authorisation_outcome TEXT CHECK (authorisation_outcome IS NULL OR authorisation_outcome IN ('ALLOW_AUTONOMOUS','REQUIRE_APPROVAL','BLOCK')),
    invariant_result_json TEXT,
    approval_request_id TEXT,
    approval_digest_version INTEGER CHECK (approval_digest_version IS NULL OR approval_digest_version IN (1, 2)),
    approved_by       TEXT,
    decided_at        TEXT,
    claim_id          TEXT,
    grant_id          TEXT,
    idempotency_key   TEXT NOT NULL,
    execution_status  TEXT NOT NULL DEFAULT 'not_run' CHECK (execution_status IN ('not_run','granted','started','committed','rolled_back','unknown')),
    execution_started_at TEXT,
    execution_finished_at TEXT,
    executor_result_json TEXT,
    verification_status TEXT NOT NULL DEFAULT 'not_run' CHECK (verification_status IN ('not_run','passed','failed','inconclusive','unavailable')),
    verification_digest TEXT,
    after_image_digest TEXT,
    failure_code      TEXT,
    failure_detail    TEXT,
    uncertain_kind    TEXT CHECK (uncertain_kind IS NULL OR uncertain_kind IN ('interrupted','unrecorded_success','unrecorded_failure','verification_unavailable','verification_mismatch')),
    reconciled_by     TEXT,
    reconciled_at     TEXT,
    reconcile_note    TEXT,
    ledger_entry_ids_json TEXT NOT NULL DEFAULT '[]',
    ledger_receipts_json TEXT NOT NULL DEFAULT '[]',
    ledger_commit_state TEXT NOT NULL DEFAULT 'not_recorded' CHECK (ledger_commit_state IN ('not_recorded','committed','pending_outbox','degraded')),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    completed_at      TEXT,
    expires_at        TEXT
);
CREATE UNIQUE INDEX ux_operations_open_key ON operations(idempotency_key) WHERE state IN ('PROPOSED','VALIDATING','AUTHORISED','PENDING_APPROVAL','APPROVED','EXECUTING','VERIFYING','UNCERTAIN');
CREATE UNIQUE INDEX ux_operations_inflight_target ON operations(environment_id, target_json) WHERE state IN ('EXECUTING','VERIFYING','UNCERTAIN');
CREATE UNIQUE INDEX ux_operations_approval ON operations(approval_request_id) WHERE approval_request_id IS NOT NULL;
CREATE UNIQUE INDEX ux_operations_recovery ON operations(recovery_id) WHERE recovery_id IS NOT NULL;
CREATE INDEX ix_operations_state ON operations(state, updated_at);
CREATE INDEX ix_operations_incident ON operations(incident_id, created_at);
CREATE INDEX ix_operations_requester ON operations(requested_by, created_at);
CREATE INDEX ix_operations_expiry ON operations(expires_at) WHERE state IN ('PENDING_APPROVAL','APPROVED','AUTHORISED');

CREATE TABLE operation_events (
    event_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id    TEXT NOT NULL REFERENCES operations(operation_id),
    from_state      TEXT,
    to_state        TEXT NOT NULL,
    reason_code     TEXT NOT NULL,
    actor           TEXT NOT NULL,
    occurred_at     TEXT NOT NULL,
    ledger_entry_id TEXT
);
CREATE INDEX ix_operation_events_operation ON operation_events(operation_id, event_id);

CREATE TABLE operation_allowed_transitions (
    from_state TEXT NOT NULL,
    to_state   TEXT NOT NULL,
    rule_id    TEXT NOT NULL,
    PRIMARY KEY (from_state, to_state)
);
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('PROPOSED','VALIDATING','EXEC-001');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('PROPOSED','CANCELLED','LIFE-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('VALIDATING','AUTHORISED','RISK-007');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('VALIDATING','PENDING_APPROVAL','RISK-005');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('VALIDATING','BLOCKED','FAIL-001');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('VALIDATING','CANCELLED','LIFE-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('AUTHORISED','EXECUTING','EXEC-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('AUTHORISED','EXPIRED','EXEC-004');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('AUTHORISED','BLOCKED','INV-010');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('AUTHORISED','CANCELLED','LIFE-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('PENDING_APPROVAL','APPROVED','HUM-001');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('PENDING_APPROVAL','REJECTED','HUM-005');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('PENDING_APPROVAL','EXPIRED','EXEC-004');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('PENDING_APPROVAL','BLOCKED','PADM-007');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('PENDING_APPROVAL','CANCELLED','LIFE-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('APPROVED','EXECUTING','EXEC-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('APPROVED','EXPIRED','EXEC-004');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('APPROVED','BLOCKED','INV-010');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('APPROVED','CANCELLED','LIFE-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('EXECUTING','VERIFYING','INV-017');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('EXECUTING','FAILED','DATA-004');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('EXECUTING','UNCERTAIN','INV-016');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('VERIFYING','SUCCEEDED','LIFE-004');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('VERIFYING','FAILED','LIFE-004');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('VERIFYING','UNCERTAIN','ASSUR-004');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('UNCERTAIN','FAILED','HUM-006');
INSERT INTO operation_allowed_transitions (from_state, to_state, rule_id) VALUES ('UNCERTAIN','SUCCEEDED','HUM-006');

CREATE TRIGGER trg_operations_start_proposed BEFORE INSERT ON operations
WHEN NEW.state <> 'PROPOSED' OR NEW.version <> 1
BEGIN SELECT RAISE(ABORT, 'operation_must_start_proposed'); END;

CREATE TRIGGER trg_operations_transition BEFORE UPDATE OF state ON operations
WHEN NOT EXISTS (SELECT 1 FROM operation_allowed_transitions t WHERE t.from_state = OLD.state AND t.to_state = NEW.state)
BEGIN SELECT RAISE(ABORT, 'invalid_operation_transition'); END;

CREATE TRIGGER trg_operations_version BEFORE UPDATE ON operations
WHEN NEW.version <> OLD.version + 1
BEGIN SELECT RAISE(ABORT, 'operation_version_not_incremented'); END;

CREATE TRIGGER trg_operations_identity BEFORE UPDATE OF operation_id, kind, action_type, proposal_digest, requested_by,
    requester_kind, on_behalf_of, idempotency_key, created_at ON operations
BEGIN SELECT RAISE(ABORT, 'operation_identity_is_immutable'); END;

CREATE TRIGGER trg_operation_events_append_only BEFORE UPDATE OF event_id, operation_id, from_state, to_state, reason_code,
    actor, occurred_at ON operation_events
BEGIN SELECT RAISE(ABORT, 'operation_events_are_append_only'); END;

CREATE TRIGGER trg_transitions_no_insert BEFORE INSERT ON operation_allowed_transitions
BEGIN SELECT RAISE(ABORT, 'transition_table_is_fixed'); END;

CREATE TRIGGER trg_transitions_no_update BEFORE UPDATE ON operation_allowed_transitions
BEGIN SELECT RAISE(ABORT, 'transition_table_is_fixed'); END;

"""

# Migration 3 (Phase 7 milestone 7.1, CF7-04 option A, owner-approved): protective triggers that refuse row removal from
# the three operation tables, whatever the connection's foreign-key setting. Each body only aborts. The exact form
# "CREATE TRIGGER <name> BEFORE DELETE ON <table> BEGIN SELECT RAISE(ABORT, '<code>'); END" is the one form the static
# test in tests/test_api_persistence.py accepts; any other destructive SQL in this package still fails it.
_MIGRATION_3 = """
CREATE TRIGGER trg_operations_no_delete BEFORE DELETE ON operations
BEGIN SELECT RAISE(ABORT, 'operations_are_not_deleted'); END;

CREATE TRIGGER trg_operation_events_no_delete BEFORE DELETE ON operation_events
BEGIN SELECT RAISE(ABORT, 'operation_events_are_append_only'); END;

CREATE TRIGGER trg_transitions_no_delete BEFORE DELETE ON operation_allowed_transitions
BEGIN SELECT RAISE(ABORT, 'transition_table_is_fixed'); END;
"""

# Migration 4 (Phase 7 milestone 7.2, owner-approved): stored responses for the Idempotency-Key header of the mutating
# approval and operation routes. One row per (caller, route, key); a row older than the retention period may be replaced.
_MIGRATION_4 = """
CREATE TABLE api_idempotency_keys (
    caller          TEXT NOT NULL,
    route           TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_digest  TEXT NOT NULL,
    status_code     INTEGER NOT NULL,
    response_json   TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (caller, route, idempotency_key)
);
CREATE INDEX ix_api_idempotency_created ON api_idempotency_keys(created_at);
"""

# Migration 5 (Phase 7 milestones 7.5 and 7.7): single-use execution grants, the transactional ledger outbox and the
# persisted ledger mode. Nothing here is ever deleted: grants and outbox rows only change state, enforced by triggers.
_MIGRATION_5 = """
CREATE TABLE execution_grants (
    grant_id            TEXT PRIMARY KEY CHECK (length(grant_id) = 36 AND substr(grant_id, 1, 4) = 'grt-'),
    operation_id        TEXT NOT NULL REFERENCES operations(operation_id),
    approval_request_id TEXT NOT NULL,
    claim_ref           TEXT NOT NULL,
    binding_digest      TEXT NOT NULL,
    plan_digest         TEXT NOT NULL,
    nonce               TEXT NOT NULL UNIQUE,
    key_id              TEXT NOT NULL,
    seal                TEXT NOT NULL,
    issued_at           TEXT NOT NULL,
    expires_at          TEXT NOT NULL,
    state               TEXT NOT NULL DEFAULT 'issued' CHECK (state IN ('issued','redeemed','expired','void')),
    redeemed_at         TEXT,
    redeemed_by         TEXT
);
CREATE UNIQUE INDEX ux_grants_operation ON execution_grants(operation_id);

CREATE TABLE ledger_outbox (
    outbox_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id        TEXT NOT NULL UNIQUE CHECK (length(event_id) = 36 AND substr(event_id, 1, 4) = 'evt-'),
    operation_id    TEXT,
    decision_id     TEXT NOT NULL,
    event_code      TEXT NOT NULL,
    outcome         TEXT NOT NULL,
    caused_by       TEXT,
    payload_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    state           TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','delivered')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    last_attempt_at TEXT,
    delivered_at    TEXT,
    ledger_entry_id TEXT
);
CREATE INDEX ix_outbox_state ON ledger_outbox(state, outbox_id);
CREATE INDEX ix_outbox_operation ON ledger_outbox(operation_id);

CREATE TABLE ledger_mode (
    singleton  INTEGER PRIMARY KEY CHECK (singleton = 1),
    mode       TEXT NOT NULL CHECK (mode IN ('normal','degraded')),
    reason     TEXT NOT NULL,
    since      TEXT NOT NULL,
    changed_by TEXT NOT NULL
);
INSERT INTO ledger_mode (singleton, mode, reason, since, changed_by)
VALUES (1, 'normal', 'initial', strftime('%Y-%m-%dT%H:%M:%fZ','now'), 'migration_5');

CREATE TRIGGER trg_grants_single_use BEFORE UPDATE OF state ON execution_grants WHEN OLD.state <> 'issued'
BEGIN SELECT RAISE(ABORT, 'grant_already_settled'); END;

CREATE TRIGGER trg_grants_fields_fixed BEFORE UPDATE OF grant_id, operation_id, approval_request_id, claim_ref, binding_digest, plan_digest, nonce, key_id, seal, issued_at, expires_at ON execution_grants
BEGIN SELECT RAISE(ABORT, 'grant_is_immutable'); END;

CREATE TRIGGER trg_outbox_event_fixed BEFORE UPDATE OF event_id, operation_id, decision_id, event_code, outcome, caused_by, payload_json, created_at ON ledger_outbox
BEGIN SELECT RAISE(ABORT, 'outbox_event_is_immutable'); END;

CREATE TRIGGER trg_outbox_delivered_final BEFORE UPDATE OF state ON ledger_outbox WHEN OLD.state = 'delivered'
BEGIN SELECT RAISE(ABORT, 'outbox_event_already_delivered'); END;

CREATE TRIGGER trg_grants_no_delete BEFORE DELETE ON execution_grants
BEGIN SELECT RAISE(ABORT, 'grants_are_not_deleted'); END;

CREATE TRIGGER trg_outbox_no_delete BEFORE DELETE ON ledger_outbox
BEGIN SELECT RAISE(ABORT, 'outbox_events_are_not_deleted'); END;

CREATE TRIGGER trg_ledger_mode_no_delete BEFORE DELETE ON ledger_mode
BEGIN SELECT RAISE(ABORT, 'ledger_mode_is_not_deleted'); END;
"""

# (version, script). Append only; never edit a released migration.
_MIGRATION_6 = """
-- Phase 9.3: Ecommerce diagnostic runs. Separate from incident investigations (those are incident-bound). A run holds only the
-- exact tool, its small argument set, its lifecycle and a COUNTS-ONLY result. Reads are always filtered by the owner.
CREATE TABLE diagnostic_runs (
    run_id         TEXT PRIMARY KEY CHECK (run_id GLOB 'dgr-*'),
    decision_id    TEXT NOT NULL UNIQUE CHECK (decision_id GLOB 'agd-*'),
    requested_by   TEXT NOT NULL CHECK (length(requested_by) BETWEEN 1 AND 200),
    principal_ref  TEXT NOT NULL CHECK (principal_ref GLOB 'sub-*'),
    tool           TEXT NOT NULL CHECK (tool IN ('check_ecommerce_target','check_referential_integrity','check_delivery_completeness','check_delivery_timeline','check_missing_values','check_duplicate_keys','profile_ecommerce_timestamps','run_ecommerce_diagnostics')),
    arg_digest     TEXT NOT NULL CHECK (arg_digest GLOB 'sha256:*'),
    arguments_json TEXT NOT NULL CHECK (length(arguments_json) <= 256),
    status         TEXT NOT NULL CHECK (status IN ('pending','running','completed','failed')),
    error_kind     TEXT CHECK (error_kind IS NULL OR error_kind IN ('interrupted','expired','cancelled','service_unavailable','identity_mismatch','busy','timeout','guard_refused','db_error','result_too_large','authorisation_rejected','output_rejected','tool_error')),
    result_json    TEXT CHECK (result_json IS NULL OR length(CAST(result_json AS BLOB)) <= 65536),
    result_digest  TEXT,
    result_bytes   INTEGER CHECK (result_bytes IS NULL OR (result_bytes >= 0 AND result_bytes <= 65536)),
    created_at     TEXT NOT NULL,
    started_at     TEXT,
    completed_at   TEXT,
    deadline_at    TEXT NOT NULL,
    CHECK ((status = 'completed' AND result_json IS NOT NULL AND result_digest IS NOT NULL AND result_bytes IS NOT NULL AND error_kind IS NULL AND completed_at IS NOT NULL)
        OR (status = 'failed' AND result_json IS NULL AND error_kind IS NOT NULL AND completed_at IS NOT NULL)
        OR (status IN ('pending','running') AND result_json IS NULL AND error_kind IS NULL AND completed_at IS NULL))
);
CREATE UNIQUE INDEX ux_diagnostic_runs_active ON diagnostic_runs (requested_by, tool, arg_digest) WHERE status IN ('pending','running');
CREATE INDEX ix_diagnostic_runs_owner ON diagnostic_runs (requested_by, created_at);
CREATE INDEX ix_diagnostic_runs_finished ON diagnostic_runs (completed_at) WHERE status IN ('completed','failed');
CREATE INDEX ix_diagnostic_runs_deadline ON diagnostic_runs (deadline_at) WHERE status IN ('pending','running');
"""

# Phase 9.3 follow-up: record that the owner asked to cancel a RUNNING diagnostic. The one reviewed DDL statement in the persistence layer
# (pinned verbatim by tests/delete_guard.py: exactly once, in this file only). Migration 6 above is immutable and unchanged. A database
# that already has the column (it applied an earlier draft of migration 6) skips the ADD COLUMN, so migration 7 is safe on every database;
# it only adds a nullable column, so every existing row, table and migration record is preserved.
_MIGRATION_7_DDL = "ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT"
_MIGRATION_7_COLUMN = ("diagnostic_runs", "cancel_requested_at")
_MIGRATION_7 = _MIGRATION_7_DDL

_MIGRATION_8 = """
-- Phase 10.1: durable, owner-scoped assistant conversations. The owner is the authenticated token subject (never client supplied).
-- No message body is a credential: user text is stored AFTER secret redaction. Clearing a conversation blanks its content in place.
CREATE TABLE assistant_conversations (
    conversation_id TEXT PRIMARY KEY CHECK (conversation_id GLOB 'cnv-*' AND length(conversation_id) = 36),
    owner_subject   TEXT NOT NULL CHECK (length(owner_subject) BETWEEN 1 AND 64),
    title           TEXT NOT NULL CHECK (length(title) <= 80),
    status          TEXT NOT NULL CHECK (status IN ('active','archived')),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    message_count   INTEGER NOT NULL DEFAULT 0 CHECK (message_count >= 0),
    next_seq        INTEGER NOT NULL DEFAULT 1 CHECK (next_seq >= 1),
    cleared_at      TEXT
);
CREATE INDEX ix_assistant_conversations_owner ON assistant_conversations (owner_subject, status, updated_at);
CREATE TABLE assistant_messages (
    message_id      TEXT PRIMARY KEY CHECK (message_id GLOB 'msg-*'),
    conversation_id TEXT NOT NULL REFERENCES assistant_conversations (conversation_id),
    seq             INTEGER NOT NULL CHECK (seq >= 1),
    role            TEXT NOT NULL CHECK (role IN ('user','assistant')),
    created_at      TEXT NOT NULL,
    content         TEXT CHECK (content IS NULL OR length(content) <= 4000),
    intent          TEXT CHECK (intent IS NULL OR length(intent) <= 40),
    blocks_json     TEXT NOT NULL DEFAULT '[]' CHECK (length(CAST(blocks_json AS BLOB)) <= 131072),
    meta_json       TEXT CHECK (meta_json IS NULL OR length(meta_json) <= 4000),
    UNIQUE (conversation_id, seq)
);
CREATE TABLE assistant_message_keys (
    conversation_id      TEXT NOT NULL REFERENCES assistant_conversations (conversation_id),
    idempotency_key      TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 64),
    request_digest       TEXT NOT NULL,
    user_message_id      TEXT NOT NULL,
    assistant_message_id TEXT NOT NULL,
    created_at           TEXT NOT NULL,
    PRIMARY KEY (conversation_id, idempotency_key)
);
CREATE TABLE assistant_model_calls (
    call_id           TEXT PRIMARY KEY,
    conversation_id   TEXT NOT NULL,
    request_id        TEXT NOT NULL,
    task              TEXT NOT NULL,
    intent            TEXT,
    provider          TEXT NOT NULL,
    model             TEXT NOT NULL,
    prompt_version    TEXT NOT NULL,
    started_at        TEXT NOT NULL,
    completed_at      TEXT NOT NULL,
    prompt_tokens     INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    estimated         INTEGER NOT NULL DEFAULT 0,
    est_cost_usd      REAL,
    result            TEXT NOT NULL CHECK (result IN ('ok','invalid','error','refused')),
    error_kind        TEXT,
    latency_ms        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_assistant_model_calls_conversation ON assistant_model_calls (conversation_id, started_at);
"""

MIGRATIONS: list[tuple[int, str]] = [(1, _MIGRATION_1), (2, _MIGRATION_2), (3, _MIGRATION_3), (4, _MIGRATION_4),
                                     (5, _MIGRATION_5), (6, _MIGRATION_6), (7, _MIGRATION_7), (8, _MIGRATION_8)]
LATEST_VERSION = MIGRATIONS[-1][0]


class OperationsDatabase:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_OPS_DB

    def connect(self) -> sqlite3.Connection:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        except (OSError, sqlite3.Error) as exc:
            raise StoreError("cannot_open_database") from exc
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def schema_version(self) -> int:
        try:
            with closing(self.connect()) as conn:
                row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
                if row is None:
                    return 0
                return int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
        except sqlite3.Error as exc:
            raise StoreError("schema_check_failed") from exc

    def migrate(self) -> int:
        """Apply any missing migrations, each in its own transaction. Safe to call repeatedly. Returns the version."""
        try:
            with closing(self.connect()) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
                current = int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
                if current > LATEST_VERSION:
                    raise StoreError("database_newer_than_application")
                for version, script in MIGRATIONS:
                    if version <= current:
                        continue
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        for statement in _split(script):
                            if statement == _MIGRATION_7_DDL and _has_column(conn, *_MIGRATION_7_COLUMN):
                                continue                      # already present (an earlier draft of migration 6 created it): nothing to add
                            conn.execute(statement)
                        conn.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                                     (version,))
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
                return LATEST_VERSION
        except StoreError:
            raise
        except sqlite3.Error as exc:
            raise StoreError("migration_failed") from exc


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column for row in conn.execute(f"PRAGMA table_info({table})"))


_TRIGGER_START = re.compile(r"^CREATE\s+(?:TEMP\s+|TEMPORARY\s+)?TRIGGER\b", re.IGNORECASE)
_TRIGGER_END = re.compile(r"\bEND$", re.IGNORECASE)


def _split(script: str) -> list[str]:
    """Split a migration into statements on ';'. A ``CREATE TRIGGER ... BEGIN ...; END`` body contains ';' itself, so its
    pieces are joined back until the closing END. Scripts without triggers split exactly as before."""
    statements: list[str] = []
    pending: list[str] = []
    for part in script.split(";"):
        if not pending and not part.strip():
            continue
        pending.append(part)
        text = ";".join(pending).strip()
        if _TRIGGER_START.match(text) and not _TRIGGER_END.search(text):
            continue  # inside a trigger body: keep collecting
        if text:
            statements.append(text)
        pending = []
    if pending and ";".join(pending).strip():
        statements.append(";".join(pending).strip())  # an unterminated trigger: let SQLite reject it (migration fails)
    return statements
