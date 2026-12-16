"""Deterministic intent routing for the DataOps Assistant (Phase 7.8).

There is no language model behind this chat and no chat endpoint in the API, so a message cannot be "answered" by
generation. What the assistant does instead is honest and checkable: it maps what was typed onto ONE of a fixed set of
read-only questions the backend can really answer (pipelines, runs, incidents, investigations, operations, approvals,
ledger, environments), or onto the existing, governed investigation start. Anything else is declined plainly.

This module is pure (no Streamlit, no HTTP). It never builds SQL, never names a write, and has no intent that executes,
approves, proposes or verifies anything. An action request is recognised only so that it can be refused clearly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping, Sequence

# --- intents ---------------------------------------------------------------------------------------------------------
HELP = "help"
PIPELINES = "pipelines"
RUNS = "runs"
QUALITY = "quality"
INCIDENTS = "incidents"
INCIDENT = "incident"
INVESTIGATE = "investigate"
REPORT = "report"
OPERATIONS = "operations"
OPERATION = "operation"
APPROVALS = "approvals"
LEDGER = "ledger"
GOVERNANCE = "governance"
ENVIRONMENTS = "environments"
TABLES = "tables"
ACTION_REQUEST = "action_request"
SQL_REQUEST = "sql_request"
UNSAFE_REQUEST = "unsafe_request"    # Phase 8: shell, code or arbitrary-URL requests; refused, never dispatched
CLARIFY = "clarify"                  # Phase 8: the assistant needs one specific detail before it can answer
FOLLOWUP_DATA = "followup_data"      # Phase 8: a question about data already shown in this conversation (no new retrieval)
UNKNOWN = "unknown"

#: Every intent the assistant can answer, with the real endpoints behind it. The UI builds its suggested prompts from
#: this table, so a suggestion can never promise something the router cannot do.
CAPABILITIES: tuple[tuple[str, str, str, str], ...] = (
    (PIPELINES, "Which pipelines exist?", "GET /simulator/pipelines", "Lists the pipelines the simulator reports."),
    (RUNS, "Show failed pipeline runs", "GET /simulator/runs", "Recent runs, and what share succeeded."),
    (QUALITY, "How is data quality right now?", "GET /dashboard/summary", "The backend's own data-quality summary."),
    (INCIDENTS, "List open incidents", "GET /incidents", "Incidents the platform has recorded."),
    (INVESTIGATE, "Investigate incident <id>", "POST /incidents/{id}/investigations",
     "Runs the read-only investigation agent; needs the investigation:run permission."),
    (REPORT, "Show the report for incident <id>", "GET /incidents/{id}/report", "The latest completed investigation."),
    (OPERATIONS, "Which operations need attention?", "GET /operations", "Proposed actions and their recorded state."),
    (APPROVALS, "What is waiting for approval?", "GET /approvals", "Pending human approval requests."),
    (GOVERNANCE, "Is governance healthy?", "GET /ledger/governance-status", "Ledger mode, chain, writer and verifier."),
    (LEDGER, "Summarise recent ledger activity", "GET /ledger/summary", "Recorded governance outcomes."),
    (ENVIRONMENTS, "Which environments and databases are connected?", "GET /databases", "Read-only data sources."),
)

_ID = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+")
_SQL = re.compile(r"\b(select\s.+\sfrom|insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+(table|database)|"
                  r"alter\s+table|truncate\s+table|create\s+table|exec(ute)?\s+(sp_|xp_)\w+|merge\s+into)\b", re.I | re.S)
_UNSAFE = re.compile(r"(\b[a-z][a-z0-9+.\-]{1,30}://|\b(powershell|cmd\.exe|sudo|rm\s+-rf|curl|wget|os\.system|subprocess|import\s+os|"
                     r"python\s+-c|bash\s+-c|invoke-expression)\b|\b(eval|exec)\s*\()", re.I)
_ACTION = re.compile(r"\b(fix|repair|re-?run|restart|apply|execute|run the|update|delete|remove|restore|rollback|"
                     r"roll back|approve|reject|cancel|resolve|close|patch|correct|backfill|re-?process)\b", re.I)


@dataclass(frozen=True)
class Intent:
    kind: str
    subject: str | None = None          # an identifier that exists in the backend's own list, never a guess
    filters: Mapping[str, str] = field(default_factory=dict)
    note: str = ""                      # why the router chose this (shown to the user as the "interpretation")


def _has(text: str, *words: str) -> bool:
    return any(re.search(rf"\b{w}", text) for w in words)


def find_identifier(message: str, known: Sequence[str]) -> str | None:
    """An identifier is accepted only if the backend itself lists it. Case-insensitive match against ``known``."""
    lookup = {k.lower(): k for k in known}
    for token in _ID.findall(message):
        if token.lower() in lookup:
            return lookup[token.lower()]
    for key_lower, key in lookup.items():            # an identifier typed inside other punctuation
        if key_lower in message.lower() and len(key_lower) >= 6:
            return key
    return None


def route(message: str, *, incidents: Sequence[str] = (), operations: Sequence[str] = ()) -> Intent:
    """Map one message to one intent. ``incidents`` and ``operations`` are the identifiers the backend listed."""
    text = " ".join((message or "").split())
    low = text.lower()
    if not text:
        return Intent(UNKNOWN, note="empty message")
    if _SQL.search(text):
        return Intent(SQL_REQUEST, note="the message contains SQL")
    if _UNSAFE.search(text):
        return Intent(UNSAFE_REQUEST, note="the message asks for a command, code or an arbitrary URL")

    incident = find_identifier(text, incidents)
    operation = find_identifier(text, operations)

    if _has(low, "help", "what can you", "capabilit", "what do you do", "how do i use"):
        return Intent(HELP, note="a question about this assistant")
    if _has(low, "investigat", "root cause", "diagnos", "analy[sz]e", "why did", "what went wrong", "look into"):
        if incident:
            return Intent(INVESTIGATE, incident, note="start the read-only investigation agent for this incident")
        return Intent(INCIDENTS, note="an investigation needs an incident; here are the ones the platform knows")
    if _has(low, "report", "findings", "root-cause", "summary of incident") and incident:
        return Intent(REPORT, incident, note="the latest completed investigation report")
    if operation and not _ACTION.search(low):
        return Intent(OPERATION, operation, note="one operation, as the backend recorded it")
    if incident and not _ACTION.search(low):
        return Intent(INCIDENT, incident, note="one incident and its workflow status")
    if _ACTION.search(low) and not _has(low, "show", "list", "what", "which", "status", "how many", "is there"):
        return Intent(ACTION_REQUEST, operation or incident,
                      note="a request to change something; this assistant cannot execute, approve or propose")
    if _has(low, "approval", "approve", "waiting", "pending", "sign-?off"):
        return Intent(APPROVALS, filters={"status": "pending"}, note="pending human approvals")
    if _has(low, "governance", "gateway", "policy", "verifier", "writer", "degraded", "chain", "integrity"):
        return Intent(GOVERNANCE, note="governance and ledger status")
    if _has(low, "ledger", "audit", "verbaledger", "evidence"):
        return Intent(LEDGER, note="recorded ledger activity")
    if _has(low, "operation", "recover", "remediation", "proposed action", "attention", "blocked", "uncertain"):
        state = next((s.upper() for s in ("blocked", "uncertain", "failed", "executing", "succeeded", "rejected")
                      if s in low), "")
        return Intent(OPERATIONS, filters={"state": state} if state else {}, note="recorded operations")
    if _has(low, "table", "schema", "column"):
        return Intent(TABLES, note="read-only table metadata")
    if _has(low, "environment", "database", "data source", "connected", "connection"):
        return Intent(ENVIRONMENTS, note="configured data sources")
    if _has(low, "incident", "alert", "ticket"):
        return Intent(INCIDENTS, note="recorded incidents")
    if _has(low, "run", "runs", "execution", "failed", "failure", "history", "job"):
        return Intent(RUNS, filters={"status": "failed"} if _has(low, "fail", "error", "broken") else {},
                      note="pipeline run history")
    if _has(low, "pipeline"):
        return Intent(PIPELINES, note="the pipeline catalogue")
    if _has(low, "quality", "duplicate", "freshness", "stale", "reconcil", "health", "status", "overview", "summary"):
        return Intent(QUALITY, note="the backend's data-quality summary")
    return Intent(UNKNOWN, note="no supported question recognised")
