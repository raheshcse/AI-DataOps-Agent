"""Phase 9.9: the deterministic, auditable investigation workflow for the Ecommerce data-quality domain, as a LangGraph state machine.

This module is the ONE orchestration path for governed Ecommerce investigations: ``investigate`` compiles and runs the graph below, the API
route and the tests both go through it. Fixed stages, in order, each recorded in the trace:

    question -> classification -> required context -> approved diagnostic selection -> VSL checks -> MCP admission ->
    execution -> evidence validation -> interpretation -> response

No language model, no network and no model key is involved: classification is a fixed keyword table, selection is a fixed
mapping, interpretation is a fixed rule over counts. The workflow never executes anything itself. It is handed two small
collaborators (``Gateway``: VSL check + admission, ``Runner``: the admitted call) so the same code runs against the real
governance service (app/services/governed_investigations.py) and against test doubles. A refused admission means no runner call,
an unapproved tool is never selected, and an admitted tool is run at most once. Tools run one at a time, each admitted immediately
before it runs (a decision is one-shot and the service allows one active run per caller).

Run outcomes the runner may report: a result, ``RunFailed(kind)`` (a stored failure), ``RunCancelled`` (cancelled before anything was
sent) or ``RunUncertain`` (the run may still be executing, or cancellation was only REQUESTED): after an uncertain run no further tool is
started and the investigation is reported as uncertain, never as clean.

Remediation is never simulated. The response may say what a human could review; it only reports an approval identifier if the
backend returned one (``Gateway.propose_remediation`` confirmation), and nothing here ever calls it by itself."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph

from app.assistant_gov import invocation_auth as ia

TYPES = ("pipeline_status", "data_quality", "database_health", "order_payment", "delivery_completeness", "relationships",
         "geolocation", "timestamp_anomalies")

# classification: first match in this order wins; no match -> data_quality (the broad sweep), never a guess at a specific table
CLASSIFIERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pipeline_status", re.compile(r"pipeline|\bjobs?\b|\betl\b|did(n.?t| not) run|scheduler|ingest", re.I)),
    ("database_health", re.compile(r"connect|reachable|database (is )?(up|down|health)|read-?only|permission|who am i|account|target", re.I)),
    ("geolocation", re.compile(r"geo|zip|postal|coordinate|latitude|longitude|\bcity\b|\bstate\b.*code|location", re.I)),
    ("order_payment", re.compile(r"payment|paid|price|amount|revenue|refund|installment|order status|review score|total", re.I)),
    ("delivery_completeness", re.compile(r"deliver|shipping|shipped|carrier|arriv|\blate\b|delay|on time|estimated", re.I)),
    ("timestamp_anomalies", re.compile(r"timestamp|date range|fresh|stale|future date|out of order|oldest|newest|how old", re.I)),
    ("relationships", re.compile(r"orphan|referenc|foreign|relationship|integrity|duplicat|dangling|no matching|unique", re.I)),
)

# investigation type -> (governed tools, extra tools that exist only after the owner approves the proposal)
PLANS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "pipeline_status": ((), ()),
    "database_health": (("check_ecommerce_target",), ()),
    "data_quality": (("check_ecommerce_target", "run_ecommerce_diagnostics"), ("summarize_data_quality",)),
    "order_payment": (("check_ecommerce_target", "check_referential_integrity"), ("check_order_payment_consistency",)),
    "delivery_completeness": (("check_ecommerce_target", "check_delivery_completeness", "check_delivery_timeline"), ()),
    "relationships": (("check_ecommerce_target", "check_referential_integrity", "check_duplicate_keys"), ()),
    "geolocation": ((), ("check_geolocation_consistency",)),
    "timestamp_anomalies": (("check_ecommerce_target", "profile_ecommerce_timestamps"), ("check_timestamp_anomalies",)),
}
REQUIRED_CONTEXT = {"geolocation": "needs the owner-approved profiling tools", "pipeline_status": "needs a pipeline source; the Ecommerce "
                    "diagnostics service has none"}
GOVERNED = frozenset(ia.ECOMMERCE_TOOLS)
MAX_QUESTION = 1000
SENSITIVE = re.compile(r"(password|secret|api[_ -]?key|token|connection string|pwd=|server=)", re.I)


STAGES = ("question", "classification", "required_context", "selection", "vsl_checks", "admission", "execution", "evidence_validation",
          "interpretation", "response")


class RunFailed(Exception):
    """The run was recorded as failed. ``kind`` is a fixed code (for example ``timeout`` or ``service_unavailable``), never free text."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class RunCancelled(Exception):
    """The run was cancelled before anything was sent to the service."""


class RunUncertain(Exception):
    """The run may still be executing (the wait elapsed) or cancellation was only requested. Nothing is claimed about the database read."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Gateway(Protocol):
    def vsl_check(self, tool: str) -> tuple[bool, str]: ...
    def admit(self, tool: str) -> tuple[bool, str, Any]: ...            # (admitted, reason code, handle for the runner)


class Runner(Protocol):
    def run(self, tool: str, admission: Any) -> dict[str, Any]: ...    # the verified counts-only result of exactly this admission


@dataclass
class Stage:
    name: str
    status: str                                   # ok | refused | skipped | failed
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Investigation:
    question: str
    classification: str | None = None
    stages: list[Stage] = field(default_factory=list)
    tools_run: list[str] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    status: str = "incomplete"          # issues_found | no_issues_found | inconclusive | not_available | refused | cancelled | uncertain
    summary: str = ""
    human_review: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    remediation: dict[str, Any] = field(default_factory=lambda: {"proposed": False, "approval_id": None})

    def stage(self, name: str, status: str, detail: str = "", **data: Any) -> Stage:
        """Add the stage, or extend it when the loop reaches it again (admission and execution repeat once per tool)."""
        for existing in self.stages:
            if existing.name == name:
                existing.detail = (existing.detail + "; " + detail) if existing.detail and detail else (existing.detail or detail)
                if status != "ok" or existing.status == "skipped":
                    existing.status = status if existing.status in ("ok", "skipped") else existing.status
                existing.data.update(data)
                return existing
        s = Stage(name, status, detail, data)
        self.stages.append(s)
        return s

    def to_dict(self) -> dict[str, Any]:
        return {"question": self.question, "classification": self.classification, "status": self.status, "summary": self.summary,
                "tools_run": list(self.tools_run), "findings": list(self.findings), "human_review": list(self.human_review),
                "limitations": list(self.limitations), "remediation": dict(self.remediation),
                "stages": [{"name": s.name, "status": s.status, "detail": s.detail, "data": s.data} for s in self.stages]}


def classify(question: str) -> str:
    for kind, pattern in CLASSIFIERS:
        if pattern.search(question):
            return kind
    return "data_quality"


def select_tools(kind: str, approved: frozenset[str]) -> tuple[list[str], list[str]]:
    """The tools of the plan that are approved, and the planned tools that are not (reported, never run)."""
    governed, extra = PLANS[kind]
    chosen = [t for t in governed + extra if t in approved]
    missing = [t for t in governed + extra if t not in approved]
    return chosen, missing


def _findings(tool: str, result: dict[str, Any]) -> list[dict[str, Any]]:
    """Counts-only facts from one validated result. Reads fixed fields only; free text is never interpreted."""
    parts = result.get("results") if isinstance(result.get("results"), list) else [result]
    out: list[dict[str, Any]] = []
    for part in parts:
        for ev in part.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("status") in {"failed", "flagged", "error"}:
                out.append({"tool": tool, "rule_id": ev.get("rule_id") or ev.get("type"), "status": ev["status"],
                            "count": ev.get("count") if isinstance(ev.get("count"), int) else None})
        if part.get("status") == "error":
            out.append({"tool": tool, "rule_id": part.get("error_code") or "ERROR", "status": "error", "count": None})
    return out


class _State(TypedDict, total=False):
    inv: Investigation
    chosen: list[str]
    missing: list[str]
    queue: list[str]
    current: tuple[str, Any] | None
    results: dict[str, dict[str, Any]]
    end_early: bool                               # nothing to evaluate: go straight to the response
    stop: str | None                              # cancelled | deadline | uncertain: no further tool is started


def build_graph(gateway: Gateway, runner: Runner, *, approved: frozenset[str] = GOVERNED, cancelled: Callable[[], bool] = lambda: False,
                deadline_seconds: float | None = None, clock: Callable[[], float] = time.monotonic):
    """The compiled state machine. It holds no state between invocations; every collaborator is passed in."""
    deadline = None if deadline_seconds is None else clock() + deadline_seconds

    def question(state: _State) -> _State:
        inv = state["inv"]
        if not inv.question.strip() or SENSITIVE.search(inv.question):
            inv.stage("question", "refused", "empty, or it contains something that looks like a credential; it was not used")
            inv.question, inv.status, inv.summary = "", "refused", "The question was not accepted."
            return {"end_early": True}
        inv.stage("question", "ok", f"{len(inv.question)} characters")
        return {}

    def classification(state: _State) -> _State:
        inv = state["inv"]
        inv.classification = classify(inv.question)
        inv.stage("classification", "ok", inv.classification)
        return {}

    def required_context(state: _State) -> _State:
        inv = state["inv"]
        inv.stage("required_context", "ok", REQUIRED_CONTEXT.get(inv.classification or "", "") or "none beyond the question")
        return {}

    def selection(state: _State) -> _State:
        inv = state["inv"]
        chosen, missing = select_tools(inv.classification or "data_quality", approved)
        inv.stage("selection", "ok" if chosen else "refused", ", ".join(chosen) or "no approved diagnostic exists for this question", not_approved=missing)
        if missing:
            inv.limitations.append("Not available (not approved in this configuration): " + ", ".join(missing))
        if not chosen:
            inv.status, inv.summary = "not_available", "No approved diagnostic can answer this question, and none was run."
            return {"chosen": [], "missing": missing, "end_early": True}
        return {"chosen": chosen, "missing": missing}

    def vsl_checks(state: _State) -> _State:
        inv, queue, notes = state["inv"], [], []
        for tool in state["chosen"]:
            ok, reason = gateway.vsl_check(tool)
            notes.append(f"{tool}:{reason}")
            if ok:
                queue.append(tool)
            else:
                inv.limitations.append(f"{tool}: refused by a VSL check ({reason}); not run")
        inv.stage("vsl_checks", "ok" if queue else "refused", "; ".join(notes))
        if not queue:
            inv.status = "not_available"
            inv.summary = "None of the selected diagnostics is registered and authorised in this configuration, so nothing was admitted or run."
            return {"queue": [], "end_early": True}
        return {"queue": queue, "results": {}, "stop": None}

    def admission(state: _State) -> _State:
        inv, queue = state["inv"], list(state["queue"])
        if cancelled():
            inv.limitations.append("Cancelled before the next diagnostic was admitted; " + (", ".join(queue) or "nothing") + " not run.")
            inv.stage("admission", "ok", "cancelled before admission")
            return {"queue": [], "current": None, "stop": "cancelled"}
        if deadline is not None and clock() > deadline:
            inv.limitations.append("The time budget was used up before " + ", ".join(queue) + " could be admitted; not run.")
            inv.stage("admission", "ok", "time budget used up")
            return {"queue": [], "current": None, "stop": "deadline"}
        tool, rest = queue[0], queue[1:]
        admitted, reason, handle = gateway.admit(tool)
        inv.stage("admission", "ok" if admitted else "refused", f"{tool}:{reason}")
        if not admitted:
            inv.limitations.append(f"{tool}: admission refused ({reason}); not run")
            return {"queue": rest, "current": None}
        return {"queue": rest, "current": (tool, handle)}

    def execution(state: _State) -> _State:
        inv, current, results = state["inv"], state.get("current"), dict(state.get("results") or {})
        if current is None:
            return {}
        tool, handle = current
        try:
            results[tool] = runner.run(tool, handle)
            inv.tools_run.append(tool)
            inv.stage("execution", "ok", f"{tool}:done")
        except RunFailed as exc:
            inv.limitations.append(f"{tool}: the run failed ({exc.kind})")
            inv.stage("execution", "failed", f"{tool}:failed")
        except RunCancelled:
            inv.limitations.append(f"{tool}: the run was cancelled before anything was sent")
            inv.stage("execution", "ok", f"{tool}:cancelled")
            return {"results": results, "current": None, "stop": "cancelled"}
        except RunUncertain as exc:
            inv.limitations.append(f"{tool}: the outcome is UNKNOWN ({exc.reason}); the read-only run may still be executing. "
                                   "No further diagnostic was started. Check the run record before trusting or repeating anything.")
            inv.stage("execution", "failed", f"{tool}:uncertain")
            return {"results": results, "current": None, "stop": "cancelled" if exc.reason == "cancel_requested" else "uncertain", "queue": []}
        except Exception as exc:  # noqa: BLE001 - only the type is kept
            inv.limitations.append(f"{tool}: the run failed ({type(exc).__name__})")
            inv.stage("execution", "failed", f"{tool}:{type(exc).__name__}")
        return {"results": results, "current": None}

    def evidence_validation(state: _State) -> _State:
        inv, results = state["inv"], state.get("results") or {}
        valid = {t: r for t, r in results.items() if isinstance(r, dict) and ("results" in r or "diagnostic_name" in r)}
        for tool in set(results) - set(valid):
            inv.limitations.append(f"{tool}: the result was not valid evidence and was discarded")
        inv.stage("evidence_validation", "ok" if valid else "failed", f"{len(valid)} of {len(results)} results valid")
        return {"results": valid}

    def interpretation(state: _State) -> _State:
        inv, valid, stop = state["inv"], state.get("results") or {}, state.get("stop")
        missing, chosen = state.get("missing") or [], state.get("chosen") or []
        for tool, result in valid.items():
            inv.findings += _findings(tool, result)
        errors = [f for f in inv.findings if f["status"] == "error"]
        problems = [f for f in inv.findings if f["status"] in {"failed", "flagged"}]
        if stop == "uncertain":
            inv.status, inv.summary = "uncertain", "A diagnostic's outcome is unknown (it may still be running). Nothing further was started and no conclusion is drawn."
        elif stop == "cancelled":
            inv.status, inv.summary = "cancelled", "The investigation was cancelled; what completed is listed, the rest was not run."
        elif not valid:
            inv.status, inv.summary = "inconclusive", "No diagnostic produced valid evidence, so no conclusion is drawn."
        elif errors or missing or stop == "deadline" or len(valid) < len(chosen):
            inv.status = "inconclusive" if not problems else "issues_found"
            inv.summary = (f"{len(problems)} rule(s) reported a problem; the investigation is INCOMPLETE (see limitations)." if problems
                           else "Part of the investigation could not run or be assessed; nothing is concluded from what did run.")
        elif problems:
            inv.status, inv.summary = "issues_found", f"{len(problems)} rule(s) reported a problem."
        else:
            inv.status, inv.summary = "no_issues_found", "The diagnostics that ran reported no problem. This is not proof of absence."
        inv.stage("interpretation", "ok", inv.status, findings=len(inv.findings))
        inv.human_review = sorted({f"Review {f['rule_id']} with the data owner (count {f['count']})" if f["count"] is not None
                                   else f"Review {f['rule_id']} with the data owner" for f in problems})
        return {}

    def response(state: _State) -> _State:
        inv = state["inv"]
        for name in STAGES[:-1]:                   # a stage that was never reached is shown as skipped, in its place
            if not any(s.name == name for s in inv.stages):
                position = STAGES.index(name)
                at = next((i for i, s in enumerate(inv.stages) if STAGES.index(s.name) > position), len(inv.stages))
                inv.stages.insert(at, Stage(name, "skipped", "not reached"))
        inv.stage("response", "ok", inv.status)
        inv.limitations.append("Counts only; no record identifiers. A cause is not established by a count.")
        inv.remediation = {"proposed": False, "approval_id": None,
                           "note": "No remediation was proposed or simulated. A human may raise one through the governed approval process."}
        return {}

    def early(state: _State) -> str:
        return "response" if state.get("end_early") else "next"

    def more(state: _State) -> str:
        return "admission" if state.get("queue") and not state.get("stop") else "evidence_validation"

    g = StateGraph(_State)
    for name, fn in (("question", question), ("classification", classification), ("required_context", required_context), ("selection", selection),
                     ("vsl_checks", vsl_checks), ("admission", admission), ("execution", execution), ("evidence_validation", evidence_validation),
                     ("interpretation", interpretation), ("response", response)):
        g.add_node(name, fn)
    g.add_edge(START, "question")
    g.add_conditional_edges("question", early, {"response": "response", "next": "classification"})
    g.add_edge("classification", "required_context")
    g.add_edge("required_context", "selection")
    g.add_conditional_edges("selection", early, {"response": "response", "next": "vsl_checks"})
    g.add_conditional_edges("vsl_checks", early, {"response": "response", "next": "admission"})
    g.add_edge("admission", "execution")
    g.add_conditional_edges("execution", more, {"admission": "admission", "evidence_validation": "evidence_validation"})
    g.add_edge("evidence_validation", "interpretation")
    g.add_edge("interpretation", "response")
    g.add_edge("response", END)
    return g.compile()


def investigate(question: str, gateway: Gateway, runner: Runner, *, approved: frozenset[str] = GOVERNED, cancelled: Callable[[], bool] = lambda: False,
                deadline_seconds: float | None = None, clock: Callable[[], float] = time.monotonic) -> Investigation:
    inv = Investigation(question=question[:MAX_QUESTION])
    graph = build_graph(gateway, runner, approved=approved, cancelled=cancelled, deadline_seconds=deadline_seconds, clock=clock)
    graph.invoke({"inv": inv}, config={"recursion_limit": 60})
    return inv
