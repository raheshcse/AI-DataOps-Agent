"""Diagnose why the Ecommerce guard cannot connect when the identity check can (read-only; Phase 9.13).

    python -m scripts.ecommerce_connection_diagnose              # compare the settings only; no connection is made
    python -m scripts.ecommerce_connection_diagnose --connect    # also OPEN (and close) one connection per scenario; no SQL statement is run

``python -m scripts.ecommerce_check --verify`` does not connect in its own process: it starts the Ecommerce MCP server as a CHILD process, and the MCP SDK gives a child only a
short allow-list of environment variables. This script shows the non-secret connection target each of three launches resolves:
  session       this process, exactly as ``scripts.check_database_identity`` sees it
  child-before  the child as it was launched before the fix (SDK allow-list only: your DB_* variables are NOT inherited)
  child-now     the child as ``scripts.ecommerce_check`` launches it now (``app.db.child_env.child_environment()`` forwarded)
With ``--connect`` each scenario opens one connection through the same engine factory and arguments the guard uses (``database=<fixed Ecommerce database>``, ``admin=False``) and
reports the ORIGINAL failure the guard withholds: exception class, SQLSTATE, native ODBC code and a redacted first line. No password, connection string or key is ever printed;
no SQL runs; nothing is created, changed or granted. It does not modify or bypass the guard. Exit code 0 when ``child-now`` resolves the same target as ``session`` (and, with
``--connect``, every scenario that was expected to connect did), 1 otherwise, 2 for a usage problem.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
SHOWN = ("db_server", "db_auth_mode", "db_driver", "db_encrypt", "db_trust_server_certificate", "db_login_timeout_seconds")  # non-secret; db_name is irrelevant (the guard fixes its target)


def describe_exception(exc: BaseException, redact: Callable[[str], str] | None = None) -> dict[str, Any]:
    """Class, SQLSTATE, native code and a redacted first line of a driver error. Never the connection string."""
    inner = getattr(exc, "orig", None) or exc
    text = str(inner)
    args = getattr(inner, "args", ()) or ()
    state = args[0] if args and isinstance(args[0], str) and re.fullmatch(r"[0-9A-Z]{5}", args[0]) else None
    if state is None:
        m = re.search(r"\[([0-9A-Z]{5})\]", text)
        state = m.group(1) if m else None
    native = re.search(r"\((-?\d{1,10})\)", text)
    first = text.strip().splitlines()[0] if text.strip() else type(inner).__name__
    first = re.sub(r"(?i)(pwd|password|uid)\s*=\s*[^;\s]+", r"\1=***", first)
    if redact is not None:
        first = redact(first)
    return {"exception": type(inner).__name__, "sqlstate": state, "native_code": int(native.group(1)) if native else None, "message": first[:240]}


def worker(connect: bool, engine_factory: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Runs INSIDE a scenario's process: report the settings it resolves and, when asked, whether a connection opens."""
    from app.config import get_settings
    from app.core.logging import redact
    from app.db.connection import is_local_server, make_engine
    from app.ecommerce.target import ECOMMERCE_DATABASE

    factory = engine_factory or make_engine
    s = get_settings()
    out: dict[str, Any] = {k: str(getattr(s, k)) for k in SHOWN}
    out["target_database"] = ECOMMERCE_DATABASE
    out["server_is_local"] = is_local_server(s.db_server)
    if connect:
        engine = conn = None
        try:
            engine = factory(s, database=ECOMMERCE_DATABASE, admin=False)  # the guard's exact call
            conn = engine.connect()
            out["connected"] = True
        except Exception as exc:  # noqa: BLE001 - the point is to report it
            out["connected"] = False
            out["failure"] = describe_exception(exc, redact)
        finally:
            for closer in (conn and conn.close, engine and engine.dispose):
                try:
                    if closer:
                        closer()
                except Exception:  # noqa: BLE001
                    pass
    return out


def scenario_environments(session: Mapping[str, str] | None = None) -> dict[str, dict[str, str]]:
    from mcp.client.stdio import get_default_environment

    from app.agent.mcp_client import default_server_params

    session_env = dict(os.environ if session is None else session)
    base_child = get_default_environment()
    return {
        "session": session_env,
        "child-before": dict(base_child),
        "child-now": {**base_child, **(default_server_params("app.mcp_server.ecommerce", env=_forwarded(session_env)).env or {})},
    }


def _forwarded(session_env: Mapping[str, str]) -> dict[str, str]:
    from app.db.child_env import child_environment

    return child_environment(session_env)


def run_scenario(env: Mapping[str, str], connect: bool) -> dict[str, Any]:
    cmd = [sys.executable, "-m", "scripts.ecommerce_connection_diagnose", "--worker"] + (["--connect"] if connect else [])
    done = subprocess.run(cmd, cwd=str(ROOT), env=dict(env), capture_output=True, text=True, timeout=90)
    lines = [l for l in done.stdout.splitlines() if l.startswith("{")]
    if done.returncode != 0 or not lines:
        return {"error": f"the scenario process failed (exit {done.returncode})"}
    return json.loads(lines[-1])


def differences(reference: Mapping[str, Any], other: Mapping[str, Any]) -> list[str]:
    return [k for k in SHOWN if reference.get(k) != other.get(k)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.ecommerce_connection_diagnose", description=__doc__.splitlines()[0])
    ap.add_argument("--connect", action="store_true", help="open and close one connection per scenario (no SQL is run)")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.worker:
        print(json.dumps(worker(args.connect)))
        return 0
    results = {name: run_scenario(env, args.connect) for name, env in scenario_environments().items()}
    for name, r in results.items():
        if "error" in r:
            print(f"{name:13} {r['error']}")
            continue
        print(f"{name:13} server={r['db_server']}  auth={r['db_auth_mode']}  driver={r['db_driver']}  encrypt={r['db_encrypt']}  trust_cert={r['db_trust_server_certificate']}  "
              f"login_timeout={r['db_login_timeout_seconds']}  target_database={r['target_database']}  local={r['server_is_local']}")
        if args.connect:
            if r.get("connected"):
                print(f"{'':13} connection: OPENED and closed (no SQL run)")
            else:
                f = r.get("failure", {})
                print(f"{'':13} connection: FAILED  {f.get('exception')}  SQLSTATE={f.get('sqlstate')}  native={f.get('native_code')}  {f.get('message')}")
    session, before, now = (results[k] for k in ("session", "child-before", "child-now"))
    if "error" in session or "error" in now:
        print("VERDICT: a scenario could not run; nothing is concluded.")
        return 1
    drift_before = differences(session, before) if "error" not in before else ["(not run)"]
    drift_now = differences(session, now)
    print(f"child-before differs from session in: {', '.join(drift_before) or 'nothing'}")
    print(f"child-now differs from session in:    {', '.join(drift_now) or 'nothing'}")
    ok = not drift_now and (not args.connect or session.get("connected") == now.get("connected") is True)
    print("VERDICT: " + ("the child resolves the same target as your session." if ok else "the child does NOT resolve the same target / connect as your session."))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
