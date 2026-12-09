"""The governed protected-action workflow (the entry point of Phase 6 governance).

    load_context -> guard_suspension -> guard_allowlist -> guard_prenode -> execute_action -> END
                        | denied            | denied            | denied
                  record_refusal      record_terminal    route_to_human_review      (each -> END)

Every gate completes before the node it guards. ``execute_action`` is reachable only along the approved edge
and refuses to run without an authorisation ledger entry. Any other failure (ledger unreadable, broken hash
chain, ledger write failure, a gate that errors) ends as ``governance_error``: nothing is executed, and an
error is never approval.

Investigation is separate and unaffected: it uses only read-only MCP tools and is not gated.
"""

from __future__ import annotations

import asyncio
import operator
from dataclasses import dataclass, replace
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from vsl_core.exceptions import AutomationDeniedException, InvariantViolation
from vsl_core.ledger import LedgerEntryType, VerificationResult
from vsl_langgraph import gated_node, route_on_denial

from app.agent.models import InvestigationReport
from app.governance.actions import NoOpProtectedAction, ProtectedActionRunner, UnauthorisedExecution
from app.governance.gates import (
    DENIAL_ALLOWLIST,
    DENIAL_KEYS,
    DENIAL_PRENODE,
    DENIAL_SUSPENDED,
    candidate_of,
    compile_gates,
)
from app.governance.ledger import GovernanceLedgerError, GovernanceRecorder, new_decision_id
from app.governance.policy import (
    GAMMA_BASIS,
    ApprovalContext,
    GateInput,
    Policy,
    build_policy,
    failed_preconditions,
    preconditions_estimate,
)

OUTCOMES = ("executed", "denied_human_review", "terminal_suspended", "refused_suspended", "governance_error",
            "blocked", "recovery_blocked", "recovery_failed", "recovery_verification_failed", "recovery_uncertain")

# What a runner may report. A runner that returns no status (the Phase 6 stub) means "executed".
RUNNER_OUTCOMES = {"executed": "executed", "blocked": "recovery_blocked", "failed": "recovery_failed",
                   "verification_failed": "recovery_verification_failed", "uncertain": "recovery_uncertain",
                   "succeeded_unrecorded": "governance_error"}


class GovState(TypedDict, total=False):
    decision_id: str
    proposal: GateInput
    candidate: GateInput
    open_terminal_id: str | None
    vsl_denial_suspended: Any
    vsl_denial_allowlist: Any
    vsl_denial_prenode: Any
    authorisation_entry_id: str
    outcome: str
    reasons: list[str]
    entry_ids: Annotated[list[str], operator.add]
    cause_entry_id: str | None
    gate_entry_id: str | None  # the latest gate-decision record, so the next record links to it
    execution_status: str


@dataclass(frozen=True)
class GateEvaluation:
    """The compiled gates' verdict on a proposal, without running anything (Gateway stage G4)."""
    decision_id: str
    suspended: bool
    allowlisted: bool
    prenode_passed: bool
    failed_preconditions: tuple[str, ...]
    entry_ids: tuple[str, ...]

    @property
    def only_approval_missing(self) -> bool:
        return not self.suspended and self.allowlisted and set(self.failed_preconditions) == {"approval_missing_or_mismatched"}


@dataclass(frozen=True)
class GovernanceResult:
    outcome: str
    decision_id: str
    action: str
    executed: bool
    reasons: tuple[str, ...] = ()
    entry_ids: tuple[str, ...] = ()
    execution_status: str = "not_run"  # not_run | executed | failed | verification_failed | uncertain | ...

    @property
    def approved(self) -> bool:
        return self.outcome == "executed"


def proposal_from_report(report: InvestigationReport, action: str,
                         approval: ApprovalContext | None = None) -> GateInput:
    """Turn a Phase 5 report into gate input. Only the report's status and evidence ids are used."""
    known = tuple(item.evidence_id for item in report.evidence)
    cited = tuple(dict.fromkeys(report.likely_root_cause.evidence_ids)) if report.likely_root_cause.status == "supported" else ()
    return GateInput(action=action, report_status=report.status, cited_evidence_ids=cited,
                     known_evidence_ids=known, approval=approval)


def _safe(text: Any, limit: int = 100) -> str:
    return str(text)[:limit]


class GovernedActionService:
    """Decides whether a proposed protected action may run, records the trail, and runs the stub if allowed."""

    def __init__(self, recorder: GovernanceRecorder, runner: ProtectedActionRunner | None = None,
                 policy: Policy | None = None, adapter: Any = None) -> None:
        self.recorder = recorder
        self.runner: ProtectedActionRunner = runner if runner is not None else NoOpProtectedAction()
        self.policy = policy or build_policy()
        self.gates = compile_gates(self.policy, adapter)  # raises GovernanceConfigError when invalid
        self._lock = asyncio.Lock()
        self._executed_decision: str | None = None
        self._attempt_decision: str | None = None
        self._runner_status: tuple[str, str] | None = None  # (decision_id, status the runner reported)
        self.graph = self._build_graph()

    # ---- graph -----------------------------------------------------------------------------------------
    def _build_graph(self):
        rec = self.recorder

        async def load_context(state: GovState) -> dict[str, Any]:
            rec.verify_or_raise()
            suspended, terminal_id = rec.is_suspended()
            # The caller's own `suspended` claim is ignored: the ledger decides.
            return {"candidate": replace(state["proposal"], suspended=suspended), "open_terminal_id": terminal_id}

        # Every gate check is written in vsl-core's standard gate-decision shape. A passed gate's record links to the
        # previous one, so a decision's chain reads: suspension -> allowlist -> PreNode -> authorisation -> action.
        def record_invariant_passed(name: str):
            def node(state: GovState) -> dict[str, Any]:
                entry = rec.gate_decision(primitive_name=name, decision_id=state["decision_id"], allowed=True,
                                          caused_by=state.get("gate_entry_id") or state.get("cause_entry_id"),
                                          action=_safe(candidate_of(state).action))
                return {"gate_entry_id": entry.entry_id, "entry_ids": [entry.entry_id]}
            return node

        def prenode_decision(state: GovState, **payload: Any):
            cand = candidate_of(state)
            return rec.gate_decision(primitive_name=self.policy.pre_node.name, decision_id=state["decision_id"],
                                     estimate=preconditions_estimate(cand),
                                     gamma_threshold=self.policy.pre_node.gamma_threshold, gamma_basis=GAMMA_BASIS,
                                     caused_by=state.get("gate_entry_id"), action=_safe(cand.action), **payload)

        def record_approval(state: GovState) -> dict[str, Any]:
            cand = candidate_of(state)
            gate = prenode_decision(state)
            entry = rec.monitor(decision_id=state["decision_id"], drift=False, caused_by=gate.entry_id,
                                outcome="authorised", action=_safe(cand.action),
                                approved_by=_safe(cand.approval.approved_by if cand.approval else ""))
            return {"authorisation_entry_id": entry.entry_id, "entry_ids": [gate.entry_id, entry.entry_id]}

        guard_suspension = gated_node(self.gates.suspension, record_invariant_passed(self.policy.suspension_invariant.name),
                                      candidate_input_fn=candidate_of, denial_key=DENIAL_SUSPENDED)
        guard_allowlist = gated_node(self.gates.allowlist, record_invariant_passed(self.policy.allowlist_invariant.name),
                                     candidate_input_fn=candidate_of, denial_key=DENIAL_ALLOWLIST)
        guard_prenode = gated_node(self.gates.prenode, record_approval, candidate_input_fn=candidate_of,
                                   denial_key=DENIAL_PRENODE)

        async def record_refusal(state: GovState) -> dict[str, Any]:
            # A denied gate is drift for audit(), so the refusal is recorded as the block (PRE_NODE) and that it held.
            cand = candidate_of(state)
            gate = rec.gate_decision(primitive_name=self.policy.suspension_invariant.name, decision_id=state["decision_id"],
                                     allowed=False, caused_by=state.get("open_terminal_id"), outcome="refused_suspended",
                                     action=_safe(cand.action))
            block = rec.entry(LedgerEntryType.PRE_NODE, decision_id=state["decision_id"], caused_by=gate.entry_id,
                              intervention="refused_suspended", invariant=self.policy.suspension_invariant.name)
            held = rec.verification(decision_id=state["decision_id"], result=VerificationResult.SUFFICIENT,
                                    caused_by=block.entry_id, verified="nothing was executed")
            return {"outcome": "refused_suspended", "reasons": ["automation_suspended"],
                    "entry_ids": [gate.entry_id, block.entry_id, held.entry_id]}

        async def record_terminal(state: GovState) -> dict[str, Any]:
            cand = candidate_of(state)
            violation = state[DENIAL_ALLOWLIST]
            name = violation.invariant_name if isinstance(violation, InvariantViolation) else "unknown_invariant"
            rec.mark_suspended_locally()  # suspend first, so a failed write below still blocks further actions
            gate = rec.gate_decision(primitive_name=self.policy.allowlist_invariant.name, decision_id=state["decision_id"],
                                     allowed=False, caused_by=state.get("gate_entry_id"), outcome="invariant_violated",
                                     invariant=name, action=_safe(cand.action))
            block = rec.entry(LedgerEntryType.PRE_NODE, decision_id=state["decision_id"], caused_by=gate.entry_id,
                              intervention="suspended", invariant=name)
            verification = rec.verification(decision_id=state["decision_id"], result=VerificationResult.INSUFFICIENT,
                                            caused_by=block.entry_id, invariant=name)
            terminal = rec.entry(LedgerEntryType.TERMINAL, decision_id=state["decision_id"],
                                 caused_by=verification.entry_id, terminal_state=self.policy.terminal.name,
                                 invariant=name)
            return {"outcome": "terminal_suspended", "reasons": [name],
                    "entry_ids": [gate.entry_id, block.entry_id, verification.entry_id, terminal.entry_id]}

        async def route_to_human_review(state: GovState) -> dict[str, Any]:
            cand = candidate_of(state)
            failed = list(failed_preconditions(cand))
            monitor = prenode_decision(state, outcome="preconditions_failed", failed=failed)
            pre_node = rec.entry(LedgerEntryType.PRE_NODE, decision_id=state["decision_id"], caused_by=monitor.entry_id,
                                 pre_node=self.policy.pre_node.name, failed=failed)
            verification = rec.verification(decision_id=state["decision_id"], result=VerificationResult.SUFFICIENT,
                                            caused_by=pre_node.entry_id, outcome="routed_to_human_review")
            return {"outcome": "denied_human_review", "reasons": failed,
                    "entry_ids": [monitor.entry_id, pre_node.entry_id, verification.entry_id]}

        async def execute_action(state: GovState) -> dict[str, Any]:
            auth = state.get("authorisation_entry_id")
            if not auth or any(state.get(key) is not None for key in DENIAL_KEYS):
                raise UnauthorisedExecution("execute_action reached without a passing gate sequence")
            cand = candidate_of(state)
            self._attempt_decision = state["decision_id"]  # from here on, a failure means "uncertain"
            extra = {} if cand.context is None else {"context": cand.context}
            result = self.runner.execute(cand.action, auth, **extra)
            self._executed_decision = state["decision_id"]
            status = result.get("status", "executed") if isinstance(result, dict) else "executed"
            self._runner_status = (state["decision_id"], _safe(status, 40))
            outcome = RUNNER_OUTCOMES.get(status, "governance_error")  # an unknown status is never success
            reasons = list(result.get("reasons", ())) if isinstance(result, dict) else []
            done = rec.monitor(decision_id=state["decision_id"], drift=False, caused_by=auth, outcome=outcome,
                               action=_safe(cand.action), execution_status=_safe(status, 40))
            return {"outcome": outcome, "reasons": reasons, "entry_ids": [done.entry_id], "execution_status": status}

        g = StateGraph(GovState)
        for name, fn in (("load_context", load_context), ("guard_suspension", guard_suspension),
                         ("guard_allowlist", guard_allowlist), ("guard_prenode", guard_prenode),
                         ("record_refusal", record_refusal), ("record_terminal", record_terminal),
                         ("route_to_human_review", route_to_human_review), ("execute_action", execute_action)):
            g.add_node(name, fn)
        g.add_edge(START, "load_context")
        g.add_edge("load_context", "guard_suspension")
        g.add_conditional_edges("guard_suspension", route_on_denial("record_refusal", "guard_allowlist",
                                                                   denial_key=DENIAL_SUSPENDED),
                                ["record_refusal", "guard_allowlist"])
        g.add_conditional_edges("guard_allowlist", route_on_denial("record_terminal", "guard_prenode",
                                                                  denial_key=DENIAL_ALLOWLIST),
                                ["record_terminal", "guard_prenode"])
        g.add_conditional_edges("guard_prenode", route_on_denial("route_to_human_review", "execute_action",
                                                                denial_key=DENIAL_PRENODE),
                                ["route_to_human_review", "execute_action"])
        for end in ("record_refusal", "record_terminal", "route_to_human_review", "execute_action"):
            g.add_edge(end, END)
        return g.compile()

    # ---- entry points ----------------------------------------------------------------------------------
    async def govern(self, proposal: GateInput, *, decision_id: str | None = None,
                     caused_by: str | None = None) -> GovernanceResult:
        decision_id = decision_id or new_decision_id()
        action = _safe(proposal.action)
        async with self._lock:
            try:
                state = await self.graph.ainvoke({"decision_id": decision_id, "proposal": proposal, "entry_ids": [],
                                                  "cause_entry_id": caused_by})
            except AutomationDeniedException:
                # A denial that escaped its gate: still a block, never an approval.
                return GovernanceResult("blocked", decision_id, action, False, ("unexpected_denial",))
            except Exception as exc:  # noqa: BLE001 - fail closed: any other failure means no protected action
                executed = self._executed_decision == decision_id
                attempted = self._attempt_decision == decision_id
                reason = type(exc).__name__ if isinstance(exc, (GovernanceLedgerError, UnauthorisedExecution)) \
                    else "gate_or_graph_failure:" + type(exc).__name__
                status = "executed" if executed else ("uncertain" if attempted else "not_run")
                if self._runner_status and self._runner_status[0] == decision_id:
                    status = self._runner_status[1]  # keep the runner's honest status when only the closing record failed
                    executed = status in ("executed", "succeeded_unrecorded")
                return GovernanceResult("governance_error", decision_id, action, executed, (reason,),
                                        execution_status=status)
        outcome = state.get("outcome", "governance_error")
        return GovernanceResult(outcome, decision_id, action, outcome == "executed",
                                tuple(state.get("reasons", ())), tuple(state.get("entry_ids", ())),
                                execution_status=state.get("execution_status", "not_run"))

    async def evaluate(self, proposal: GateInput, *, decision_id: str, caused_by: str | None = None) -> GateEvaluation:
        """Evaluate the SAME compiled gates for a proposal without running anything (Phase 7 milestone 7.4, Gateway stage G4).

        Each gate's result is written as a gate-decision record under ``decision_id`` (stage ``proposal``). The runner is
        never called. A gate that raises anything other than a denial propagates, and the caller fails closed. An allowlist
        violation here blocks the proposal but does not enter the terminal state: nothing was attempted. The terminal
        state is entered on the execution path, exactly as before."""
        rec = self.recorder
        async with self._lock:
            rec.verify_or_raise()
            suspended, terminal_id = rec.is_suspended()
            cand = replace(proposal, suspended=suspended)
            ids: list[str] = []
            previous = caused_by or terminal_id
            for name, gate in ((self.policy.suspension_invariant.name, self.gates.suspension),
                               (self.policy.allowlist_invariant.name, self.gates.allowlist)):
                try:
                    await gate(cand)
                    allowed = True
                except AutomationDeniedException:
                    allowed = False
                entry = rec.gate_decision(primitive_name=name, decision_id=decision_id, allowed=allowed, caused_by=previous,
                                          action=_safe(cand.action), stage="proposal")
                ids.append(entry.entry_id)
                previous = entry.entry_id
                if not allowed:  # deny overrides: later gates are not evaluated, and nothing counts as passed
                    blocked_by_suspension = name == self.policy.suspension_invariant.name
                    return GateEvaluation(decision_id, suspended=blocked_by_suspension, allowlisted=False,
                                          prenode_passed=False, failed_preconditions=(), entry_ids=tuple(ids))
            try:
                await self.gates.prenode(cand)
                passed = True
            except AutomationDeniedException:
                passed = False
            failed = failed_preconditions(cand)
            entry = rec.gate_decision(primitive_name=self.policy.pre_node.name, decision_id=decision_id,
                                      estimate=preconditions_estimate(cand), gamma_threshold=self.policy.pre_node.gamma_threshold,
                                      gamma_basis=GAMMA_BASIS, caused_by=previous, action=_safe(cand.action),
                                      stage="proposal", failed=list(failed))
            ids.append(entry.entry_id)
            return GateEvaluation(decision_id, False, True, passed and not failed, tuple(failed), tuple(ids))

    def govern_sync(self, proposal: GateInput) -> GovernanceResult:
        return asyncio.run(self.govern(proposal))
