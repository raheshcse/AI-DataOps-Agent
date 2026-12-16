"""Phase 7.9: the VSL-LangGraph adapter boundary fails closed. A broken or unavailable adapter yields NO governed service,
and a gate the adapter compiled that errors at run time ends as ``governance_error`` with nothing executed. TEST DOUBLES for
the adapter only; the real VSL Core and LangGraph are used everywhere else."""

import pytest
from vsl_langgraph import LangGraphAdapter

from app.governance import GovernanceConfigError, GovernanceRecorder, GovernedActionService, NoOpProtectedAction, open_ledger
from tests.governance_support import good


class UnavailableAdapter:
    """Cannot compile anything (stands for a missing, broken or incompatible adapter)."""

    def compile_invariant(self, *_a, **_k):
        raise RuntimeError("adapter unavailable")

    compile_pre_node = compile_invariant


class ErroringGateAdapter:
    """Compiles real gates, then replaces the PreNode gate with one that raises a non-denial error when it runs."""

    def __init__(self) -> None:
        self.real = LangGraphAdapter()

    def compile_invariant(self, *a, **k):
        return self.real.compile_invariant(*a, **k)

    def compile_pre_node(self, *a, **k):
        async def gate(_candidate):
            raise RuntimeError("gate crashed")
        return gate


def recorder(tmp_path):
    return GovernanceRecorder(open_ledger(tmp_path / "ledger.jsonl", fsync=False))


def test_an_unavailable_adapter_means_no_governed_service_so_nothing_can_execute(tmp_path):
    with pytest.raises(RuntimeError, match="adapter unavailable"):
        GovernedActionService(recorder(tmp_path), NoOpProtectedAction(), adapter=UnavailableAdapter())


def test_a_compiled_gate_that_errors_ends_as_governance_error_and_nothing_runs(tmp_path):
    runner = NoOpProtectedAction()
    service = GovernedActionService(recorder(tmp_path), runner, adapter=ErroringGateAdapter())
    result = service.govern_sync(good())
    assert result.outcome == "governance_error" and not result.executed and not result.approved
    assert runner.executed == []
    assert result.reasons == ("gate_or_graph_failure:RuntimeError",)


def test_an_empty_allowlist_is_refused_before_any_adapter_is_used(tmp_path):
    from dataclasses import replace
    from app.governance import build_policy
    adapter = UnavailableAdapter()
    with pytest.raises(GovernanceConfigError):
        GovernedActionService(recorder(tmp_path), policy=replace(build_policy(), allowed_actions=frozenset()), adapter=adapter)
