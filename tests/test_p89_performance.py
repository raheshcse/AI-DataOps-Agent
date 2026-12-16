"""Phase 8.9: performance guard rails. Bounds are deliberately generous (shared CI machines); real measurements are produced by
``scripts/measure_assistant_performance.py`` and recorded in docs/implementation/phase-8/measurements/."""

from __future__ import annotations

import statistics
import time

from app.assistant_gov import registry as reg
from dashboard.assistant.dispatcher import GovernedDispatcher
from tests.assistant_gov_support import FakePlatform, api, ratified, stack  # noqa: F401


def median_ms(fn, n):
    out = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t) * 1000)
    return statistics.median(out)


def test_registry_lookup_and_validation_are_effectively_free():
    assert median_ms(lambda: reg.get("incident.read"), 2000) < 0.5
    assert median_ms(lambda: reg.validate_args(reg.get("incident.read"), {"incident_id": "INC-1"}), 2000) < 0.5


def test_a_full_governed_dispatch_stays_well_under_a_second(stack):
    clock = [0.0]
    stack.gov.clock = lambda: clock[0]
    d = GovernedDispatcher(FakePlatform(stack.gov))

    def one():
        clock[0] += 61
        assert d.invoke("pipeline.list", {}).allowed
    assert median_ms(one, 25) < 750


def test_the_result_size_bound_is_cheap_even_near_the_limit():
    cap = reg.get("incident.list")
    big = {"items": [{"k": "v" * 40} for _ in range(1500)]}
    assert median_ms(lambda: reg.bound_result(cap, big), 100) < 50


def test_concurrency_slots_are_released_after_completion_and_after_failure(stack):
    from dashboard.http_core import Problem, Result
    clock = [0.0]
    stack.gov.clock = lambda: clock[0]
    stack.api.new_incident()
    inc = stack.api.get("/incidents", "reader").json()["items"][0]["incident_id"]
    for outcome in (Result(data={}), Result(problem=Problem(kind="timeout", message="t"))):
        clock[0] += 100
        d = GovernedDispatcher(FakePlatform(stack.gov, replies={"investigation.start": outcome}))
        assert d.invoke("investigation.start", {"incident_id": inc}).allowed
    clock[0] += 100
    assert GovernedDispatcher(FakePlatform(stack.gov)).invoke("investigation.start", {"incident_id": inc}).allowed   # no leaked slot
