"""The Gateway worker and ledger-degraded mode from the command line (Phase 7 milestones 7.5 and 7.7). Deliberately not
HTTP routes: starting execution is the Gateway worker's job, and ending degraded mode is a governance-authority act.

    python -m app.gateway.cli status        # mode, chain verification, outbox depth, writer/verifier readiness
    python -m app.gateway.cli drain         # publish pending outbox events, oldest first, if the ledger verifies
    python -m app.gateway.cli run-approved  # one worker pass over APPROVED database updates (re-checks everything)
    python -m app.gateway.cli worker [--interval 5] [--max-passes N]
                                            # the Gateway worker: repeats run-approved. APPROVED operations are the durable queue
    python -m app.gateway.cli resolve-uncertain OPERATION_ID --outcome failed|succeeded [--note TEXT]
                                            # a recovery_admin closes an UNCERTAIN operation, only if a fresh independent
                                            # read-only verification supports the claim (token asked for, not echoed)
    python -m app.gateway.cli recover       # end degraded mode: asks for a governance_authority token (not echoed)

While the real writer and verifier are not approved, ``run-approved`` can only BLOCK (``writer_unavailable``): nothing is
spent and nothing is written.

``recover`` succeeds only if the token holds the governance permission, the ledger verifies and the outbox drains to
zero. It then records EV-33 (ledger_recovered). The token is read with getpass and never printed or logged.
"""

from __future__ import annotations

import asyncio
import getpass
import json
import sys
import time

from app.gateway.execution import ResolutionRefused
from app.gateway.ledger_service import RecoveryRefused
from app.services.container import build_services


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "status"
    services = build_services()
    if services.gateway is None:
        print(json.dumps({"error": "gateway_unavailable", "reason": services.notes.get("gateway") or "approvals_not_configured"}))
        return 2
    ledger = services.gateway.ledger
    if command == "status":
        status = ledger.status()
        status.update(writer_reasons=list(services.gateway.writer_readiness),
                      verifier_reasons=list(services.gateway.verifier_readiness),
                      write_targets_approved=len(services.gateway.registry.write_targets))
        print(json.dumps(status, indent=2, default=str))
        return 0
    if command == "drain":
        report = ledger.drain()
        print(json.dumps(report.__dict__, indent=2))
        return 0 if report.remaining == 0 else 1
    if command == "run-approved":
        outcomes = asyncio.run(services.gateway.execution.run_approved(triggered_by="gateway-worker"))
        print(json.dumps([o.as_dict() for o in outcomes], indent=2))
        return 0
    if command == "worker":
        return _worker(services, args[1:])
    if command == "resolve-uncertain":
        return _resolve(services, args[1:])
    if command == "recover":
        token = getpass.getpass("governance_authority token: ")
        try:
            print(json.dumps(ledger.recover(token), indent=2))
        except RecoveryRefused as exc:
            print(json.dumps({"refused": exc.code}))
            return 1
        return 0
    print(__doc__)
    return 2


def _option(args: list[str], name: str, default: str | None = None) -> str | None:
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


def _worker(services, args: list[str]) -> int:
    """Poll for APPROVED database updates and run each through the full protected path (``run_approved`` re-checks everything:
    approval, digest, policy, target, VSL gates, claim, grant). It never retries an execution, never reads request data, and an
    operation that cannot run is blocked or left to expire. The interval and number of passes are bounded."""
    try:
        interval = min(max(float(_option(args, "--interval", "5") or 5), 1.0), 300.0)
        passes = int(_option(args, "--max-passes", "0") or 0)
    except ValueError:
        print(json.dumps({"error": "bad_arguments"}))
        return 2
    done = 0
    try:
        while True:
            outcomes = asyncio.run(services.gateway.execution.run_approved(triggered_by="gateway-worker"))
            print(json.dumps([o.as_dict() for o in outcomes]), flush=True)
            done += 1
            if passes and done >= passes:
                return 0
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def _resolve(services, args: list[str]) -> int:
    operation_id = args[0] if args and not args[0].startswith("--") else ""
    outcome = _option(args, "--outcome")
    if not operation_id or outcome not in ("failed", "succeeded"):
        print(json.dumps({"error": "usage", "detail": "resolve-uncertain OPERATION_ID --outcome failed|succeeded [--note TEXT]"}))
        return 2
    token = getpass.getpass("recovery_admin token: ")
    try:
        result = services.gateway.execution.resolve_uncertain(operation_id, credential=token, outcome=outcome,
                                                              note=_option(args, "--note", "") or "")
    except ResolutionRefused as exc:
        print(json.dumps({"refused": exc.code}))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
