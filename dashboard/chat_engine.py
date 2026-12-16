"""The DataOps Assistant's answer engine (Phase 7.8). Pure: no Streamlit, only the :class:`PlatformClient`.

``answer(client, message)`` routes the message (``chat_router``), calls the real, authenticated, read-only API endpoints
that intent needs, and returns a :class:`Reply`: Markdown text plus structured blocks (tables, key/values, the
eight-stage lifecycle, notices) and a record of every endpoint it called. Nothing here is invented:

* an answer is built only from values the API returned; a failed call becomes an error notice that names the call;
* the only state-changing call is ``start_investigation``, the existing read-only agent, and only for an incident the
  backend itself listed;
* there is no code path that proposes, approves, executes, verifies or writes anything, and an action request is
  refused with the real governed route to follow;
* there is no streaming: the caller shows a loading state while ``answer`` runs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from dashboard import chat_router as r
from dashboard import remediation
from dashboard import platform_data as pd
from dashboard.http_core import Result, Problem

MAX_ROWS = 25
INCIDENT_LIMIT = 100
TERMINAL_INVESTIGATION = ("completed", "failed", "partial", "cancelled", "error", "timed_out")

# The eight states the brief asks the assistant to keep apart.
STAGES = ("Investigation", "Recommendation", "Awaiting authorisation", "Human approval", "Execution", "Executed",
          "Verified", "Failed / uncertain")


@dataclass
class Reply:
    markdown: str = ""
    blocks: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)       # [{"call", "ok", "detail"}]
    intent: str = r.UNKNOWN
    interpretation: str = ""
    go_to: str | None = None                                        # a section key to offer as a button
    error: bool = False
    assistant: dict[str, Any] = field(default_factory=dict)        # Phase 8: how the answer was produced (mode, usage); never data

    def plain_text(self) -> str:
        """The reply as copyable plain text (the Markdown plus each table flattened)."""
        parts = [self.markdown]
        for block in self.blocks:
            if block["type"] == "table":
                keys = [k for k, _ in block["columns"]]
                parts.append(" | ".join(label for _, label in block["columns"]))
                parts.extend(" | ".join(str(row.get(k, "")) for k in keys) for row in block["rows"])
            elif block["type"] == "kv":
                parts.extend(f"{label}: {value}" for label, value in block["pairs"])
            elif block["type"] == "notice":
                parts.append(f"{block['title']}: {block['body']}")
        return "\n".join(p for p in parts if p)


class _Calls:
    def __init__(self) -> None:
        self.log: list[dict[str, Any]] = []

    def __call__(self, label: str, result: Result) -> Result:
        detail = "ok" if result.ok else f"{result.problem.kind}" + (f" (HTTP {result.problem.status})" if result.problem.status else "")
        self.log.append({"call": label, "ok": result.ok, "detail": detail})
        return result


def _items(result: Result) -> list[Mapping[str, Any]]:
    body = result.data
    if isinstance(body, dict):
        body = body.get("items")
    return [i for i in (body or []) if isinstance(i, Mapping)]


def _notice(tone: str, title: str, body: str) -> dict[str, Any]:
    return {"type": "notice", "tone": tone, "title": title, "body": body}


def _table(title: str, columns: Sequence[tuple[str, str]], rows: Sequence[Mapping[str, Any]], note: str = "",
           badge: Sequence[str] = ()) -> dict[str, Any]:
    return {"type": "table", "title": title, "columns": list(columns), "rows": [dict(x) for x in rows][:MAX_ROWS],
            "total": len(rows), "note": note, "badge": list(badge)}


def _kv(title: str, pairs: Sequence[tuple[str, object]]) -> dict[str, Any]:
    return {"type": "kv", "title": title, "pairs": list(pairs)}


def _failure(problem: Problem | None, what: str) -> Reply:
    kind = problem.kind if problem else "unknown"
    text = problem.message if problem else "The call failed."
    hints = {"forbidden": "The token this interface uses does not hold the permission that call needs.",
             "unauthenticated": "No valid platform token is configured.",
             "unavailable": "The backend reports this capability as switched off or not ready.",
             "unreachable": "The API could not be reached.", "timeout": "The API did not answer in time."}
    body = f"{text} {hints.get(kind, '')}".strip()
    return Reply(markdown=f"I could not get {what}.", blocks=[_notice("danger", f"{what[:1].upper()}{what[1:]} unavailable", body)],
                 error=True)


# ------------------------------------------------------------------------------------------------ lifecycle
def lifecycle_for(operation: Mapping[str, Any] | None, *, investigation: str | None = None) -> dict[str, Any]:
    """Which of the eight stages the BACKEND's records place something at. Never inferred from a recommendation:
    "Verified" needs state SUCCEEDED and verification status passed; "Executed" is shown as unverified otherwise."""
    if operation is None:
        if investigation in ("pending", "running"):
            return {"type": "lifecycle", "stage": 0, "label": "Investigation in progress", "tone": "primary",
                    "detail": "The agent has not finished. Nothing has been recommended."}
        return {"type": "lifecycle", "stage": 1, "label": "Investigation recorded; no governed action exists",
                "tone": "info", "detail": "No operation has been proposed from this incident, so nothing awaits approval or execution."}
    state = str(operation.get("state") or "").upper()
    verification = str(operation.get("verification_status") or "").lower()
    table = {
        "PROPOSED": (1, "Recommendation recorded", "info"), "VALIDATING": (2, "Being evaluated by the Gateway", "info"),
        "AUTHORISED": (2, "Authorised by policy; waiting for the Gateway worker", "primary"),
        "PENDING_APPROVAL": (3, "Human approval required", "warning"), "APPROVED": (3, "Approved; waiting to execute", "primary"),
        "EXECUTING": (4, "Execution in progress", "cyan"), "VERIFYING": (5, "Executed; independent verification running", "violet"),
        "BLOCKED": (7, "Blocked by governance; nothing ran", "danger"), "REJECTED": (7, "Rejected by an approver; nothing ran", "neutral"),
        "EXPIRED": (7, "Approval expired; nothing ran", "neutral"), "CANCELLED": (7, "Cancelled before execution", "neutral"),
        "FAILED": (7, "Failed", "danger"), "UNCERTAIN": (7, "UNCERTAIN: the outcome could not be established", "warning"),
    }
    if state == "SUCCEEDED":
        if verification in ("passed", "verified", "ok"):
            return {"type": "lifecycle", "stage": 6, "label": "Verification completed", "tone": "success",
                    "detail": "The backend's independent verifier confirmed the result."}
        return {"type": "lifecycle", "stage": 5, "label": "Executed, but verification is not recorded as passed", "tone": "warning",
                "detail": "This is not shown as solved: the backend has no passing independent verification on record."}
    stage, label, tone = table.get(state, (7, f"Unrecognised backend state “{state or 'unknown'}”", "warning"))
    return {"type": "lifecycle", "stage": stage, "label": label, "tone": tone,
            "detail": str(operation.get("state_reason") or "") or "The backend recorded this state."}


# ------------------------------------------------------------------------------------------------ the engine
RouteFn = Callable[[str, Sequence[str], Sequence[str]], "r.Intent"]


def answer(client: Any, message: str, *, poll_seconds: float = 20.0, poll_interval: float = 1.0,
           sleep: Callable[[float], None] = time.sleep, on_status: Callable[[str], None] | None = None,
           route: RouteFn | None = None, hints: Sequence[str] = ()) -> Reply:
    """``route`` (Phase 8) lets the assistant service choose the intent (hybrid routing); by default the deterministic
    router decides exactly as before. ``hints`` are identifiers carried over from conversation context: they make the
    engine list the backend's operations too, so a carried-over identifier is accepted only if the backend lists it.
    Whatever ``route`` returns, the data is still fetched by the handlers below, never by the router."""
    calls = _Calls()
    status = on_status or (lambda _text: None)
    listed_incidents = calls("GET /incidents", client.incidents(limit=INCIDENT_LIMIT))
    incident_ids = [str(i.get("incident_id")) for i in _items(listed_incidents)] if listed_incidents.ok else []
    operations_listed: list[Mapping[str, Any]] = []
    tokens = [*r._ID.findall(message or ""), *(str(h) for h in hints)]
    if any(t.lower() not in {i.lower() for i in incident_ids} for t in tokens) or not incident_ids:
        ops = calls("GET /operations", client.operations(limit=100))      # an identifier that is not an incident
        operations_listed = _items(ops) if ops.ok else []
    operation_ids = [str(o.get("operation_id")) for o in operations_listed]
    intent = (route(message, incident_ids, operation_ids) if route is not None
              else r.route(message, incidents=incident_ids, operations=operation_ids))
    status(f"Understood as: {intent.note}")
    handler = _HANDLERS.get(intent.kind, _unknown)
    reply = handler(client, intent, calls, incident_listing=listed_incidents, operations=operations_listed,
                    poll=(poll_seconds, poll_interval, sleep, status), message=message, hints=tuple(hints))
    reply.intent, reply.interpretation, reply.tools = intent.kind, intent.note, calls.log
    return reply


def _help(client, intent, calls, **_):
    rows = [{"ask": ask, "endpoint": endpoint, "does": does} for _, ask, endpoint, does in r.CAPABILITIES]
    return Reply(markdown="I answer questions from the platform's real, read-only API, and I can start the existing "
                          "investigation agent. I do not generate answers, run SQL, or execute, approve, propose or verify "
                          "anything. Here is everything I can do:",
                 blocks=[_table("What I can do", (("ask", "Ask"), ("endpoint", "Backend call"), ("does", "What you get")), rows)])


def _unknown(client, intent, calls, **_):
    return Reply(markdown="I did not recognise a question I can answer from the platform's data. Try one of these, or ask "
                          "“what can you do?”.",
                 blocks=[_table("Things I can answer", (("ask", "Ask"), ("endpoint", "Backend call")),
                                [{"ask": ask, "endpoint": ep} for _, ask, ep, _ in r.CAPABILITIES])])


def _pipelines(client, intent, calls, **_):
    res = calls("GET /simulator/pipelines", client.pipelines())
    if not res.ok:
        return _failure(res.problem, "the pipeline list")
    rows = _items(res)
    return Reply(markdown=f"The simulator reports **{len(rows)}** pipeline(s).",
                 blocks=[_table("Pipelines", (("pipeline_id", "Pipeline"), ("description", "Description")), rows)])


def _runs(client, intent, calls, **_):
    status = intent.filters.get("status")
    res = calls("GET /simulator/runs", client.runs(status=status, limit=100))
    if not res.ok:
        return _failure(res.problem, "the run history")
    rows = _items(res)
    share, counted, explanation = pd.run_quality(res)
    if not rows:
        return Reply(markdown="No " + ("failed " if status else "") + "pipeline runs have been recorded.")
    head = f"**{len(rows)}** {'failed ' if status else ''}run(s) returned."
    if share is not None and not status:
        head += f" {share * 100:.1f}% of the {counted} most recent runs succeeded. {explanation}"
    return Reply(markdown=head, blocks=[_table("Pipeline runs", (("run_id", "Run"), ("pipeline_id", "Pipeline"), ("status", "Status"),
                                                                 ("started_at", "Started"), ("error_code", "Error")), rows,
                                               badge=("status",))])


def _quality(client, intent, calls, **_):
    summary = calls("GET /dashboard/summary", client.dashboard_summary())
    runs = calls("GET /simulator/runs", client.runs(limit=100))
    if not summary.ok and not runs.ok:
        return _failure(summary.problem, "the data-quality summary")
    blocks: list[dict[str, Any]] = []
    lines = []
    share, counted, explanation = pd.run_quality(runs)
    if share is not None:
        lines.append(f"**{share * 100:.1f}%** of the {counted} most recent pipeline runs succeeded. {explanation}")
        failed = [x for x in _items(runs) if str(x.get("status")) != "success"]
        if failed:
            blocks.append(_table("Runs that did not succeed", (("run_id", "Run"), ("pipeline_id", "Pipeline"),
                                                                ("status", "Status"), ("error_code", "Error")), failed, badge=("status",)))
    else:
        lines.append(explanation)
    if summary.ok and isinstance(summary.data, dict):
        body = summary.data
        blocks.insert(0, _kv("Backend summary", [("Incidents recorded", body.get("workflow_incident_total")),
                                                  ("Governed recovery available", body.get("recovery_available"))]))
    lines.append("The platform has no single data-quality score endpoint, so I report what it does provide and say what it measures.")
    return Reply(markdown="\n\n".join(lines), blocks=blocks)


def _incidents(client, intent, calls, incident_listing=None, **_):
    res = incident_listing
    if res is None or not res.ok:
        return _failure(res.problem if res is not None else None, "the incident list")
    rows = _items(res)
    if not rows:
        return Reply(markdown="No incidents have been recorded, so there is nothing to investigate yet.")
    note = "To investigate one, ask: “investigate incident <id>”." if rows else ""
    return Reply(markdown=f"**{len(rows)}** incident(s) recorded. {note}",
                 blocks=[_table("Incidents", (("incident_id", "Incident"), ("title", "Title"), ("severity", "Severity"),
                                              ("status", "Status"), ("workflow_status", "Workflow"), ("created_at", "Created")),
                                rows, badge=("severity", "status", "workflow_status"))])


def _incident(client, intent, calls, **_):
    inc = calls(f"GET /incidents/{intent.subject}", client.incident(intent.subject))
    if not inc.ok:
        return _failure(inc.problem, f"incident {intent.subject}")
    st = calls(f"GET /incidents/{intent.subject}/status", client.incident_status(intent.subject))
    body = inc.data if isinstance(inc.data, dict) else {}
    pairs = [("Title", body.get("title")), ("Severity", body.get("severity")), ("Status", body.get("status")),
             ("Workflow", body.get("workflow_status")), ("Created", body.get("created_at"))]
    blocks = [_kv(f"Incident {intent.subject}", pairs)]
    if st.ok and isinstance(st.data, dict):
        blocks.append(_kv("Workflow status", [("Latest investigation", st.data.get("latest_investigation_id")),
                                              ("Latest recovery", st.data.get("latest_recovery_id"))]))
    return Reply(markdown=f"Here is what the backend records for **{intent.subject}**. {str(body.get('description') or '')[:400]}",
                 blocks=blocks)


def _report_blocks(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    root = report.get("likely_root_cause") if isinstance(report.get("likely_root_cause"), Mapping) else {}
    blocks.append(_kv("Conclusion", [("Status", report.get("status")), ("Confidence", report.get("confidence")),
                                     ("Root cause", root.get("status")), ("Mode", report.get("mode")),
                                     ("Tool calls used", report.get("tool_calls_used"))]))
    findings = [{"statement": f.get("statement"), "evidence": ", ".join(str(e) for e in f.get("evidence_ids") or []),
                 "review": "review required" if f.get("review_required") else ""}
                for f in (report.get("observed_findings") or []) if isinstance(f, Mapping)]
    if findings:
        blocks.append(_table("Observed findings", (("statement", "Finding"), ("evidence", "Evidence"), ("review", "")), findings))
    hyp = [{"statement": f.get("statement"), "evidence": ", ".join(str(e) for e in f.get("evidence_ids") or [])}
           for f in (report.get("hypotheses") or []) if isinstance(f, Mapping)]
    if hyp:
        blocks.append(_table("Hypotheses (not established facts)", (("statement", "Hypothesis"), ("evidence", "Evidence")), hyp))
    tools = [{"tool": t.get("tool"), "outcome": t.get("outcome"), "round": t.get("round")}
             for t in (report.get("tools_executed") or []) if isinstance(t, Mapping)]
    if tools:
        blocks.append(_table("Diagnostics the agent ran", (("tool", "Diagnostic"), ("outcome", "Outcome"), ("round", "Round")),
                             tools, badge=("outcome",)))
    evidence = [{"evidence_id": e.get("evidence_id"), "tool": e.get("tool"), "status": e.get("status"),
                 "summary": e.get("summary")} for e in (report.get("evidence") or []) if isinstance(e, Mapping)]
    if evidence:
        blocks.append(_table("Evidence", (("evidence_id", "Id"), ("tool", "Diagnostic"), ("status", "Status"),
                                          ("summary", "Summary")), evidence, badge=("status",)))
    steps = [str(s) for s in (report.get("recommended_next_steps") or [])]
    if steps:
        blocks.append({"type": "steps", "title": "Recommended next steps (recommendations only; none has been executed)", "steps": steps})
    limits = [str(s) for s in (report.get("limitations") or [])]
    if limits:
        blocks.append({"type": "steps", "title": "Limitations the agent recorded", "steps": limits})
    return blocks


def _report(client, intent, calls, **_):
    res = calls(f"GET /incidents/{intent.subject}/report", client.incident_report(intent.subject))
    if not res.ok:
        if res.problem and res.problem.status == 404:
            return Reply(markdown=f"No completed investigation exists for **{intent.subject}** yet. Ask me to investigate it.",
                         blocks=[lifecycle_for(None)])
        return _failure(res.problem, f"the report for {intent.subject}")
    body = res.data if isinstance(res.data, dict) else {}
    report = body.get("report") if isinstance(body.get("report"), Mapping) else {}
    return Reply(markdown=f"**Latest investigation report for {intent.subject}.** {str(body.get('summary') or report.get('summary') or '')}",
                 blocks=[lifecycle_for(None, investigation="completed"), *_report_blocks(report)])


def _investigate(client, intent, calls, poll=(20.0, 1.0, time.sleep, lambda _t: None), **_):
    seconds, interval, sleep, status = poll
    started = calls(f"POST /incidents/{intent.subject}/investigations", client.start_investigation(intent.subject))
    if not started.ok:
        problem = started.problem
        if problem and problem.code == "investigation_token_not_configured":  # fail closed: nothing was sent
            return Reply(markdown="I cannot start that investigation: this interface has no investigation token configured.",
                         blocks=[_notice("warning", "Investigation token not configured",
                                         "Starting an investigation needs its own limited token (PLATFORM_INVESTIGATE_TOKEN). "
                                         "It is not set, so no request was sent and the read-only token was not used instead. "
                                         "Nothing was changed."), lifecycle_for(None, investigation="none")],
                         error=True)
        if problem and problem.status == 403:
            return Reply(markdown="I was not allowed to start that investigation.",
                         blocks=[_notice("warning", "Permission refused by the backend",
                                         "The token this interface uses does not hold investigation:run, so the API refused "
                                         "it. No investigation started. Nothing was changed."), lifecycle_for(None, investigation="none")],
                         error=True)
        if problem and problem.status == 409:
            return Reply(markdown="An investigation is already running for this incident. I have not started a second one.",
                         blocks=[_notice("info", "Already running", problem.message),
                                 lifecycle_for(None, investigation="running")])
        if problem is not None and problem.outcome_unknown:
            return Reply(markdown="The request may or may not have started an investigation.",
                         blocks=[_notice("warning", "Outcome unknown", f"{problem.message} I did not retry it. Check the incident status.")],
                         error=True)
        return _failure(problem, "the investigation")
    row = started.data if isinstance(started.data, dict) else {}
    iid = str(row.get("investigation_id") or "")
    status(f"Investigation {iid} accepted; the agent is running")
    waited, last = 0.0, row
    while waited < seconds and str(last.get("status") or "pending").lower() not in TERMINAL_INVESTIGATION:
        sleep(interval)
        waited += interval
        polled = calls(f"GET /investigations/{iid}", client.investigation(iid))
        if not polled.ok:
            return _failure(polled.problem, f"the status of investigation {iid}")
        last = polled.data if isinstance(polled.data, dict) else {}
        status(f"Investigation {iid}: {last.get('status')}")
    final = str(last.get("status") or "pending").lower()
    if final not in TERMINAL_INVESTIGATION:
        return Reply(markdown=f"Investigation **{iid}** is still running after {int(waited)}s. Ask me for the report of this "
                              "incident in a moment; I will not guess its result.",
                     blocks=[lifecycle_for(None, investigation="running")])
    report = last.get("report") if isinstance(last.get("report"), Mapping) else {}
    return Reply(markdown=f"Investigation **{iid}** finished with status **{final}**. {str(last.get('summary') or '')}",
                 blocks=[lifecycle_for(None, investigation=final), *_report_blocks(report)],
                 error=final in ("failed", "error", "timed_out"))


def _operations(client, intent, calls, **_):
    state = intent.filters.get("state") or None
    res = calls("GET /operations", client.operations(state=state, limit=100))
    if not res.ok:
        return _failure(res.problem, "the operation list")
    rows = [{"operation_id": o.get("operation_id"), "action_type": o.get("action_type"), "risk_class": o.get("risk_class"),
             "state": o.get("state"), "execution_status": o.get("execution_status"),
             "verification_status": o.get("verification_status"), "created_at": o.get("created_at")} for o in _items(res)]
    if not rows:
        return Reply(markdown="No " + (f"{state} " if state else "") + "operations are recorded. Nothing has been proposed that matches.")
    total = res.data.get("total") if isinstance(res.data, dict) else None
    attention = [x for x in rows if str(x["state"]).upper() in ("PENDING_APPROVAL", "BLOCKED", "UNCERTAIN", "FAILED")]
    head = f"**{total if isinstance(total, int) else len(rows)}** operation(s) recorded"
    head += f"; **{len(attention)}** of the {len(rows)} shown need attention." if attention else "."
    return Reply(markdown=head, blocks=[_table("Operations", (("operation_id", "Operation"), ("action_type", "Action"),
                                                             ("risk_class", "Risk"), ("state", "State"), ("execution_status", "Execution"),
                                                             ("verification_status", "Verification"), ("created_at", "Created")),
                                               rows, badge=("risk_class", "state", "execution_status", "verification_status"))],
                 go_to="operations")


def _operation(client, intent, calls, **_):
    res = calls(f"GET /operations/{intent.subject}", client.operation(intent.subject))
    if not res.ok:
        return _failure(res.problem, f"operation {intent.subject}")
    op = res.data if isinstance(res.data, dict) else {}
    env = op.get("environment") or {}
    blocks = [lifecycle_for(op), _kv(f"Operation {intent.subject}", [
        ("State", op.get("state")), ("State reason", op.get("state_reason")), ("Action", op.get("action_type")),
        ("Risk", op.get("risk_class")), ("Policy set", op.get("policy_set_version")),
        ("Environment", env.get("id")), ("Requested by", op.get("requested_by")), ("Approval", op.get("approval_request_id")),
        ("Execution", op.get("execution_status")), ("Verification", op.get("verification_status")),
        ("Uncertain kind", op.get("uncertain_kind"))])]
    ev = calls(f"GET /operations/{intent.subject}/evidence", client.operation_evidence(intent.subject))
    if ev.ok and isinstance(ev.data, dict):
        trail = [t for t in (ev.data.get("trail") or ev.data.get("events") or []) if isinstance(t, Mapping)]
        if trail:
            blocks.append(_table("Ledger evidence", (("entry_id", "Entry"), ("entry_type", "Type"), ("outcome", "Outcome"),
                                                     ("recorded_at", "Recorded")), trail, badge=("outcome",)))
        blocks.append(_kv("Audit status", [("Audit", ev.data.get("audit_status"))]))
    approval = None
    request_id = op.get("approval_request_id")
    fetch = getattr(client, "approval", None)
    if request_id and callable(fetch):
        got = calls(f"GET /approvals/{request_id}", fetch(str(request_id)))
        approval = got.data if got.ok and isinstance(got.data, dict) else None
    blocks.insert(0, remediation.card_from_backend(op, approval))
    go = "approvals" if str(op.get("state")).upper() == "PENDING_APPROVAL" else "operations"
    return Reply(markdown=f"**{intent.subject}** is recorded by the backend as **{op.get('state')}**. This is the authoritative state; "
                          "I do not change it.", blocks=blocks, go_to=go)


def _approvals(client, intent, calls, **_):
    res = calls("GET /approvals?status=pending", client.approvals(status="pending", limit=50))
    if not res.ok:
        return _failure(res.problem, "the approval queue")
    rows = [{"request_id": a.get("request_id"), "kind": a.get("kind"), "status": a.get("status"),
             "requested_by": a.get("requested_by"), "expires_at": a.get("expires_at"), "created_at": a.get("created_at")}
            for a in _items(res)]
    if not rows:
        return Reply(markdown="Nothing is waiting for approval.")
    return Reply(markdown=f"**{len(rows)}** request(s) are waiting for a human decision. Decisions are made only in the "
                          "Approvals section, by an authorised approver; I cannot approve or reject.",
                 blocks=[_table("Pending approvals", (("request_id", "Request"), ("kind", "Kind"), ("status", "Status"),
                                                      ("requested_by", "Requested by"), ("expires_at", "Expires")), rows, badge=("status",))],
                 go_to="approvals")


def _governance(client, intent, calls, **_):
    res = calls("GET /ledger/governance-status", client.governance_status())
    if not res.ok:
        return _failure(res.problem, "governance status")
    b = res.data if isinstance(res.data, dict) else {}
    degraded = b.get("mode") not in (None, "normal")
    pairs = [("Ledger mode", b.get("mode")), ("Chain verified", b.get("chain_verified")), ("Policy set", b.get("policy_set_version")),
             ("Writer ready", b.get("writer_ready")), ("Verifier ready", b.get("verifier_ready")),
             ("Approved write targets", b.get("write_targets_approved")), ("Entries", b.get("entries"))]
    notes = []
    if not b.get("writer_ready"):
        notes.append("The database writer is not ready, so no governed write can execute (blocked by design).")
    if not b.get("verifier_ready"):
        notes.append("The independent verifier is not ready, so nothing can be marked verified.")
    blocks = [_kv("Governance status", pairs)]
    if degraded:
        blocks.insert(0, _notice("warning", "Governance is not in normal mode", str(b.get("reason") or "The backend reports a degraded mode.")))
    return Reply(markdown=" ".join(notes) or "Governance reports normal operation.", blocks=blocks)


def _ledger(client, intent, calls, **_):
    res = calls("GET /ledger/summary", client.ledger_summary())
    if not res.ok:
        return _failure(res.problem, "the ledger summary")
    outcomes = res.data.get("outcomes") if isinstance(res.data, dict) and isinstance(res.data.get("outcomes"), Mapping) else {}
    rows = [{"outcome": k, "events": v} for k, v in sorted(outcomes.items(), key=lambda kv: -kv[1])]
    if not rows:
        return Reply(markdown="The ledger has recorded no outcomes yet.", go_to="audit")
    return Reply(markdown=f"The ledger holds **{sum(outcomes.values())}** event(s) across **{len(rows)}** outcome type(s).",
                 blocks=[_table("Recorded outcomes", (("outcome", "Outcome"), ("events", "Events")), rows, badge=("outcome",))],
                 go_to="audit")


def _environments(client, intent, calls, **_):
    res = calls("GET /databases", client.databases())
    if not res.ok:
        return _failure(res.problem, "the data-source list")
    rows = _items(res)
    cols = [(k, k.replace("_", " ").capitalize()) for k in ("key", "label", "kind", "environment", "status", "read_only") if any(k in x for x in rows)]
    if not rows:
        return Reply(markdown="No data sources are configured.")
    return Reply(markdown=f"**{len(rows)}** read-only data source(s) are configured. I never show credentials.",
                 blocks=[_table("Data sources", cols or (("key", "Key"),), rows)], go_to="environments")


def _tables(client, intent, calls, **_):
    return _environments(client, intent, calls)


def _refuse_sql(client, intent, calls, **_):
    return Reply(markdown="I do not accept, generate or run SQL.", error=True,
                 blocks=[_notice("warning", "No SQL here",
                                 "No API route accepts SQL text, and this assistant has no database access. A database "
                                 "change is a typed, allow-listed operation that the Governance Gateway evaluates and a "
                                 "human approves. I can show recorded operations, table metadata and incident reports.")])


def _refuse_unsafe(client, intent, calls, **_):
    return Reply(markdown="I do not run commands or code, and I do not call web addresses or arbitrary endpoints.", error=True,
                 blocks=[_notice("warning", "Not something I can do",
                                 "This assistant can only read the platform's own approved, read-only information. It has no "
                                 "shell, no code execution and no way to call an address you supply. Nothing was sent or changed.")])


def _clarify(client, intent, calls, **_):
    return Reply(markdown=intent.note or "Which one do you mean?",
                 blocks=[_notice("info", "One detail needed", "I will not guess an identifier. Tell me which one, or ask "
                                 "“what can you do?”. Nothing has been fetched or changed.")])


def _followup_data(client, intent, calls, **_):
    """A question about data already shown. No new retrieval happens here; the assistant service answers it from the stored
    digest of the earlier result (only when the model is available), or says it cannot."""
    return Reply(markdown=intent.note or "")


def _refuse_action(client, intent, calls, message="", hints=(), incident_listing=None, **_):
    """A request to change something. Classified against the registry; at most a DRAFT is prepared, never a submission."""
    classification = remediation.classify(message)
    known = [str(i.get("incident_id")) for i in _items(incident_listing)] if incident_listing is not None and incident_listing.ok else []
    incident = next((x for x in [intent.subject, *hints] if x and str(x) in known), None)
    text = remediation.refusal_text(classification)
    if classification["cls"] == "A":
        return Reply(markdown=text, blocks=[{"type": "steps", "title": "Read-only checks I can run now",
                                              "steps": remediation.class_a_help(incident)}])
    report, finding = None, None
    if classification["cls"] == "C" and incident:
        res = calls(f"GET /incidents/{incident}/report", client.incident_report(incident))
        body = res.data if res.ok and isinstance(res.data, dict) else {}
        report = body.get("report") if isinstance(body.get("report"), Mapping) else None
        lookup = getattr(client, "remediation_findings", None)       # read-only; the backend derives it from stored evidence
        if lookup is not None and report is not None:
            got = calls(f"GET /incidents/{incident}/remediation-findings", lookup(incident))
            finding = remediation.pick_finding((got.data or {}).get("findings") if got.ok and isinstance(got.data, dict) else None, message)
    card = remediation.draft_card(message, classification, incident_id=incident, report=report, finding=finding)
    blocks = [_notice("info", "Not an action I can take",
                      "I cannot execute, approve, reject, propose or verify anything, and a request here never becomes an action. "
                      "Proposals reach the Governance Gateway only through the backend's own flow, where policy evaluation, the "
                      "automated safety checks, a human approval and independent verification apply."), card]
    if classification["cls"] == "C":
        blocks.append({"type": "steps", "title": "What happens next",
                       "steps": ["An authorised person submits this through the governed workflow (the assistant cannot).",
                                 "A different authorised approver decides in Approvals; the decision is bound to the exact parameters.",
                                 "Execution and independent verification are driven by the Governance Gateway, never by the assistant.",
                                 "Ask “status of <operation id>” here to see what the backend records."]})
    return Reply(markdown=text, blocks=blocks, go_to="approvals" if classification["cls"] in ("C", "D") else None)



_HANDLERS: dict[str, Callable[..., Reply]] = {
    r.HELP: _help, r.UNKNOWN: _unknown, r.PIPELINES: _pipelines, r.RUNS: _runs, r.QUALITY: _quality,
    r.INCIDENTS: _incidents, r.INCIDENT: _incident, r.REPORT: _report, r.INVESTIGATE: _investigate,
    r.OPERATIONS: _operations, r.OPERATION: _operation, r.APPROVALS: _approvals, r.GOVERNANCE: _governance,
    r.LEDGER: _ledger, r.ENVIRONMENTS: _environments, r.TABLES: _tables, r.SQL_REQUEST: _refuse_sql,
    r.ACTION_REQUEST: _refuse_action, r.UNSAFE_REQUEST: _refuse_unsafe, r.CLARIFY: _clarify,
    r.FOLLOWUP_DATA: _followup_data,
}
