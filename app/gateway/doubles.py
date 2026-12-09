"""TEST DOUBLES for governed execution and independent verification (Phase 7 milestones 7.5 and 7.6).

Nothing here touches a database, a file, a network or a credential. ``SimulatedTargetDatabase`` is an in-memory table.
``SimulatedWriteAdapter`` plays the WriterExecutor and ``SimulatedReadOnlyVerifier`` plays the independent verifier, each
with its own identity and its own handle on the table (the verifier's handle has no write method).

These classes exist so the governed lifecycle can be built and tested end to end while the real writer identity, SQL
grants, write target (F1 to F3, D12) and verifier identity (F4) are not approved. The application container NEVER wires
them (a static test enforces this); it wires ``app.gateway.real`` instead, which refuses to run.

Fault injection (``mode``) lets tests reproduce every outcome in Phase 6 document 6 §7 and §8:
``normal``, ``error_before_commit``, ``lost_after_commit``, ``crash_after_redeem``, ``partial``,
``claim_success_no_effect`` (a lying executor) and ``slow`` (exceeds the time budget). Verifier modes: ``normal``,
``unavailable``, ``flaky:<n>`` (unavailable n times, then normal), ``lying_pass`` (claims success without reading).
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from app.gateway.execution import ExecutionBudget, ExecutorResult, GrantRejected, GrantSigner, StatementPlan
from app.gateway.verification import (FAILED, PASSED, TargetRef, VerificationRequest, VerifierReport, VerifierUnavailable,
                                      row_digest)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class SimulatedTargetDatabase:
    """TEST DOUBLE: one in-memory table keyed by the text form of its key column."""

    def __init__(self, target: TargetRef, key_column: str, rows: Mapping[str, Mapping[str, Any]]) -> None:
        self.target, self.key_column = target, key_column
        self._rows: dict[str, list[dict[str, Any]]] = {k: [dict(v)] for k, v in rows.items()}
        self._lock = threading.Lock()
        self.commits = 0

    def snapshot(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return copy.deepcopy(self._rows)

    def interfere(self, key: str, field: str, value: Any) -> None:
        """Another writer changes a row (for mismatch and expected-before tests)."""
        with self._lock:
            for row in self._rows.get(key, []):
                row[field] = value

    def duplicate(self, key: str) -> None:
        with self._lock:
            self._rows.setdefault(key, []).append(dict(self._rows[key][0]))

    # The writer's transaction: copy, change, then swap in atomically (or not at all).
    def _transaction(self, change: Callable[[dict[str, list[dict[str, Any]]]], None]) -> None:
        with self._lock:
            work = copy.deepcopy(self._rows)
            change(work)
            self._rows = work
            self.commits += 1

    def _read(self, keys: tuple[str, ...]) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return {k: copy.deepcopy(self._rows.get(k, [])) for k in keys}


class _Rollback(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class SimulatedWriteAdapter:
    """TEST DOUBLE of the WriterExecutor: verifies the sealed grant and the plan digest, redeems the grant, applies the plan
    in one all-or-nothing transaction with an expected-before predicate and a row-count check, and reports a typed result."""

    def __init__(self, db: SimulatedTargetDatabase, signer: GrantSigner, *, identity: str = "svc-dataops-writer-sim",
                 mode: str = "normal", delay_seconds: float = 0.0) -> None:
        self.db, self.signer, self.identity, self.mode, self.delay = db, signer, identity, mode, delay_seconds
        self.applied: list[str] = []

    def readiness(self) -> tuple[str, ...]:
        return ()

    def apply(self, grant: Mapping[str, Any], plan: StatementPlan, *, redeem: Callable[[str], bool],
              budget: ExecutionBudget) -> ExecutorResult:
        if not self.signer.verify(grant):
            raise GrantRejected("grant_seal_invalid")
        if grant.get("plan_digest") != plan.digest:
            raise GrantRejected("plan_digest_mismatch")
        if plan.target != self.db.target or plan.key_column != self.db.key_column:
            raise GrantRejected("live_target_mismatch")  # ENV-005: the connection is not the approved target
        if not redeem(str(grant["grant_id"])):
            raise GrantRejected("grant_not_redeemable")
        started = _now()
        if self.mode == "crash_after_redeem":
            raise RuntimeError("simulated executor crash after redeeming the grant")
        if self.mode == "slow" or self.delay:
            time.sleep(self.delay or budget.total_seconds + 1)
        if self.mode == "error_before_commit":
            return ExecutorResult("rolled_back", 0, "statement_error", self.identity, started, _now())
        if self.mode == "claim_success_no_effect":
            return ExecutorResult("committed", len(plan.key_values), "ok", self.identity, started, _now())
        keys = plan.key_values[:1] if self.mode == "partial" else plan.key_values

        def change(rows: dict[str, list[dict[str, Any]]]) -> None:
            for key in plan.key_values:
                found = rows.get(key, [])
                if len(found) != 1:
                    raise _Rollback("key_not_unique_or_missing")
                if any(found[0].get(f) != v for f, v in plan.expected_before[key].items()):
                    raise _Rollback("expected_before_mismatch")
            for key in keys:
                rows[key][0].update(plan.new_values)

        try:
            self.db._transaction(change)  # noqa: SLF001 - the writer's own handle on the double
        except _Rollback as exc:
            return ExecutorResult("rolled_back", 0, exc.code, self.identity, started, _now())
        self.applied.append(str(grant["grant_id"]))
        if self.mode == "lost_after_commit":
            raise ConnectionError("simulated connection loss after COMMIT")
        return ExecutorResult("committed", len(keys), "ok", self.identity, started, _now())


class SimulatedReadOnlyVerifier:
    """TEST DOUBLE of the independent read-only verifier. It reads the table on its own handle, never writes, and never
    sees the writer's result: it compares what it reads with the EXPECTED state the Gateway gives it."""

    def __init__(self, db: SimulatedTargetDatabase, *, identity: str = "svc-dataops-verifier-sim", mode: str = "normal") -> None:
        self.db, self.identity, self.mode = db, identity, mode
        self.calls = 0

    def readiness(self) -> tuple[str, ...]:
        return ("verifier_identity_not_approved",) if self.mode == "not_ready" else ()

    def _maybe_unavailable(self) -> None:
        self.calls += 1
        if self.mode == "unavailable":
            raise VerifierUnavailable("verifier_connection_failed")
        if self.mode.startswith("flaky:") and self.calls <= int(self.mode.split(":", 1)[1]):
            raise VerifierUnavailable("verifier_timeout")

    def probe(self, target: TargetRef, key_column: str, keys: tuple[str, ...], permitted: frozenset[str]) -> dict[str, str]:
        if target != self.db.target:
            raise VerifierUnavailable("verifier_target_mismatch")
        rows = self.db._read(keys)  # noqa: SLF001 - the verifier's read-only handle
        return {k: (row_digest({c: v for c, v in found[0].items() if c not in permitted}) if len(found) == 1 else "missing")
                for k, found in rows.items()}

    def check(self, request: VerificationRequest) -> VerifierReport:
        self._maybe_unavailable()
        if self.mode == "lying_pass":
            return VerifierReport(PASSED, (), "0" * 64, len(request.keys), self.identity, "applied", _now())
        if request.target != self.db.target:
            raise VerifierUnavailable("verifier_target_mismatch")
        permitted = frozenset(request.expected_after)
        rows = self.db._read(request.keys)  # noqa: SLF001
        findings: list[str] = []
        applied = absent = 0
        image: list[Any] = []
        for key in request.keys:
            found = rows.get(key, [])
            if len(found) != 1:
                findings.append("key_missing" if not found else "key_duplicated")
                continue
            row = found[0]
            now_values = {f: row.get(f) for f in permitted}
            other = row_digest({c: v for c, v in row.items() if c not in permitted})
            image.append([key, now_values, other])
            if now_values == dict(request.expected_after):
                applied += 1
            elif now_values == dict(request.expected_before.get(key, {})):
                absent += 1
                findings.append("field_not_updated")
            else:
                findings.append("field_unexpected_value")
            if other != request.other_digest_before.get(key):
                findings.append("other_columns_changed")
        effect = ("applied" if applied == len(request.keys) else "absent" if absent == len(request.keys)
                  else "partial" if applied else "other")
        digest = hashlib.sha256(json.dumps(image, sort_keys=True, default=str).encode()).hexdigest()
        status = PASSED if not findings else FAILED
        return VerifierReport(status, tuple(dict.fromkeys(findings)), digest, len(request.keys), self.identity, effect, _now())
