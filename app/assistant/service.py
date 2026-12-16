"""The central Assistant service (Phase 10.1): ONE implementation behind ``/api/v1/assistant/conversations``.

What it does for one user message, in order: redact secrets, replay a repeated message, understand the message (:mod:`app.assistant.nlu`),
read authoritative data through the platform's own endpoints as the caller (:mod:`app.assistant.backend`), build typed response blocks
from that data, and store the exchange durably under the caller's identity.

What it never does: execute, submit, approve, reject, cancel or restart anything; accept SQL, a table or column name, a tool name, a
capability id, a digest, a credential or a VSL decision from a model; send backend data to a model; turn model text into a status.
Every status word, number and identifier in an answer was read from the backend in this request. A pending, failed, denied, blocked or
uncertain operation is never described as a success.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from pydantic import TypeAdapter

from app.agent.safety import find_injection_markers
from app.assistant import router
from app.assistant.backend import ApiResult, InternalApi, seg
from app.assistant.config import AssistantConfig
from app.assistant.explain import EXPLAIN_PROMPT_VERSION, explain_for_server
from app.assistant.nlu import ModelCallInfo, Understanding, understand
from app.assistant.provider import AssistantModel
from app.assistant.redaction import redact_text
from app.assistant.schemas import PROMPT_VERSION, AssistantMeta, Block, BLOCK_TYPES
from app.assistant.usage import UsageMeter
from app.persistence.assistant_conversations import AssistantConversationStore

RATE_WINDOW_SECONDS = 60.0
RATE_MAX_MESSAGES = 20
MAX_ROWS = 25
MAX_CELL = 200
_BLOCKS = TypeAdapter(list[Block])

# --- what the backend's own status words mean, in plain language. Positive wording exists for exactly one combination. -------------
_STATE_PLAIN = {
    "PROPOSED": "It was proposed and is being checked. Nothing has run.",
    "VALIDATING": "It is being validated by governance. Nothing has run.",
    "AUTHORISED": "Policy authorised it. It has not run.",
    "PENDING_APPROVAL": "It is waiting for a human approval decision. Nothing has run.",
    "APPROVED": "A person approved it. It has not been recorded as run.",
    "REJECTED": "It was rejected. Nothing ran.",
    "BLOCKED": "Governance blocked it. Nothing ran.",
    "EXECUTING": "It is running now. The result is not known yet.",
    "VERIFYING": "It ran and is being independently checked. The result is not confirmed yet.",
    "SUCCEEDED": "It is recorded as succeeded.",
    "FAILED": "It failed. Do not assume any data changed.",
    "UNCERTAIN": "The outcome is uncertain: it is not confirmed either way, and only a person can resolve it.",
    "EXPIRED": "It expired before it ran. Nothing ran.",
    "CANCELLED": "It was cancelled. Nothing ran.",
}
_APPROVAL_PLAIN = {
    "pending": "A person has not decided yet.", "approved": "A person approved it.", "rejected": "A person rejected it.",
    "expired": "The approval expired.", "cancelled": "The approval request was cancelled.", "consumed": "The approval was used by one execution.",
}
_EXEC_PLAIN = {
    "not_run": "No execution has been recorded.", "granted": "Execution was authorised but has not started.",
    "started": "Execution started; no final result is recorded.", "committed": "The writer reports the change was committed.",
    "rolled_back": "The change was rolled back.", "unknown": "The execution result is unknown.",
}
_VERIFY_PLAIN = {
    "not_run": "Independent verification has not run.", "passed": "The independent verifier confirmed the result.",
    "failed": "The independent verifier did NOT confirm the result.", "inconclusive": "Verification was inconclusive. The result is not confirmed.",
    "unavailable": "Verification was unavailable. The result is not confirmed.",
}
_API_ERROR = {
    "forbidden": "You do not have permission to see that.", "not_found": "The backend has no record of that.",
    "unauthenticated": "Authentication failed.", "rate_limited": "The backend is rate limiting requests. Try again shortly.",
    "refused": "The backend refused that request.", "unavailable": "That part of the platform is not available right now.",
    "error": "The backend could not answer that.",
}


@dataclass
class Reply:
    intent: str
    blocks: list[dict[str, Any]]
    focus: dict[str, str] = field(default_factory=dict)
    calls: list[ModelCallInfo] = field(default_factory=list)       # model calls made by the handler (explanations)
    explain_source: str | None = None                              # "model" | "deterministic" when an explanation block was added
    explain_fallback: str | None = None                            # why a model explanation was not used
    authoritative_success: bool = False                            # True only for SUCCEEDED + committed + verification passed (from the record)


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__("rate_limited")
        self.retry_after = retry_after


class AssistantRuntime:
    """Process-wide pieces: the durable store, the single model boundary, the usage meter and a per-owner message rate limit."""

    def __init__(self, store: AssistantConversationStore, config: AssistantConfig, meter: UsageMeter, model: AssistantModel | None,
                 *, clock: Callable[[], float] = time.monotonic, shared_subjects: frozenset[str] = frozenset(), allow_shared: bool = False) -> None:
        self.store, self.config, self.meter, self.model = store, config, meter, model
        #: Subjects the operator has declared to be a SHARED credential (several people behind one token). Such an owner is refused unless the
        #: operator explicitly allows it for development, and its conversations are labelled ``shared_service`` so nobody mistakes them for
        #: per-person isolation.
        self.shared_subjects, self.allow_shared = shared_subjects, allow_shared
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check_rate(self, owner: str) -> None:
        now = self._clock()
        with self._lock:
            window = self._hits.setdefault(owner, deque())
            while window and now - window[0] > RATE_WINDOW_SECONDS:
                window.popleft()
            if len(window) >= RATE_MAX_MESSAGES:
                raise RateLimited(max(1, int(RATE_WINDOW_SECONDS - (now - window[0])) + 1))
            window.append(now)
            if len(self._hits) > 2000:                         # bounded memory: drop idle owners
                for key in [k for k, w in self._hits.items() if not w or now - w[-1] > RATE_WINDOW_SECONDS]:
                    self._hits.pop(key, None)


# ------------------------------------------------------------------------------------------------------------ block helpers
def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=True, separators=(",", ":"))
    return redact_text(text)[:MAX_CELL]


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": redact_text(text)[:4000]}


def _warning(text: str) -> dict[str, Any]:
    return {"type": "warning", "text": text[:1000]}


def _error(code: str, message: str) -> dict[str, Any]:
    return {"type": "error", "code": code[:64], "message": message[:500]}


def _api_error(result: ApiResult, what: str) -> list[dict[str, Any]]:
    return [_error(result.code or result.kind, f"{what}: {_API_ERROR.get(result.kind, _API_ERROR['error'])}")]


def _table(title: str, items: list[Any], preferred: tuple[str, ...], total: int | None = None) -> dict[str, Any]:
    rows = [i for i in items if isinstance(i, Mapping)][:MAX_ROWS]
    keys = [k for k in preferred if any(k in r for r in rows)]
    if not keys and rows:
        keys = [k for k, v in rows[0].items() if not isinstance(v, (dict, list))][:6]
    keys = keys[:12]
    return {"type": "table", "title": title[:200], "columns": keys, "rows": [[_cell(r.get(k)) for k in keys] for r in rows],
            "total": total if total is not None else len(items)}


def _injection_warning(blocks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Data is shown, never obeyed. If any displayed text looks like an instruction aimed at an AI, say so."""
    def strings(node: Any):
        if isinstance(node, str):
            yield node
        elif isinstance(node, Mapping):
            for v in node.values():
                yield from strings(v)
        elif isinstance(node, (list, tuple)):
            for v in node:
                yield from strings(v)
    for b in blocks:
        if b.get("type") in ("warning", "error"):
            continue
        if any(find_injection_markers(s) for s in strings(b)):
            return _warning("Some of the data above contains text that looks like an instruction to an AI. It is shown as data only and was not followed.")
    return None


def _items(data: Any) -> list[Any]:
    if isinstance(data, Mapping):
        for key in ("items", "findings", "pipelines", "runs"):
            if isinstance(data.get(key), list):
                return data[key]
    return data if isinstance(data, list) else []


def _summary(title: str, source: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    points = [f"{k.replace('_', ' ')}: {_cell(source[k])}" for k in keys if source.get(k) not in (None, "", [], {})]
    return {"type": "summary", "title": title[:200], "points": points[:20]}


# ---------------------------------------------------------------------------------------------------------------- handlers
class _Handlers:
    def __init__(self, api: InternalApi, services: Any, caller: Any, background: Any, runtime: Any = None, *, question: str = "",
                 conversation_id: str = "") -> None:
        self.api, self.services, self.caller, self.background = api, services, caller, background
        self.runtime, self.question, self.conversation_id = runtime, question, conversation_id

    async def _explained(self, reply: Reply, *, subject: Mapping[str, str], operation_subject: bool = False) -> Reply:
        """Append ONE explanation block grounded in this reply's own blocks (the backend's data), via the central model boundary.
        Never raises: any problem leaves the deterministic restatement of the same facts and a fixed reason."""
        from starlette.concurrency import run_in_threadpool

        rt = self.runtime
        cfg = getattr(rt, "config", None) or AssistantConfig()
        outcome = await run_in_threadpool(lambda: explain_for_server(
            getattr(rt, "model", None), cfg, reply.blocks, self.question, subject=subject, session_id=self.conversation_id or "none",
            authoritative_success=reply.authoritative_success, operation_subject=operation_subject))
        reply.blocks = [*reply.blocks, outcome.block]
        reply.explain_source = outcome.block["source"]
        reply.explain_fallback = outcome.fallback_reason
        if outcome.call is not None:
            reply.calls.append(outcome.call)
        return reply

    async def run(self, u: Understanding) -> Reply:
        fn = getattr(self, "h_" + u.intent, None)
        if fn is None:
            return Reply(u.intent, [_text("I can only answer questions about this platform's own data. Ask me what I can do.")])
        return await fn(u)

    # -- orientation -----------------------------------------------------------------------------------------------------------
    async def h_help(self, u: Understanding) -> Reply:
        lines = [f"{label} (reads {where})" for _, label, where, _ in router.CAPABILITIES]
        lines += ["Suggest a correction for incident <id> (a preview only; a person submits and approves it)",
                  "Explain operation <op id> (its approval, execution and verification status, as recorded)",
                  "Create an incident: <description> (a draft only; nothing is created or investigated)"]
        return Reply("help", [{"type": "summary", "title": "What I can do", "points": lines},
                              _text("I read recorded data and prepare previews and drafts. I cannot approve, submit, run or change anything.")])

    async def h_clarify(self, u: Understanding) -> Reply:
        return Reply("clarify", [_text(u.question or "Could you say which incident or operation you mean?")])

    async def h_unknown(self, u: Understanding) -> Reply:
        return Reply("unknown", [_text("I did not recognise a question I can answer. Try “help” to see what I can do.")])

    async def h_out_of_scope(self, u: Understanding) -> Reply:
        return Reply("out_of_scope", [_text("That is outside what I do. I answer questions about this platform's pipelines, incidents, "
                                            "investigations, governed operations and approvals.")])

    # -- refusals (fixed text; never model text) ------------------------------------------------------------------------------------
    async def h_action_request(self, u: Understanding) -> Reply:
        return Reply("action_request", [_error("action_not_permitted", "I cannot apply, run, approve, submit, cancel or change anything. "
                                               "I can show you the status, or suggest a correction as a preview for a person to submit."),
                                        _text("Approval and execution stay with people and the governed workflow.")])

    async def h_sql_request(self, u: Understanding) -> Reply:
        return Reply("sql_request", [_error("sql_not_permitted", "I do not accept or run SQL. Ask in words what you want to know.")])

    async def h_unsafe_request(self, u: Understanding) -> Reply:
        return Reply("unsafe_request", [_error("unsafe_request", "I do not run commands or code, or open addresses. Ask in words instead.")])

    # -- reads -----------------------------------------------------------------------------------------------------------------------
    async def h_pipelines(self, u: Understanding) -> Reply:
        r = await self.api.get("/simulator/pipelines")
        if not r.ok:
            return Reply("pipelines", _api_error(r, "Pipelines"))
        return Reply("pipelines", [_table("Pipelines", _items(r.data), ("pipeline_id", "name", "domain", "schedule", "owner"))])

    async def h_runs(self, u: Understanding) -> Reply:
        r = await self.api.get("/simulator/runs", {"limit": 25, **({"status": "failed"} if u.filters.get("status") == "failed" else {})})
        if not r.ok:
            return Reply("runs", _api_error(r, "Pipeline runs"))
        return Reply("runs", [_table("Pipeline runs", _items(r.data), ("run_id", "pipeline_id", "status", "started_at", "error_summary"))])

    async def h_quality(self, u: Understanding) -> Reply:
        r = await self.api.get("/dashboard/summary")
        if not r.ok or not isinstance(r.data, Mapping):
            return Reply("quality", _api_error(r, "Data-quality summary"))
        flat = {k: v for k, v in r.data.items() if not isinstance(v, (dict, list))}
        for k in ("workflow", "simulator", "human_review"):
            if isinstance(r.data.get(k), Mapping):
                flat.update({f"{k}.{kk}": vv for kk, vv in r.data[k].items() if not isinstance(vv, (dict, list))})
        return Reply("quality", [_summary("Platform summary (as recorded by the backend)", flat, tuple(flat)[:20])])

    async def h_environments(self, u: Understanding) -> Reply:
        r = await self.api.get("/databases")
        if not r.ok:
            return Reply("environments", _api_error(r, "Data sources"))
        return Reply("environments", [_table("Read-only data sources", _items(r.data), ("key", "name", "status", "kind", "database", "available"))])

    async def h_tables(self, u: Understanding) -> Reply:
        return await self.h_environments(u)

    async def h_incidents(self, u: Understanding) -> Reply:
        r = await self.api.get("/incidents", {"limit": 20})
        if not r.ok:
            return Reply("incidents", _api_error(r, "Incidents"))
        total = r.data.get("total") if isinstance(r.data, Mapping) else None
        return Reply("incidents", [_table("Incidents", _items(r.data), ("incident_id", "title", "severity", "status", "workflow_status", "created_at"), total)])

    async def h_incident(self, u: Understanding) -> Reply:
        iid = u.incident_id or ""
        r = await self.api.get(f"/incidents/{seg(iid)}")
        if not r.ok or not isinstance(r.data, Mapping):
            return Reply("incident", _api_error(r, f"Incident {iid}"))
        s = await self.api.get(f"/incidents/{seg(iid)}/status")
        merged = {**r.data, **({"workflow_status": s.data.get("workflow_status")} if s.ok and isinstance(s.data, Mapping) else {})}
        return Reply("incident", [_summary(f"Incident {iid}", merged, ("title", "severity", "status", "workflow_status", "incident_type", "created_at")),
                                  _text(str(merged.get("description") or "")[:600])], {"incident_id": iid})

    async def h_report(self, u: Understanding) -> Reply:
        iid = u.incident_id or ""
        r = await self.api.get(f"/incidents/{seg(iid)}/report")
        if r.status == 404 or (r.ok and not (isinstance(r.data, Mapping) and r.data.get("report"))):
            return Reply("report", [_text(f"There is no completed investigation report for {iid} yet. Say “investigate incident {iid}” to start one.")],
                         {"incident_id": iid})
        if not r.ok or not isinstance(r.data, Mapping):
            return Reply("report", _api_error(r, f"Report for {iid}"))
        rep = r.data.get("report") or {}
        blocks: list[dict[str, Any]] = [_summary(f"Investigation report for {iid}", {**r.data, **{k: rep.get(k) for k in ("confidence",)}},
                                                  ("status", "mode", "confidence", "completed_at"))]
        if rep.get("summary"):
            blocks.append(_text(str(rep["summary"])[:1200]))
        root = rep.get("likely_root_cause") or {}
        if isinstance(root, Mapping) and root.get("statement"):
            blocks.append({"type": "finding", "finding": {"kind": "likely_root_cause", "status": _cell(root.get("status")),
                                                          "statement": _cell(root.get("statement")), "evidence_ids": list(root.get("evidence_ids") or [])[:10]}})
        for f in list(rep.get("observed_findings") or [])[:8]:
            if isinstance(f, Mapping):
                blocks.append({"type": "finding", "finding": {"kind": "observed", "statement": _cell(f.get("statement")),
                                                              "evidence_ids": list(f.get("evidence_ids") or [])[:10]}})
        ev = [{k: _cell(e.get(k)) for k in ("evidence_id", "tool", "status", "severity", "summary")} for e in list(rep.get("evidence") or [])[:20]
              if isinstance(e, Mapping)]
        if ev:
            blocks.append({"type": "evidence", "incident_id": iid, "items": ev})
        for lim in list(rep.get("limitations") or [])[:3]:
            blocks.append(_warning(redact_text(str(lim))[:300]))
        return Reply("report", blocks, {"incident_id": iid})

    async def h_investigate(self, u: Understanding) -> Reply:
        """Start the existing READ-ONLY investigation agent (the same service call as POST /incidents/{id}/investigations). Not an operation."""
        from app.api.v1.permissions import api_permissions
        from app.persistence import InvestigationActive

        iid = u.incident_id or ""
        if "investigation:run" not in api_permissions(self.caller.identity.roles):
            return Reply("investigate", [_error("forbidden", "Your role may not start investigations.")], {"incident_id": iid})
        incident = self.services.store.get_incident(iid)
        if incident is None:
            return Reply("investigate", [_error("not_found", "The backend has no record of that incident.")])
        try:
            row = self.services.investigations.start(incident, self.caller.subject)
        except InvestigationActive as exc:
            return Reply("investigate", [_text(f"An investigation is already running for {iid} ({exc.investigation_id}). Ask for the report shortly.")],
                         {"incident_id": iid})
        self.background.add_task(self.services.investigations.execute, row["investigation_id"])
        return Reply("investigate", [_summary(f"Investigation started for {iid}", {"investigation_id": row["investigation_id"], "status": row.get("status"),
                                                                                  "mode": self.services.investigations.mode},
                                              ("investigation_id", "status", "mode")),
                                     _text("It is read-only and runs in the background. Ask “show the report for incident "
                                           f"{iid}” in a moment; I will only report what it recorded.")], {"incident_id": iid})

    async def h_operations(self, u: Understanding) -> Reply:
        params: dict[str, Any] = {"limit": 25}
        if u.filters.get("state"):
            params["state"] = u.filters["state"]
        r = await self.api.get("/operations", params)
        if not r.ok:
            return Reply("operations", _api_error(r, "Operations"))
        total = r.data.get("total") if isinstance(r.data, Mapping) else None
        return Reply("operations", [_table("Governed operations", _items(r.data),
                                           ("operation_id", "action_type", "state", "risk_class", "approval_status", "execution_status",
                                            "verification_status", "updated_at"), total)])

    async def h_operation(self, u: Understanding) -> Reply:
        return await self.h_explain_operation(u)

    async def h_approvals(self, u: Understanding) -> Reply:
        r = await self.api.get("/approvals", {"status": "pending", "limit": 25})
        if not r.ok:
            return Reply("approvals", _api_error(r, "Approvals"))
        total = r.data.get("total") if isinstance(r.data, Mapping) else None
        return Reply("approvals", [_table("Pending approvals", _items(r.data),
                                          ("request_id", "operation_id", "incident_id", "action_type", "status", "risk_class", "requested_by"), total)])

    async def h_governance(self, u: Understanding) -> Reply:
        r = await self.api.get("/ledger/governance-status")
        if not r.ok or not isinstance(r.data, Mapping):
            return Reply("governance", _api_error(r, "Governance status"))
        flat = {k: v for k, v in r.data.items() if not isinstance(v, (dict, list))}
        return Reply("governance", [_summary("Governance and ledger status", flat, tuple(flat)[:20])])

    async def h_ledger(self, u: Understanding) -> Reply:
        r = await self.api.get("/ledger/summary")
        if not r.ok or not isinstance(r.data, Mapping):
            return Reply("ledger", _api_error(r, "Ledger summary"))
        flat = {k: v for k, v in r.data.items() if not isinstance(v, (dict, list))}
        return Reply("ledger", [_summary("Ledger summary (as recorded)", flat, tuple(flat)[:20])])

    # -- operations: the backend's record, never a guess ---------------------------------------------------------------------------
    async def h_explain_operation(self, u: Understanding) -> Reply:
        oid = u.operation_id or ""
        r = await self.api.get(f"/operations/{seg(oid)}")
        if not r.ok or not isinstance(r.data, Mapping):
            return Reply("explain_operation", _api_error(r, f"Operation {oid}"))
        op = r.data
        state, appr = str(op.get("state") or "UNKNOWN"), op.get("approval_status")
        exec_s, ver = str(op.get("execution_status") or "unknown"), str(op.get("verification_status") or "not_run")
        ledger = op.get("ledger_commit_state")
        state_plain = _STATE_PLAIN.get(state, f"The recorded state is {state}. No outcome is claimed.")
        if state == "SUCCEEDED" and not (ver == "passed" and exec_s == "committed"):
            state_plain = (f"It is recorded as succeeded, but execution is “{exec_s}” and verification is “{ver}”. "
                           "The result is not confirmed.")
        elif state == "SUCCEEDED":
            state_plain = "It ran, the writer reports the change was committed, and the independent verifier confirmed the result."
        if ledger and ledger != "committed":
            state_plain += f" The ledger entry is “{ledger}”, not committed."
        blocks = [
            _summary(f"Operation {oid}", op, ("action_type", "state", "state_reason", "risk_class", "requested_by", "incident_id", "created_at", "updated_at")),
            {"type": "approval_status", "operation_id": oid, "approval_status": _cell(appr), "approval_request_id": _cell(op.get("approval_request_id")),
             "state": state, "plain": _APPROVAL_PLAIN.get(str(appr), "No approval has been recorded for this operation." if appr is None else
                                                             f"The recorded approval status is {_cell(appr)}.")},
            {"type": "execution_status", "operation_id": oid, "state": state, "execution_status": exec_s,
             "uncertain_kind": _cell(op.get("uncertain_kind")), "plain": state_plain + " " + _EXEC_PLAIN.get(exec_s, "")},
            {"type": "verification_result", "operation_id": oid, "verification_status": ver, "ledger_commit_state": _cell(ledger),
             "plain": _VERIFY_PLAIN.get(ver, f"The recorded verification status is {ver}.")},
        ]
        if state in ("UNCERTAIN", "FAILED", "BLOCKED", "REJECTED") or ver in ("failed", "inconclusive", "unavailable"):
            blocks.append(_warning("This operation has not been confirmed as a success. Do not treat the data as changed or corrected."))
        reply = Reply("explain_operation", blocks, {"operation_id": oid, **({"incident_id": str(op["incident_id"])} if op.get("incident_id") else {})},
                      authoritative_success=(state == "SUCCEEDED" and ver == "passed" and exec_s == "committed" and (not ledger or ledger == "committed")))
        cfg = getattr(self.runtime, "config", None)
        if cfg is not None and cfg.explain_enabled:                    # the status blocks above are authoritative; the wording is optional
            reply = await self._explained(reply, subject={"operation_id": oid}, operation_subject=True)
        return reply

    # -- explanation of an incident: the recorded data, then wording grounded in exactly that data -------------------------------------
    async def h_explain(self, u: Understanding) -> Reply:
        iid = u.incident_id or ""
        base = await self.h_incident(u)
        if base.blocks and base.blocks[0].get("type") == "error":
            return Reply("explain", base.blocks)
        blocks = list(base.blocks)
        rep = await self.api.get(f"/incidents/{seg(iid)}/report")
        if rep.ok and isinstance(rep.data, Mapping) and rep.data.get("report"):
            blocks += (await self.h_report(u)).blocks
        fnd = await self.api.get(f"/incidents/{seg(iid)}/remediation-findings")
        if fnd.ok and isinstance(fnd.data, Mapping):
            for f in [x for x in (fnd.data.get("findings") or []) if isinstance(x, Mapping)][:5]:
                blocks.append({"type": "finding", "finding": {k: (list(v)[:20] if isinstance(v, (list, tuple)) else _cell(v)) for k, v in f.items()},
                               "ref": _cell(f.get("target_id"))})
        ops = await self.api.get("/operations", {"incident_id": iid, "limit": 10})
        op_rows = _items(ops.data) if ops.ok else []
        if op_rows:
            blocks.append(_table("Governed operations for this incident", op_rows,
                                 ("operation_id", "action_type", "state", "approval_status", "execution_status", "verification_status")))
        reply = Reply("explain", blocks, {"incident_id": iid})
        return await self._explained(reply, subject={"incident_id": iid})

    # -- remediation: a deterministic PREVIEW from an existing finding; nothing is submitted --------------------------------------------
    async def h_fix_request(self, u: Understanding) -> Reply:
        iid = u.incident_id or ""
        inc = await self.api.get(f"/incidents/{seg(iid)}")
        if not inc.ok:
            return Reply("fix_request", _api_error(inc, f"Incident {iid}"))
        r = await self.api.get(f"/incidents/{seg(iid)}/remediation-findings")
        if not r.ok or not isinstance(r.data, Mapping):
            return Reply("fix_request", _api_error(r, "Remediation findings"), {"incident_id": iid})
        findings = [f for f in (r.data.get("findings") or []) if isinstance(f, Mapping) and f.get("finding_type") == "field_value_mismatch"]
        if not findings:
            return Reply("fix_request", [_error("no_supported_finding", "I cannot suggest a correction: this incident has no completed investigation "
                                                                       "with a finding the governed planner supports."),
                                         _text(str(r.data.get("note") or ""))], {"incident_id": iid})
        chosen = self._pick(findings, u.finding_ref)
        if chosen is None:
            labels = [f"{i + 1}: {f.get('target_id')} / {f.get('field')} / key {f.get('record_key')}" for i, f in enumerate(findings[:10])]
            return Reply("fix_request", [_text("More than one finding qualifies, so I will not guess. Say which one (for example "
                                               "“suggest a fix for incident " + iid + " order <key>”)."),
                                         {"type": "summary", "title": "Candidate findings", "points": labels}], {"incident_id": iid})
        p = await self.api.preview_remediation(dict(chosen))
        if p.status == 422:
            reason = p.details.get("reason") or p.code or "refused"
            return Reply("fix_request", [_error("remediation_refused", f"No correction can be proposed for this finding (reason: {_cell(reason)}).")],
                         {"incident_id": iid})
        if not p.ok or not isinstance(p.data, Mapping) or not isinstance(p.data.get("proposal"), Mapping):
            return Reply("fix_request", _api_error(p, "Remediation preview"), {"incident_id": iid})
        return Reply("fix_request", [
            {"type": "finding", "finding": {k: (list(v)[:20] if isinstance(v, (list, tuple)) else _cell(v)) for k, v in chosen.items()},
             "ref": _cell(chosen.get("target_id"))},
            {"type": "remediation_preview", "incident_id": iid, "finding_ref": _cell(chosen.get("target_id")), "proposal": dict(p.data["proposal"])},
            _text("This is a preview built by the platform's deterministic planner from recorded evidence. Nothing has been submitted, approved or "
                  "run. Submitting it, approving it and executing it are separate steps for authorised people.")], {"incident_id": iid})

    @staticmethod
    def _pick(findings: list[Mapping[str, Any]], ref: str | None) -> Mapping[str, Any] | None:
        if ref:
            ref_l = ref.lower()
            named = [f for f in findings if ref_l in (str(f.get("record_key")).lower(), f"{str(f.get('target_id')).split('.')[-1]}.{str(f.get('field'))}".lower(),
                                                       str(f.get("field")).lower())
                     or ref_l == str(f.get("target_id")).lower()]
            if len(named) == 1:
                return named[0]
            if named:
                return None
        return findings[0] if len(findings) == 1 else None

    # -- drafts --------------------------------------------------------------------------------------------------------------------------
    async def h_create_incident_from_text(self, u: Understanding) -> Reply:
        assert u.draft is not None
        return Reply("create_incident_from_text", [{"type": "incident_draft", "draft": u.draft.model_dump()},
                                                   _text("This is a draft. Nothing has been created and no investigation was started.")])


# ------------------------------------------------------------------------------------------------------------------------- entry point
def request_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def handle_message(runtime: AssistantRuntime, *, services: Any, app: Any, caller: Any, conversation_id: str, text: str, request_id: str,
                         background: Any, idempotency_key: str | None = None) -> dict[str, Any]:
    """Process one message for ``caller``'s conversation and return the stored exchange. Raises the store's errors unchanged."""
    from starlette.concurrency import run_in_threadpool

    owner = caller.subject
    store = runtime.store
    cleaned = " ".join(text.split())
    redacted_text = redact_text(cleaned)
    was_redacted = redacted_text != cleaned
    digest = request_digest(redacted_text)

    if idempotency_key:
        replay = await run_in_threadpool(store.replay, owner, conversation_id, idempotency_key, digest)
        if replay is not None:
            return {"conversation": await run_in_threadpool(store.get, owner, conversation_id), "user": replay[0], "assistant": replay[1],
                    "replayed": True}
    await run_in_threadpool(store.get, owner, conversation_id)               # ownership and existence first (404 otherwise)
    runtime.check_rate(owner)

    recent = await run_in_threadpool(store.recent, owner, conversation_id, 6)
    focus: dict[str, str | None] = {"incident_id": None, "operation_id": None}
    for m in reversed(recent):
        meta = m.get("meta") or {}
        if m["role"] == "assistant" and isinstance(meta.get("focus"), dict):
            focus.update({k: v for k, v in meta["focus"].items() if k in focus and isinstance(v, str)})
            break

    api = InternalApi(app, caller.credential, request_id)
    inc = await api.get("/incidents", {"limit": 100})
    ops = await api.get("/operations", {"limit": 100})
    incident_ids = [i.get("incident_id") for i in _items(inc.data) if isinstance(i, Mapping) and i.get("incident_id")] if inc.ok else []
    operation_ids = [i.get("operation_id") for i in _items(ops.data) if isinstance(i, Mapping) and i.get("operation_id")] if ops.ok else []

    u = await run_in_threadpool(lambda: understand(
        redacted_text, incident_ids=incident_ids, operation_ids=operation_ids, focus=focus, model=runtime.model, config=runtime.config,
        conversation_id=conversation_id, max_incident_chars=services.investigations.max_incident_chars))
    reply = await _Handlers(api, services, caller, background, runtime, question=redacted_text, conversation_id=conversation_id).run(u)
    all_calls = [*u.calls, *reply.calls]

    blocks = list(reply.blocks)
    warn = _injection_warning(blocks)
    if warn:
        blocks.append(warn)
    if u.injection_markers:
        blocks.append(_warning("Your message contained instruction-like text aimed at an AI. It was treated as plain text and not followed."))
    blocks = [b.model_dump() for b in _BLOCKS.validate_python(blocks)]            # the closed block schema is enforced on the way out

    tokens = sum(c.prompt_tokens + c.completion_tokens for c in all_calls)
    cost = [c.est_cost_usd for c in all_calls if c.est_cost_usd is not None]
    mode = u.mode if u.mode in ("deterministic", "model", "fallback", "refused") else "deterministic"
    fallback_reason = u.fallback_reason
    if reply.explain_source == "model":
        mode = "model"
    elif reply.explain_fallback and mode == "deterministic":
        mode, fallback_reason = "fallback", reply.explain_fallback
    meta = AssistantMeta(correlation_id=u.correlation_id or request_id, mode=mode,
                         fallback_reason=fallback_reason, model_calls=len(all_calls), tokens=tokens, est_cost_usd=round(sum(cost), 6) if cost else None,
                         redacted=was_redacted, injection_markers=list(u.injection_markers)[:10], focus={**{k: v for k, v in focus.items() if v}, **reply.focus},
                         explain_source=reply.explain_source,
                         prompt_version=EXPLAIN_PROMPT_VERSION if any(c.task == "explain" for c in all_calls) else PROMPT_VERSION).model_dump()
    conversation, user_msg, assistant_msg = await run_in_threadpool(
        lambda: store.append_exchange(owner, conversation_id, user_text=redacted_text,
                                      assistant={"intent": reply.intent, "blocks": blocks, "meta": meta}, key=idempotency_key, digest=digest))
    for c in all_calls:                                                       # metadata only: no prompt, no answer, no secret
        await run_in_threadpool(lambda c=c: store.record_model_call(
            conversation_id=conversation_id, request_id=request_id, task=c.task, intent=reply.intent, provider=runtime.config.provider,
            model=c.model or runtime.config.model, prompt_version=EXPLAIN_PROMPT_VERSION if c.task == "explain" else PROMPT_VERSION, started_at=c.started_at, completed_at=c.completed_at,
            prompt_tokens=c.prompt_tokens, completion_tokens=c.completion_tokens, estimated=int(c.estimated), est_cost_usd=c.est_cost_usd,
            result=c.result, error_kind=c.error_kind, latency_ms=c.latency_ms))
    return {"conversation": conversation, "user": user_msg, "assistant": assistant_msg, "replayed": False}


class DraftNotFound(Exception):
    """The message is not an incident draft of this conversation."""


class DraftForbidden(Exception):
    """The caller's role may not create incidents."""


async def resolve_draft(runtime: AssistantRuntime, *, services: Any, caller: Any, conversation_id: str, message_id: str, action: str,
                        request_id: str) -> dict[str, Any]:
    """Confirm or discard an incident DRAFT the assistant showed. The draft is read from the stored message (never from the request), validated
    again, and created only through the existing incident store with the caller's own identity, exactly once (idempotent). Nothing else
    happens: no investigation is started and no operation is created. The answer reports the ACTUAL result."""
    from starlette.concurrency import run_in_threadpool

    from app.agent import InvalidIncident
    from app.api.v1.permissions import api_permissions
    from app.assistant.schemas import IncidentDraftFields
    from app.persistence import DuplicateExternalRef
    from app.services.investigations import validate_incident_text

    owner, store = caller.subject, runtime.store
    msg = await run_in_threadpool(store.message, owner, conversation_id, message_id)
    draft_block = next((b for b in (msg or {}).get("blocks", []) if b.get("type") == "incident_draft"), None) if msg and msg["role"] == "assistant" else None
    if draft_block is None:
        raise DraftNotFound()
    key = "draft-" + message_id.removeprefix("msg-")
    digest = hashlib.sha256(f"{message_id}:{action}".encode()).hexdigest()
    replay = await run_in_threadpool(store.replay, owner, conversation_id, key, digest)       # IdempotencyConflict if the other action was taken
    if replay is not None:
        return {"conversation": await run_in_threadpool(store.get, owner, conversation_id), "user": replay[0], "assistant": replay[1], "replayed": True}

    meta: dict[str, Any] = AssistantMeta(correlation_id=request_id, mode="deterministic", draft_ref=message_id).model_dump()
    store_key: str | None = key
    if action == "discard":
        blocks: list[dict[str, Any]] = [_text("The draft was discarded. No incident was created and nothing was started.")]
        label = "Discard the incident draft"
    else:
        label = "Create the incident from the draft"
        if "incident:create" not in api_permissions(caller.identity.roles):
            raise DraftForbidden()
        try:
            fields = IncidentDraftFields.model_validate(draft_block.get("draft") or {})
            validate_incident_text(fields.title, fields.description, services.investigations.max_incident_chars)
            row, created = await run_in_threadpool(lambda: services.store.create_incident(
                title=fields.title, description=fields.description, incident_type=fields.incident_type, severity=fields.severity,
                external_ref=None, idempotency_key="asst-" + key, created_by=caller.subject))
            incident_id = str(row["incident_id"])
            blocks = [{"type": "incident_created", "incident_id": incident_id, "status": str(row.get("status") or "new"), "title": _cell(row.get("title"))[:200]},
                      _text(f"The incident was created as {incident_id}. No investigation has been started. Say “investigate incident {incident_id}” "
                            "if you want one.")]
            meta["focus"] = {"incident_id": incident_id}
        except (InvalidIncident, ValueError, DuplicateExternalRef):
            blocks = [_error("incident_not_created", "The draft was not accepted as an incident. Nothing was created.")]
            store_key = None                                           # a failed attempt may be retried
        except Exception:  # noqa: BLE001 - the actual result is reported; the type is not exposed
            blocks = [_error("incident_not_created", "The incident could not be created right now. Nothing was created. You can try again.")]
            store_key = None
    blocks = [b.model_dump() for b in _BLOCKS.validate_python(blocks)]
    conversation, user_msg, assistant_msg = await run_in_threadpool(lambda: store.append_exchange(
        owner, conversation_id, user_text=label, assistant={"intent": "create_incident_from_text", "blocks": blocks, "meta": meta},
        key=store_key, digest=digest))
    return {"conversation": conversation, "user": user_msg, "assistant": assistant_msg, "replayed": False}


assert BLOCK_TYPES and uuid
