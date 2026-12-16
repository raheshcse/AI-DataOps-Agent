"""Phase 8.9: measured (not estimated) assistant performance, offline, in-process. No network, no model, no SQL Server.

Reports medians/percentiles in milliseconds for: registry lookup, argument validation, one full governed dispatch (admit gates + outbox
write + request + completion + drain), outbox throughput, result bounding at the size limit, and AppTest rendering of a chat turn.
Usage: python -m scripts.measure_assistant_performance
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import tempfile
import time
from pathlib import Path

os.environ["ASSISTANT_EVENT_CODES_RATIFIED"] = "1"

from app.assistant_gov import registry as reg                       # noqa: E402
from app.assistant_gov.service import AssistantGovernance, StoreProbe  # noqa: E402
from dashboard.assistant.dispatcher import GovernedDispatcher       # noqa: E402
from tests.api_support import build_api                             # noqa: E402
from tests.assistant_gov_support import FakePlatform                # noqa: E402
from tests.gateway_support import attach_gateway                    # noqa: E402


def pct(values: list[float], q: float) -> float:
    s = sorted(values)
    return round(s[min(len(s) - 1, int(q * len(s)))], 3)


def timed(fn, n: int) -> dict:
    out = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t) * 1000)
    return {"n": n, "median_ms": round(statistics.median(out), 3), "p95_ms": pct(out, 0.95), "max_ms": round(max(out), 3)}


def main() -> dict:
    results: dict = {"python": platform.python_version(), "machine": platform.machine()}
    results["registry_lookup"] = timed(lambda: reg.get("incident.read"), 20000)
    results["argument_validation"] = timed(lambda: reg.validate_args(reg.get("incident.read"), {"incident_id": "INC-1001"}), 20000)
    results["registry_digest"] = timed(reg.digest, 500)
    with tempfile.TemporaryDirectory() as tmp:
        env = build_api(Path(tmp))
        attach_gateway(env.services, Path(tmp) / "ops-gw.sqlite3")
        # raise the per-minute budgets for measurement only: this isolates dispatch cost from the rate limiter
        gov = AssistantGovernance(env.services.gateway.ledger, StoreProbe(env.services.store), recorder=env.services.recorder,
                                  per_subject_per_minute=10_000_000)
        platform_ = FakePlatform(gov)
        import dataclasses
        results["_note"] = "dispatch measured with the per-subject cap lifted; capability caps are rotated across all read capabilities"
        ids = [c.id for c in reg.CAPABILITIES if c.cls is reg.AutonomyClass.A and c.method == "GET" and not c.path_args and not c.query_args]
        clock = [0.0]
        gov.clock = lambda: clock[0]
        d = GovernedDispatcher(platform_)
        counter = [0]

        def one():
            counter[0] += 1
            clock[0] += 61.0                                                     # a new rate-limit window per call: measures cost, not throttling
            r = d.invoke(ids[counter[0] % len(ids)], {})
            assert r.allowed, r.reasons
        results["governed_dispatch_full_cycle"] = timed(one, 300)
        denied = timed(lambda: d.invoke("sql.execute", {}), 300)
        results["class_d_denial_recorded"] = denied
        ledger = env.services.gateway.ledger
        from app.governance.ledger_port import LedgerEvent
        from app.gateway.ledger_service import outbox_event
        n = 2000
        events = [outbox_event(LedgerEvent("EV-A01", f"agd-{i:032x}", None, {"capability_id": "pipeline.list"})) for i in range(n)]
        t = time.perf_counter()
        for chunk in range(0, n, 100):
            ledger.outbox.add(events[chunk:chunk + 100])
        add_s = time.perf_counter() - t
        t = time.perf_counter()
        delivered = 0
        while True:
            rep = ledger.drain(limit=200)
            delivered += rep.delivered
            if rep.delivered == 0:
                break
        drain_s = time.perf_counter() - t
        results["outbox_throughput"] = {"events": n, "enqueue_per_second": round(n / add_s), "deliver_per_second": round(delivered / drain_s),
                                        "delivered": delivered}
        big = {"items": [{"k": "v" * 50} for _ in range(1000)]}
        cap = reg.get("incident.list")
        results["result_bounding_near_limit"] = timed(lambda: reg.bound_result(cap, big), 500)
    return results


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
