"""AGT PreNodes and Invariants compiled with the LangGraph adapter (Phase 8.6).

VSL 0.4.0 semantics, verified in the installed source (see the Phase 8.5-8.6 assessment, section 5.1):
* a PreNode's monitor returns a ``GammaEstimate``; the compiled gate raises ``AutomationDeniedException`` when it is below the
  threshold. This application encodes "every precondition holds" as PASS_GAMMA and anything else as FAIL_GAMMA (binary, recorded
  as ``gamma_basis=binary_preconditions``): it is NOT a calibrated confidence and model confidence is never an input;
* an Invariant's rule returns a bool; a violation raises ``InvariantViolation`` (a subclass of ``AutomationDeniedException``);
* neither is monitored between calls. They are enforced ONLY when this code calls the compiled gate, so the admission graph runs
  at admission and the completion graph runs again at completion (re-evaluation at each critical transition);
* ``Fallback`` is not consumed by ``gated_node`` (no retry): a denial is final for that invocation.

Every gate has its own ``denial_key`` so one gate's denial can never be read as another's. The gates read FACTS computed by the
service (registry lookups, token permissions, counters, evidence readiness); they hold no I/O, so they are deterministic and
unit-testable. A gate that raises anything other than a denial propagates out of ``gated_node``; the caller treats that as a
denial (AGT-INV-07).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from vsl_core.constructs import Invariant, PreNode, TerminalState
from vsl_core.exceptions import AutomationDeniedException, InvariantViolation
from vsl_core.conformance.protocol import CompiledGate
from vsl_langgraph import LangGraphAdapter, gated_node, route_on_denial

from app.governance.policy import FAIL_GAMMA, GAMMA_BASIS, PASS_GAMMA, TERMINAL_NAME
from vsl_core.metrics import ROBUST_GAMMA_DEFAULT_THRESHOLD, GammaEstimate

__all__ = ["Admission", "Completion", "AdmissionGates", "CompletionGates", "GATE_ORDER", "COMPLETION_ORDER", "failures_of",
           "build_admission_graph", "build_completion_graph", "GAMMA_BASIS", "INTEGRITY_TERMINAL"]

INTEGRITY_TERMINAL = TerminalState(name=TERMINAL_NAME, description="Integrity-critical governance breach: protected actions suspended.",
                                   entry_conditions=("an integrity-critical assistant invariant was violated",),
                                   requires_human_authorised_transition=True)


# ------------------------------------------------------------------------------------------------ candidates (facts only)
@dataclass(frozen=True)
class Admission:
    capability_id: str = ""
    registered: bool = False
    registry_digest_ok: bool = False
    prohibited_class: str | None = None       # "C" (hand-off) or "D" (prohibited) when the id is in the deny catalogue
    approval_family: bool = False             # the id is a decide/execute/approve capability
    declared_class: str = ""
    schema_error: str | None = None
    subject_trusted: bool = False
    permission_held: bool = False
    target_in_scope: bool = True
    classification_ok: bool = False
    enabled: bool = False
    class_b: bool = False
    state_change_ok: bool = False
    budget_failure: str | None = None
    resource_failure: str | None = None
    evidence_failure: str | None = None


@dataclass(frozen=True)
class Completion:
    decision_known: bool = False
    admitted_allow: bool = False
    already_completed: bool = False
    same_subject: bool = False
    same_capability: bool = False
    ordering: str = "NOT_OBSERVED"            # BEFORE_ACTION | AFTER_ACTION | NOT_OBSERVED
    outcome_recordable: bool = False


# ------------------------------------------------------------------------------------------------ the checks (failure codes)
def f_inv01(a: Admission) -> tuple[str, ...]:
    if a.prohibited_class == "D":
        return ("class_d_prohibited",)
    if not a.registered:
        return ("class_c_handoff_only",) if a.prohibited_class == "C" else ("capability_not_registered",)
    return () if a.registry_digest_ok else ("registry_digest_mismatch",)


def f_inv06(a: Admission) -> tuple[str, ...]:
    return ("approval_or_execution_not_available_to_the_agent",) if a.approval_family else ()


def f_inv04(a: Admission) -> tuple[str, ...]:
    return ("class_c_handoff_only",) if (a.declared_class == "C" or a.prohibited_class == "C") else ()


def f_pn01(a: Admission) -> tuple[str, ...]:
    out: list[str] = []
    if a.prohibited_class == "D" or a.declared_class == "D":
        out.append("class_d_prohibited")
    if a.schema_error:
        out.append(a.schema_error)
    return tuple(out)


def f_pn02(a: Admission) -> tuple[str, ...]:
    out = []
    if not a.permission_held:
        out.append("permission_missing")
    if not a.target_in_scope:
        out.append("target_out_of_scope")
    return tuple(out)


def f_inv02(a: Admission) -> tuple[str, ...]:
    return () if a.subject_trusted else ("principal_unverified",)


def f_inv03(a: Admission) -> tuple[str, ...]:
    out = []
    if not a.classification_ok:
        out.append("classification_mismatch")
    if a.class_b:
        out.append("class_b_disabled")
    elif not a.enabled:
        out.append("capability_disabled")
    if not a.state_change_ok:
        out.append("state_change_in_autonomous_class")
    return tuple(out)


def f_pn03(a: Admission) -> tuple[str, ...]:
    return (a.budget_failure,) if a.budget_failure else ()


def f_pn04(a: Admission) -> tuple[str, ...]:
    return (a.resource_failure,) if a.resource_failure else ()


def f_pn05(a: Admission) -> tuple[str, ...]:
    return (a.evidence_failure,) if a.evidence_failure else ()


def f_c_inv02(c: Completion) -> tuple[str, ...]:
    out = []
    if not c.same_subject:
        out.append("identity_changed_between_admission_and_completion")
    if not c.same_capability:
        out.append("capability_changed_between_admission_and_completion")
    return tuple(out)


INTEGRITY_REASON = "outcome_recorded_before_admission"


def f_c_inv05(c: Completion) -> tuple[str, ...]:
    if not c.decision_known:
        return ("decision_unknown",)
    if not c.admitted_allow:
        return ("completion_reported_for_a_denied_decision",)
    if c.already_completed:
        return ("duplicate_completion",)
    if c.ordering == "AFTER_ACTION":
        return (INTEGRITY_REASON,)
    return ()


def f_c_inv08(c: Completion) -> tuple[str, ...]:
    return () if c.outcome_recordable else ("outcome_evidence_not_recordable",)


# ------------------------------------------------------------------------------------------------ VSL construct builders
def _prenode(name: str, description: str, check: Callable[[Any], tuple[str, ...]]) -> PreNode:
    async def monitor(candidate: Any) -> GammaEstimate:
        return GammaEstimate(gamma_hat=FAIL_GAMMA if check(candidate) else PASS_GAMMA)
    return PreNode(name=name, description=description, monitor=monitor, gamma_threshold=ROBUST_GAMMA_DEFAULT_THRESHOLD)


def _invariant(name: str, description: str, check: Callable[[Any], tuple[str, ...]], *, terminal: TerminalState | None = None) -> Invariant:
    async def rule(candidate: Any) -> bool:
        return not check(candidate)
    return Invariant(name=name, description=description, rule=rule, on_violation=terminal)


# name -> (construct factory, check, denial key). ORDER MATTERS and is asserted by tests.
@dataclass(frozen=True)
class GateSpec:
    ident: str
    kind: str                       # prenode | invariant
    description: str
    check: Callable[[Any], tuple[str, ...]]
    terminal: bool = False          # integrity-critical: on violation enter the human-authorised terminal state

    @property
    def denial_key(self) -> str:
        return "agt_denial_" + self.ident.lower().replace("-", "_")


GATE_ORDER: tuple[GateSpec, ...] = (
    GateSpec("AGT-INV-01", "invariant", "Every dispatch uses an approved registered capability (registry digest pinned).", f_inv01),
    GateSpec("AGT-INV-06", "invariant", "The agent never approves or executes protected work (separation of duties).", f_inv06),
    GateSpec("AGT-INV-04", "invariant", "Class C never executes through the conversational assistant; hand-off only.", f_inv04),
    GateSpec("AGT-PN-01", "prenode", "Capability admission: registered, not Class D, arguments match the registered schema.", f_pn01),
    GateSpec("AGT-PN-02", "prenode", "The caller's token holds the capability's backend permission; target within scope.", f_pn02),
    GateSpec("AGT-INV-02", "invariant", "The principal is an authenticated, non-reserved service identity (continuity).", f_inv02),
    GateSpec("AGT-INV-03", "invariant", "Class A performs no state change; Class B stays disabled; classification is derived.", f_inv03),
    GateSpec("AGT-PN-03", "prenode", "Autonomy budget: rate, cooldown and concurrency within the capability's limits.", f_pn03),
    GateSpec("AGT-PN-04", "prenode", "Resource precondition: target exists, no conflicting or duplicate investigation.", f_pn04),
    GateSpec("AGT-PN-05", "prenode", "Evidence readiness: the decision can be durably recorded before dispatch.", f_pn05),
)
COMPLETION_ORDER: tuple[GateSpec, ...] = (
    GateSpec("AGT-INV-02", "invariant", "Identity and capability are the ones admitted (service-identity continuity).", f_c_inv02),
    GateSpec("AGT-INV-05", "invariant", "Governance continuity: a recorded allow precedes the outcome; AFTER_ACTION is a hard failure.",
             f_c_inv05, terminal=True),
    GateSpec("AGT-INV-08", "invariant", "Audit completeness: the outcome evidence can be durably recorded.", f_c_inv08),
)


def failures_of(spec: GateSpec, candidate: Any) -> tuple[str, ...]:
    return spec.check(candidate)


def _compile(spec: GateSpec, adapter: Any) -> CompiledGate:
    vsl = adapter or LangGraphAdapter()
    if spec.kind == "prenode":
        return vsl.compile_pre_node(_prenode(spec.ident, spec.description, spec.check))
    return vsl.compile_invariant(_invariant(spec.ident, spec.description, spec.check,
                                            terminal=INTEGRITY_TERMINAL if spec.terminal else None))


@dataclass(frozen=True)
class AdmissionGates:
    gates: tuple[tuple[GateSpec, CompiledGate], ...]


CompletionGates = AdmissionGates


def compile_gates(order: tuple[GateSpec, ...], adapter: Any = None) -> AdmissionGates:
    return AdmissionGates(tuple((s, _compile(s, adapter)) for s in order))


class GraphState(TypedDict, total=False):
    candidate: Any
    passed: list[str]
    denied_by: str
    reasons: list[str]
    terminal: bool
    # one slot per gate denial key, so each gate's denial is separate (filled by gated_node)
    agt_denial_agt_inv_01: Any
    agt_denial_agt_inv_06: Any
    agt_denial_agt_inv_04: Any
    agt_denial_agt_pn_01: Any
    agt_denial_agt_pn_02: Any
    agt_denial_agt_inv_02: Any
    agt_denial_agt_inv_03: Any
    agt_denial_agt_pn_03: Any
    agt_denial_agt_pn_04: Any
    agt_denial_agt_pn_05: Any
    agt_denial_agt_inv_05: Any
    agt_denial_agt_inv_08: Any


def _graph(compiled: AdmissionGates) -> Any:
    """A linear LangGraph: each gate wraps a pass-recording node with ``gated_node``; ``route_on_denial`` sends a denial to the
    single ``deny`` node (which names the gate and the failure codes) and a pass to the next gate. A denied gate means the
    wrapped node never ran, so nothing after it runs."""
    g = StateGraph(GraphState)

    def passer(ident: str) -> Callable[[GraphState], dict[str, Any]]:
        def node(state: GraphState) -> dict[str, Any]:
            return {"passed": [*state.get("passed", []), ident]}
        return node

    def deny(state: GraphState) -> dict[str, Any]:
        for spec, _ in compiled.gates:
            exc = state.get(spec.denial_key)
            if exc is not None:
                cand = state["candidate"]
                reasons = list(failures_of(spec, cand)) or ["gate_denied"]
                # Terminal ONLY for a server-observed integrity breach. A replayed, duplicated or unknown completion is client-influenced and
                # must never be able to suspend the service (D-5).
                return {"denied_by": spec.ident, "reasons": reasons,
                        "terminal": isinstance(exc, InvariantViolation) and spec.terminal and INTEGRITY_REASON in reasons}
        return {"denied_by": "unknown", "reasons": ["gate_denied"]}

    names = []
    for i, (spec, gate) in enumerate(compiled.gates):
        node = f"gate_{i}"
        names.append(node)
        g.add_node(node, gated_node(gate, passer(spec.ident), candidate_input_fn=lambda s: s["candidate"], denial_key=spec.denial_key))
    g.add_node("deny", deny)
    g.add_edge(START, names[0])
    for i, (spec, _) in enumerate(compiled.gates):
        nxt = names[i + 1] if i + 1 < len(names) else END
        targets = ["deny", nxt]
        g.add_conditional_edges(names[i], route_on_denial("deny", nxt, denial_key=spec.denial_key), targets)
    g.add_edge("deny", END)
    return g.compile()


def build_admission_graph(adapter: Any = None) -> Any:
    return _graph(compile_gates(GATE_ORDER, adapter))


def build_completion_graph(adapter: Any = None) -> Any:
    return _graph(compile_gates(COMPLETION_ORDER, adapter))
