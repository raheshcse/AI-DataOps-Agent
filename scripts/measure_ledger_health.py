"""Phase 8.6: measure the cost of ``LedgerService.healthy()`` (a full-chain verify) at 10,000 and 100,000 entries.

Uses a TEMPORARY local JSONL ledger (no fsync, no SQL Server, no network). Reports wall-clock only; numbers depend on the machine.
Usage: python -m scripts.measure_ledger_health [10000 100000]
"""

from __future__ import annotations

import json
import platform
import sys
import tempfile
import time
from pathlib import Path

from app.governance.ledger import GovernanceRecorder, open_ledger
from app.governance.ledger_port import RecorderLedgerPort


def measure(count: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        recorder = GovernanceRecorder(open_ledger(Path(tmp) / "ledger.jsonl", fsync=False))
        port = RecorderLedgerPort(recorder)
        t0 = time.perf_counter()
        for i in range(count):
            recorder.monitor(decision_id=f"d{i % 997}", drift=False, event="EV-A01", event_id=f"evt-{i:08d}", capability_id="pipeline.list")
        build = time.perf_counter() - t0
        runs = []
        for _ in range(3):
            t = time.perf_counter()
            ok = port.verify().ok
            runs.append(time.perf_counter() - t)
            assert ok
        return {"entries": count, "build_seconds": round(build, 2), "verify_seconds": [round(r, 3) for r in runs],
                "verify_median_seconds": round(sorted(runs)[1], 3)}


if __name__ == "__main__":
    sizes = [int(a) for a in sys.argv[1:]] or [10_000, 100_000]
    out = {"python": platform.python_version(), "machine": platform.machine(), "results": [measure(n) for n in sizes]}
    print(json.dumps(out, indent=2))
