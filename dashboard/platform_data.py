"""Reading and shaping backend data for the platform UI (Phase 7.8). No Streamlit, no rendering: pure functions over
:class:`dashboard.http_core.Result`, so every rule here is unit-testable without a browser.

Three rules run through this module:

* **Nothing is invented.** Every number comes from an endpoint. A metric whose source is unavailable is ``None``, and the
  UI draws an em dash or an unavailable panel; it is never silently turned into ``0``.
* **Counts say what they cover.** Operation counts are exact when the whole list fits inside the fetch cap, and are
  explicitly marked as covering only the most recent N when it does not.
* **The backend classifies, not the UI.** State, risk class, outcome and audit status are shown as the backend reported
  them. The only grouping done here is presentational (which states belong to which lifecycle stage).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence

from dashboard.http_core import Problem, Result

MAX_OPERATIONS = 300          # fetch cap: counts are exact at or below this, and labelled as partial above it
PAGE = 100                    # the API's maximum page size for operations
OPEN_STATES = ("PROPOSED", "VALIDATING", "AUTHORISED", "PENDING_APPROVAL", "APPROVED", "EXECUTING", "VERIFYING", "UNCERTAIN")
TERMINAL_STATES = ("SUCCEEDED", "FAILED", "BLOCKED", "REJECTED", "EXPIRED", "CANCELLED")
ALL_STATES = OPEN_STATES + TERMINAL_STATES

# Which states each Overview lifecycle stage counts (presentational grouping only).
STAGE_STATES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    ("Proposed", "▤", ("PROPOSED",), "info"),
    ("Evaluating", "⚙", ("VALIDATING",), "violet"),
    ("Approval", "◔", ("PENDING_APPROVAL",), "warning"),
    ("Executing", "▶", ("AUTHORISED", "APPROVED", "EXECUTING"), "cyan"),
    ("Verifying", "◎", ("VERIFYING",), "violet"),
    ("Verified", "✓", ("SUCCEEDED",), "success"),
)
# Governance decision outcome, derived from the state an operation reached. Used for the trend chart's three series.
DECISION_APPROVED = ("AUTHORISED", "APPROVED", "EXECUTING", "VERIFYING", "SUCCEEDED", "FAILED")
DECISION_DENIED = ("BLOCKED", "REJECTED")
DECISION_UNCERTAIN = ("UNCERTAIN",)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: object) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------------------------- containers
@dataclass(frozen=True)
class Operations:
    """A bounded page-through of the operation list, with exact counts when the whole list was read."""
    items: tuple[Mapping[str, Any], ...] = ()
    total: int | None = None
    problem: Problem | None = None
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.problem is None

    @property
    def by_state(self) -> Counter:
        return Counter(str(item.get("state")) for item in self.items)

    def count(self, states: Iterable[str]) -> int | None:
        """How many operations are in ``states``. ``None`` when the list could not be read at all."""
        if not self.ok:
            return None
        wanted = set(states)
        return sum(1 for item in self.items if item.get("state") in wanted)

    @property
    def coverage(self) -> str:
        if not self.ok:
            return "not available"
        if self.truncated:
            return f"most recent {len(self.items):,} of {self.total:,}" if self.total else f"most recent {len(self.items):,}"
        return f"all {len(self.items):,}"


@dataclass(frozen=True)
class Series:
    """One labelled series for a chart, plus the honest note about what it covers."""
    labels: tuple[str, ...] = ()
    values: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    note: str = ""

    @property
    def empty(self) -> bool:
        return not self.labels or not any(any(v) for v in self.values.values())


@dataclass(frozen=True)
class Overview:
    health: Result
    ready: Result
    governance: Result
    operations: Operations
    approvals: Result
    ledger: Result
    runs: Result
    loaded_at: str


# ---------------------------------------------------------------------------------------------- loading
def load_operations(client: Any, *, cap: int = MAX_OPERATIONS, state: str | None = None) -> Operations:
    """Read up to ``cap`` operations, newest first, following the API's own paging. One failed page stops the read and is
    reported; partial data is never presented as if it were the whole list."""
    items: list[Mapping[str, Any]] = []
    total: int | None = None
    offset = 0
    while len(items) < cap:
        result = client.operations(state=state, limit=min(PAGE, cap - len(items)), offset=offset)
        if not result.ok:
            return Operations(tuple(items), total, result.problem, truncated=bool(items))
        body = result.data if isinstance(result.data, dict) else {}
        page = [i for i in body.get("items", []) if isinstance(i, dict)]
        total = body.get("total") if isinstance(body.get("total"), int) else total
        items.extend(page)
        offset += len(page)
        if not page or (total is not None and len(items) >= total):
            break
    truncated = bool(total is not None and total > len(items))
    return Operations(tuple(items), total, None, truncated)


def load_overview(client: Any) -> Overview:
    """Everything the Overview needs, read once. Each call is independent: one failure never hides the rest."""
    return Overview(
        health=client.health(), ready=client.ready(), governance=client.governance_status(),
        operations=load_operations(client), approvals=client.approvals(status="pending", limit=PAGE),
        ledger=client.ledger_summary(), runs=client.runs(limit=PAGE),
        loaded_at=_utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"))


# ---------------------------------------------------------------------------------------------- metrics
def run_quality(runs: Result) -> tuple[float | None, int, str]:
    """(success share, runs counted, explanation) from recent simulator pipeline runs. ``None`` when unavailable: the
    platform has no separate data-quality score endpoint, so this states exactly what it measures."""
    if not runs.ok:
        return None, 0, "The simulator run history could not be read."
    rows = runs.data.get("items") if isinstance(runs.data, dict) else runs.data
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return None, 0, "No pipeline runs have been recorded yet."
    good = sum(1 for r in rows if str(r.get("status")) == "success")
    return good / len(rows), len(rows), f"Share of the {len(rows)} most recent simulator pipeline runs that succeeded."


def pending_approvals(approvals: Result) -> int | None:
    if not approvals.ok or not isinstance(approvals.data, dict):
        return None
    total = approvals.data.get("total")
    return total if isinstance(total, int) else None


def ledger_outcome_count(ledger: Result, outcome: str) -> int | None:
    """How many ledger events carry one outcome code (for example ``authorisation_decided``)."""
    if not ledger.ok or not isinstance(ledger.data, dict):
        return None
    outcomes = ledger.data.get("outcomes")
    if not isinstance(outcomes, Mapping):
        return None
    value = outcomes.get(outcome)
    return value if isinstance(value, int) else 0


def lifecycle_counts(operations: Operations) -> list[tuple[str, str, object, str]]:
    return [(name, glyph, operations.count(states), tone) for name, glyph, states, tone in STAGE_STATES]


def execution_outcomes(operations: Operations) -> list[tuple[str, int, str]]:
    """(label, count, tone) for the terminal picture. Only states that actually occur are returned."""
    groups = (("Verified", ("SUCCEEDED",), "success"), ("Uncertain", ("UNCERTAIN",), "warning"),
              ("Failed", ("FAILED",), "danger"), ("Blocked", ("BLOCKED",), "danger"),
              ("Rejected", ("REJECTED",), "neutral"), ("Expired or cancelled", ("EXPIRED", "CANCELLED"), "neutral"))
    out = []
    for label, states, tone in groups:
        count = operations.count(states) or 0
        if count:
            out.append((label, count, tone))
    return out


def decision_trend(operations: Operations, *, days: int = 7, now: datetime | None = None) -> Series:
    """Approved / Denied / Uncertain per day, derived from the state each operation reached."""
    if not operations.ok:
        return Series(note="The operation list could not be read.")
    end = (now or _utcnow()).date()
    labels = [(end - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]
    index = {label: position for position, label in enumerate(labels)}
    buckets = {"Approved": [0] * days, "Denied": [0] * days, "Uncertain": [0] * days}
    for item in operations.items:
        created = parse_time(item.get("created_at"))
        if created is None:
            continue
        slot = index.get(created.date().isoformat())
        if slot is None:
            continue
        state = str(item.get("state"))
        name = ("Approved" if state in DECISION_APPROVED else "Denied" if state in DECISION_DENIED
                else "Uncertain" if state in DECISION_UNCERTAIN else None)
        if name:
            buckets[name][slot] += 1
    return Series(tuple(labels), {k: tuple(v) for k, v in buckets.items()},
                  note=f"Governance decisions over {days} days, from {operations.coverage} operations.")


def agent_activity(operations: Operations, *, hours: int = 24, now: datetime | None = None) -> Series:
    """Proposals per hour split by who proposed. The platform records the requester of every operation, so this is real;
    there is no per-agent telemetry endpoint, which the Overview says in words next to the chart."""
    if not operations.ok:
        return Series(note="The operation list could not be read.")
    end = (now or _utcnow()).replace(minute=0, second=0, microsecond=0)
    slots = [end - timedelta(hours=offset) for offset in range(hours - 1, -1, -1)]
    labels = tuple(s.strftime("%H:%M") for s in slots)
    index = {s.isoformat(): position for position, s in enumerate(slots)}
    buckets = {"Agent proposals": [0] * hours, "Human proposals": [0] * hours}
    for item in operations.items:
        created = parse_time(item.get("created_at"))
        if created is None:
            continue
        slot = index.get(created.replace(minute=0, second=0, microsecond=0).isoformat())
        if slot is None:
            continue
        who = str(item.get("requested_by") or "")
        buckets["Agent proposals" if who.startswith("agent:") else "Human proposals"][slot] += 1
    return Series(labels, {k: tuple(v) for k, v in buckets.items()},
                  note=f"Operations proposed per hour over {hours} hours, from {operations.coverage} operations.")


# ---------------------------------------------------------------------------------------------- health
def platform_health(overview: Overview) -> list[tuple[str, str, str]]:
    """(component, state, detail) for the health panel. ``blocked by design`` is used where a control is deliberately
    switched off pending an owner approval, so a safety boundary is never displayed as a fault."""
    rows: list[tuple[str, str, str]] = []
    health, ready = overview.health, overview.ready
    if health.ok:
        rows.append(("API", "healthy", f"version {health.data.get('version', '-')}" if isinstance(health.data, dict) else "reachable"))
    else:
        rows.append(("API", "unavailable", health.problem.message if health.problem else "unreachable"))
    if ready.ok and isinstance(ready.data, dict):
        checks = ready.data.get("checks", {})
        rows.append(("Authentication", "healthy" if checks.get("authentication") not in (None, "disabled") else "degraded",
                     f"mode {checks.get('authentication', 'unknown')}"))
    elif ready.problem is not None and ready.problem.body:
        checks = ready.problem.body.get("checks", {})
        rows.append(("Authentication", "degraded", f"mode {checks.get('authentication', 'unknown')}"))
    else:
        rows.append(("Authentication", "unavailable", "the readiness endpoint could not be read"))

    gov = overview.governance
    if not gov.ok:
        reason = gov.problem.message if gov.problem else "unavailable"
        for name in ("Governance Gateway", "Execution boundary", "Verification service", "VerbaLedger"):
            rows.append((name, "unavailable", reason))
        return rows
    body = gov.data if isinstance(gov.data, dict) else {}
    rows.append(("Governance Gateway", "healthy", f"policy set {body.get('policy_set_version', '-')}"))
    writer_ready = bool(body.get("writer_ready"))
    writer_reasons = ", ".join(str(r) for r in (body.get("writer_reasons") or [])[:3]) or "no reason reported"
    rows.append(("Execution boundary", "healthy" if writer_ready else "blocked by design",
                 "a writer is approved and ready" if writer_ready else f"real writes disabled: {writer_reasons}"))
    verifier_ready = bool(body.get("verifier_ready"))
    verifier_reasons = ", ".join(str(r) for r in (body.get("verifier_reasons") or [])[:3]) or "no reason reported"
    rows.append(("Verification service", "healthy" if verifier_ready else "blocked by design",
                 "an independent verifier is ready" if verifier_ready else f"real verification disabled: {verifier_reasons}"))
    mode, verified = body.get("mode"), body.get("chain_verified")
    outbox = body.get("outbox") if isinstance(body.get("outbox"), Mapping) else {}
    pending = outbox.get("pending")
    detail = f"{body.get('backend', 'ledger')} · chain {'verified' if verified else 'NOT verified'}"
    if isinstance(pending, int):
        detail += f" · {pending} event(s) pending in the outbox"
    rows.append(("VerbaLedger", "healthy" if (mode == "normal" and verified) else "degraded", detail))
    return rows


def hero_facts(overview: Overview) -> list[tuple[str, bool]]:
    """The three hero statements, each reporting what governance actually says rather than a fixed claim."""
    gov = overview.governance
    if not gov.ok or not isinstance(gov.data, dict):
        return [("Governance status unavailable", False), ("Execution boundary state unknown", False),
                ("Verification state unknown", False)]
    body = gov.data
    ledger_ok = body.get("mode") == "normal" and bool(body.get("chain_verified"))
    return [
        (f"VSL governance active · {body.get('policy_set_version', 'policy set unknown')}", True),
        ("Execution boundary enforced · real writes disabled" if not body.get("writer_ready")
         else "Execution boundary enforced · writer approved", True),
        ("Independent verification ready" if body.get("verifier_ready")
         else "Independent verification blocked pending an approved verifier identity", bool(body.get("verifier_ready"))),
    ] if ledger_ok else [
        (f"VSL governance active · {body.get('policy_set_version', 'policy set unknown')}", True),
        ("Execution boundary enforced · real writes disabled", True),
        (f"VerbaLedger {body.get('mode', 'unknown')} · new authorisations are blocked", False),
    ]


# ---------------------------------------------------------------------------------------------- tables
def recent_operations(operations: Operations, limit: int = 8) -> list[dict[str, Any]]:
    rows = sorted(operations.items, key=lambda i: str(i.get("created_at") or ""), reverse=True)[:limit]
    return [{
        "operation_id": item.get("operation_id"),
        "requested_by": item.get("requested_by"),
        "action_type": item.get("action_type"),
        "environment": (item.get("environment") or {}).get("id"),
        "risk_class": item.get("risk_class"),
        "state": item.get("state"),
        "execution_status": item.get("execution_status"),
        "verification_status": item.get("verification_status"),
        "created_at": item.get("created_at"),
    } for item in rows]


def recent_activity(ledger_events: Result, limit: int = 8) -> list[tuple[str, str, object]]:
    """(headline, tone value, timestamp) from real ledger events, newest first."""
    if not ledger_events.ok or not isinstance(ledger_events.data, dict):
        return []
    out: list[tuple[str, str, object]] = []
    for event in (ledger_events.data.get("items") or [])[:limit]:
        if not isinstance(event, dict):
            continue
        outcome = event.get("outcome") or event.get("entry_type") or "event"
        subject = event.get("decision_id") or event.get("request_id") or event.get("incident_id") or ""
        headline = str(outcome).replace("_", " ")
        if subject:
            headline = f"{headline} · {subject}"
        out.append((headline[:90], str(outcome), event.get("timestamp") or event.get("time")))
    return out


def environments_from(operations: Operations, governance: Result) -> list[dict[str, Any]]:
    """The environments the platform actually knows about: the approved write targets the Gateway reports, plus every
    environment that appears on a real operation. Nothing is invented and nothing here can change a registry entry."""
    rows: dict[str, dict[str, Any]] = {}
    for item in operations.items:
        env = item.get("environment") or {}
        env_id = str(env.get("id") or "")
        if not env_id:
            continue
        row = rows.setdefault(env_id, {"environment_id": env_id, "environment_class": env.get("class"),
                                       "operations": 0, "writable": "no"})
        row["operations"] += 1
        if env.get("class"):
            row["environment_class"] = env.get("class")
    approved = 0
    if governance.ok and isinstance(governance.data, dict):
        approved = governance.data.get("write_targets_approved") or 0
    for row in rows.values():
        row["writable"] = "yes" if (approved and row["environment_class"] == "non_production_approved") else "no"
    return sorted(rows.values(), key=lambda r: str(r["environment_id"]))


def filter_rows(rows: Sequence[Mapping[str, Any]], query: str, keys: Sequence[str]) -> list[Mapping[str, Any]]:
    """Case-insensitive substring search across ``keys``. An empty query returns everything."""
    text = (query or "").strip().lower()
    if not text:
        return list(rows)
    return [r for r in rows if any(text in str(r.get(k, "")).lower() for k in keys)]


def sort_rows(rows: Sequence[Mapping[str, Any]], key: str, descending: bool = True) -> list[Mapping[str, Any]]:
    return sorted(rows, key=lambda r: (r.get(key) is None, str(r.get(key, ""))), reverse=descending)


def paginate(rows: Sequence[Mapping[str, Any]], page: int, size: int) -> tuple[list[Mapping[str, Any]], int]:
    """(rows for the page, number of pages). Page numbers are 1-based and clamped into range."""
    pages = max(1, (len(rows) + size - 1) // size)
    current = min(max(page, 1), pages)
    start = (current - 1) * size
    return list(rows[start:start + size]), pages
