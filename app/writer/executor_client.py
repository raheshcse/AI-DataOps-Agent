"""The Gateway worker's side of the separate writer executor: a ``WriteAdapter`` that runs the restricted executor as a child
process under the writer identity (the owner's launcher command). The worker holds the grant SIGNING key, approvals and the
ledger; the executor holds only the grant PUBLIC key. The worker never connects to SQL Server for writing.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from dataclasses import asdict
from typing import Any, Callable, Mapping, Sequence

from app.gateway.environments import WriteTarget
from app.gateway.execution import ExecutionBudget, ExecutorResult, GrantRejected, StatementPlan, WriterUnavailable
from app.gateway.real import RealWritePrerequisites
from app.writer.executor import ACTIVATION_ENV, CHILD_ENV_NAMES, PUBLIC_KEY_ENV

GRACE_SECONDS = 2.0


class ExecutorProcessAdapter:
    def __init__(self, *, command: Sequence[str], prerequisites: RealWritePrerequisites, targets: Sequence[WriteTarget],
                 child_env: Mapping[str, str], activation: str = "", public_key: str = "",
                 spawn: Callable[..., Any] = subprocess.Popen) -> None:
        self.command, self.prerequisites, self.targets = list(command), prerequisites, tuple(targets)
        self.activation, self.public_key, self._spawn = (activation or "").strip(), (public_key or "").strip(), spawn
        self.identity = prerequisites.writer_identity or "writer-unconfigured"
        self._env = {k: v for k, v in child_env.items() if k in CHILD_ENV_NAMES and v}
        self._env[ACTIVATION_ENV] = self.activation
        self._env[PUBLIC_KEY_ENV] = self.public_key

    def readiness(self) -> tuple[str, ...]:
        out = list(self.prerequisites.missing())
        if not self.command:
            out.append("writer_executor_not_configured")
        if not self.public_key:
            out.append("grant_public_key_not_configured")
        if not self.activation:
            out.append("real_writer_not_activated")
        return tuple(out)

    def apply(self, grant: Mapping[str, Any], plan: StatementPlan, *, redeem: Callable[[str], bool],
              budget: ExecutionBudget) -> ExecutorResult:
        if self.readiness():
            raise WriterUnavailable("writer_not_ready")
        body = asdict(plan)
        body["key_values"] = list(plan.key_values)
        request = {"grant": dict(grant), "plan": body,
                   "budget": {"total_seconds": budget.total_seconds, "lock_timeout_seconds": budget.lock_timeout_seconds}}
        try:
            proc = self._spawn(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                               shell=False, env=self._env)
        except OSError as exc:
            raise WriterUnavailable("writer_executor_start_failed") from exc
        lines: "queue.Queue[str | None]" = queue.Queue()

        def pump() -> None:
            try:
                for line in proc.stdout:  # type: ignore[union-attr]
                    lines.put(line)
            finally:
                lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        redeemed = False
        deadline = time.monotonic() + budget.total_seconds + GRACE_SECONDS
        try:
            proc.stdin.write(json.dumps(request, default=str) + "\n")  # type: ignore[union-attr]
            proc.stdin.flush()  # type: ignore[union-attr]
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or budget.cancel.is_set():
                    return self._lost(proc, redeemed, "executor_timeout")
                try:
                    line = lines.get(timeout=min(remaining, 0.25))
                except queue.Empty:
                    continue
                if line is None:
                    return self._lost(proc, redeemed, "executor_exited")
                try:
                    msg = json.loads(line)
                except ValueError:
                    return self._lost(proc, redeemed, "executor_protocol_error")
                kind = msg.get("type")
                if kind == "redeem":
                    ok = bool(redeem(str(msg.get("grant_id", ""))))
                    redeemed = redeemed or ok
                    proc.stdin.write(json.dumps({"ok": ok}) + "\n")  # type: ignore[union-attr]
                    proc.stdin.flush()  # type: ignore[union-attr]
                elif kind == "rejected":
                    raise GrantRejected(str(msg.get("code", "grant_rejected")))
                elif kind == "unavailable":
                    raise WriterUnavailable(str(msg.get("code", "writer_unavailable")))
                elif kind == "result":
                    return self._result(msg, redeemed)
                else:
                    return self._lost(proc, redeemed, "executor_protocol_error")
        except (BrokenPipeError, OSError):
            return self._lost(proc, redeemed, "executor_pipe_failed")
        finally:
            self._stop(proc)

    def _result(self, msg: Mapping[str, Any], redeemed: bool) -> ExecutorResult:
        if not redeemed:                                   # a result without a redemption is not a write we authorised
            return ExecutorResult("unknown", 0, "executor_result_without_redemption", self.identity)
        status = str(msg.get("status"))
        identity = str(msg.get("identity", ""))
        if status not in ("committed", "rolled_back", "unknown") or identity != self.prerequisites.writer_identity:
            return ExecutorResult("unknown", 0, "executor_result_untrusted", self.identity)
        return ExecutorResult(status, int(msg.get("rows_affected", 0)), str(msg.get("reason", "")), identity,
                              str(msg.get("started_at", "")), str(msg.get("finished_at", "")))

    def _lost(self, proc: Any, redeemed: bool, reason: str) -> ExecutorResult:
        """The executor stopped answering. It is killed, which fences any COMMIT not yet sent. Before redemption nothing ran;
        after it the outcome is unknown (a COMMIT already sent cannot be recalled), never 'failed'."""
        self._stop(proc)
        if not redeemed:
            raise WriterUnavailable(reason)
        return ExecutorResult("unknown", 0, reason, self.identity)

    @staticmethod
    def _stop(proc: Any) -> None:
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 - best effort
            pass
