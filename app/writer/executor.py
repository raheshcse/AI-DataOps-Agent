"""The restricted writer EXECUTOR: a separate process that runs under the dedicated writer Windows identity.

``python -m app.writer.executor`` reads ONE request line on stdin (grant, statement plan, budget), verifies the grant with the
PUBLIC key only, and runs the existing :class:`~app.writer.sqlserver.SqlServerWriteAdapter`. It never receives SQL text, the
approval signing key, the grant SIGNING key, ledger access or any database credential (Windows integrated authentication only).

Protocol, one JSON object per line, child to parent on stdout:
  {"type": "redeem", "grant_id": ...}   asks the parent to spend the single-use grant; the parent answers {"ok": true|false}
  {"type": "result", ...}               the typed ExecutorResult
  {"type": "rejected", "code": ...}     refused BEFORE redemption: nothing ran
  {"type": "unavailable", "code": ...}  cannot run at all: nothing ran
Anything else, a crash or a closed pipe is "unknown" to the parent once the grant has been redeemed.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import sys
from typing import Any, Mapping, TextIO

from app.gateway.environments import EnvironmentRegistry
from app.gateway.execution import (ExecutionBudget, GatewayConfigError, GrantRejected, GrantVerifier, StatementPlan, WriterUnavailable)
from app.gateway.real import RealWritePrerequisites
from app.writer.sqlserver import ACTIVATION_ENV, SqlServerSettings, SqlServerWriteAdapter, integrated_connect

log = logging.getLogger(__name__)
PUBLIC_KEY_ENV = "WRITER_GRANT_PUBLIC_KEY"

# The ONLY environment variables the parent hands to the executor. No key, token, database URL or ledger setting is among them.
CHILD_ENV_NAMES = ("WRITER_IDENTITY", "WRITER_SQL_GRANTS_APPROVAL", "WRITE_INFRASTRUCTURE_APPROVAL", "WRITE_TARGET_ALLOWLIST",
                   "GATEWAY_SQL_SERVER", "GATEWAY_SQL_DRIVER", ACTIVATION_ENV, PUBLIC_KEY_ENV, "SYSTEMROOT", "PATH", "PYTHONPATH")


def plan_from_json(body: Mapping[str, Any]) -> StatementPlan:
    return StatementPlan(str(body["template_id"]), str(body["environment_id"]), str(body["database"]), str(body["schema"]),
                         str(body["table"]), str(body["key_column"]), tuple(str(k) for k in body["key_values"]),
                         dict(body["new_values"]), {str(k): dict(v) for k, v in body["expected_before"].items()})


def build_adapter(environ: Mapping[str, str], connect=None) -> SqlServerWriteAdapter:
    try:
        public = base64.b64decode((environ.get(PUBLIC_KEY_ENV) or "").strip(), validate=True)
        verifier = GrantVerifier(public)
    except (binascii.Error, ValueError, GatewayConfigError) as exc:
        raise WriterUnavailable("grant_public_key_not_configured") from exc
    registry = EnvironmentRegistry.from_environ(environ)
    settings = SqlServerSettings.from_environ(environ)
    if connect is None and settings is not None:
        connect = integrated_connect(settings)
    prerequisites = RealWritePrerequisites.from_environ(environ, approved_targets=len(registry.write_targets))
    return SqlServerWriteAdapter(connect=connect, signer=verifier, targets=registry.write_targets, prerequisites=prerequisites,
                                 activation=environ.get(ACTIVATION_ENV, ""))


def run(stdin: TextIO, stdout: TextIO, environ: Mapping[str, str], connect=None) -> int:
    def send(obj: Mapping[str, Any]) -> None:
        stdout.write(json.dumps(obj, default=str) + "\n")
        stdout.flush()

    try:
        request = json.loads(stdin.readline())
        grant, plan, b = request["grant"], plan_from_json(request["plan"]), request["budget"]
        budget = ExecutionBudget(float(b["total_seconds"]), float(b["lock_timeout_seconds"]))
    except (ValueError, KeyError, TypeError):
        send({"type": "unavailable", "code": "executor_request_invalid"})
        return 2

    def redeem(grant_id: str) -> bool:
        send({"type": "redeem", "grant_id": grant_id})
        try:
            return json.loads(stdin.readline()).get("ok") is True
        except ValueError:
            return False

    try:
        adapter = build_adapter(environ, connect)
        r = adapter.apply(grant, plan, redeem=redeem, budget=budget)
    except GrantRejected as exc:
        send({"type": "rejected", "code": exc.code})
        return 1
    except WriterUnavailable as exc:
        send({"type": "unavailable", "code": exc.code})
        return 1
    except Exception as exc:  # noqa: BLE001 - after redemption this is an unknown outcome: the parent decides; no driver text
        log.info("executor failed", extra={"error": type(exc).__name__})
        send({"type": "error", "code": "executor_failed"})
        return 1
    send({"type": "result", "status": r.status, "rows_affected": r.rows_affected, "reason": r.reason, "identity": r.identity,
          "started_at": r.started_at, "finished_at": r.finished_at})
    return 0


if __name__ == "__main__":
    import os

    raise SystemExit(run(sys.stdin, sys.stdout, os.environ))
