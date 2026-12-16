"""Phase 9.13: the Ecommerce guard could not connect through ``scripts.ecommerce_check --verify`` while ``scripts.check_database_identity`` could.

Root cause: ``--verify`` starts the Ecommerce MCP server as a child process, the MCP SDK hands a child only a short allow-list of environment variables, and the
child therefore resolved ``DB_SERVER=localhost`` (the default instance) instead of the configured named instance. The guard, its checks and its fixed target are untouched."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.agent.mcp_client import default_server_params
from app.db.child_env import FORWARDED_DB_SETTINGS, child_environment

ROOT = Path(__file__).resolve().parents[1]
SESSION = {
    "DB_SERVER": r"localhost\TESTINSTANCE", "DB_NAME": "dataops_ecommerce_demo", "DB_AUTH_MODE": "windows", "DB_DRIVER": "ODBC Driver 18 for SQL Server",
    "DB_ENCRYPT": "true", "DB_TRUST_SERVER_CERTIFICATE": "false", "DB_LOGIN_TIMEOUT_SECONDS": "5",
}


def load_diagnose():
    spec = importlib.util.spec_from_file_location("ecommerce_connection_diagnose_under_test", ROOT / "scripts" / "ecommerce_connection_diagnose.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_forwarded_variables_are_exactly_the_non_secret_connection_target_settings():
    assert set(FORWARDED_DB_SETTINGS) == {"DB_SERVER", "DB_NAME", "DB_AUTH_MODE", "DB_DRIVER", "DB_ENCRYPT", "DB_TRUST_SERVER_CERTIFICATE", "DB_LOGIN_TIMEOUT_SECONDS"}
    environ = {**SESSION, "DB_USER": "u", "DB_PASSWORD": "not-forwarded", "OPENAI_API_KEY": "sk-not-forwarded", "ECOMMERCE_SERVICE_ENABLED": "1",
               "ASSISTANT_EVENT_CODES_RATIFIED": "1", "PATH": "x", "DB_EXTRA": "x"}
    forwarded = child_environment(environ)
    assert forwarded == SESSION
    for secret in ("DB_USER", "DB_PASSWORD", "OPENAI_API_KEY", "ECOMMERCE_SERVICE_ENABLED", "ASSISTANT_EVENT_CODES_RATIFIED"):
        assert secret not in forwarded


def test_unset_and_empty_settings_are_not_forwarded_so_the_childs_own_defaults_and_env_file_still_apply():
    assert child_environment({}) == {}
    assert child_environment({"DB_SERVER": "", "DB_NAME": r"dataops_ecommerce_demo"}) == {"DB_NAME": "dataops_ecommerce_demo"}


def test_default_server_params_carries_the_environment_it_is_given_and_is_unchanged_without_one():
    params = default_server_params("app.mcp_server.ecommerce", env=child_environment(SESSION))
    assert params.env == SESSION and params.args == ["-m", "app.mcp_server.ecommerce"] and params.command == sys.executable
    assert default_server_params("app.mcp_server.ecommerce").env is None                    # the original behaviour for every existing caller
    assert default_server_params("app.mcp_server.ecommerce", env={}).env is None


def _child_settings(env: dict[str, str], cwd: Path) -> dict[str, str]:
    code = ("import json; from app.config import get_settings as g; s=g(); "
            "print(json.dumps({k: str(getattr(s, k)) for k in ('db_server','db_auth_mode','db_driver','db_encrypt','db_trust_server_certificate','db_login_timeout_seconds')}))")
    done = subprocess.run([sys.executable, "-c", code], cwd=str(cwd), env={**env, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-300:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_child_started_the_way_the_mcp_sdk_starts_it_resolves_the_configured_server_only_with_the_fix(tmp_path):
    """Real subprocesses and the real Settings. ``tmp_path`` has no .env, as on the service account, which cannot read the API's .env."""
    from mcp.client.stdio import get_default_environment

    session = _child_settings({**SESSION, **get_default_environment()}, tmp_path)
    assert session["db_server"] == r"localhost\TESTINSTANCE"
    before = _child_settings(dict(get_default_environment()), tmp_path)                       # the old launch: SDK allow-list only
    assert before["db_server"] == "localhost" and before != session                          # the reproduced defect: the default instance
    params = default_server_params("app.mcp_server.ecommerce", env=child_environment(SESSION))
    now = _child_settings({**get_default_environment(), **(params.env or {})}, tmp_path)     # the launch as the scripts now do it
    assert now == session


@pytest.mark.parametrize("script", ["ecommerce_check.py", "ecommerce_live_validate.py"])
def test_the_live_scripts_launch_the_ecommerce_server_with_the_forwarded_settings(script):
    text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
    assert "from app.db.child_env import child_environment" in text
    assert 'default_server_params(MODULE, env=child_environment())' in text or 'default_server_params("app.mcp_server.ecommerce", env=child_environment())' in text


def test_the_guard_and_the_agent_package_were_not_touched_to_make_this_work():
    for guarded in ("guard.py", "target.py"):
        text = (ROOT / "app" / "ecommerce" / guarded).read_text(encoding="utf-8")
        assert "child_env" not in text and "child_environment" not in text
    agent_source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "app" / "agent").glob("*.py"))
    assert "import os" not in agent_source and "os.environ" not in agent_source            # the agent package still cannot read the environment
    guard = (ROOT / "app" / "ecommerce" / "guard.py").read_text(encoding="utf-8")
    assert 'engine_factory(settings, database=ECOMMERCE_DATABASE, admin=False)' in guard and "assert_local_target(settings)" in guard


# --- the diagnostic -------------------------------------------------------------------------------------------------------------------------------------------

class PyodbcLike(Exception):
    pass


class Wrapped(Exception):
    def __init__(self, orig):
        super().__init__("(pyodbc.OperationalError) wrapped")
        self.orig = orig


def test_the_diagnostic_extracts_class_sqlstate_and_native_code_and_scrubs_secrets():
    diagnose = load_diagnose()
    inner = PyodbcLike("08001", "[08001] [Microsoft][ODBC Driver 18 for SQL Server]Named Pipes Provider: Could not open a connection to SQL Server [2].  (2) (SQLDriverConnect); PWD=hunter2;")
    d = diagnose.describe_exception(Wrapped(inner))
    assert d["exception"] == "PyodbcLike" and d["sqlstate"] == "08001"
    inner2 = PyodbcLike("28000", "[28000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Login failed for user 'X'. (18456) (SQLDriverConnect)")
    d2 = diagnose.describe_exception(inner2)
    assert d2["sqlstate"] == "28000" and d2["native_code"] == 18456
    leaky = PyodbcLike("08001", "DRIVER={x};SERVER=s;PWD=hunter2;UID=bob;Trusted_Connection=yes (53)")
    assert "hunter2" not in json.dumps(diagnose.describe_exception(leaky)) and "bob" not in json.dumps(diagnose.describe_exception(leaky))


def test_the_diagnostic_worker_uses_the_guards_exact_call_and_reports_failure_and_success(monkeypatch):
    diagnose = load_diagnose()
    from app.config import get_settings

    for k, v in SESSION.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    calls = []

    class Engine:
        def connect(self):
            return self

        def close(self):
            calls.append("close")

        def dispose(self):
            calls.append("dispose")

    def good(settings, **kwargs):
        calls.append(kwargs)
        return Engine()

    def bad(settings, **kwargs):
        calls.append(kwargs)
        raise PyodbcLike("08001", "[08001] [Microsoft][ODBC Driver 18 for SQL Server]Named Pipes Provider: Could not open a connection to SQL Server [2].  (2) (SQLDriverConnect)")

    try:
        ok = diagnose.worker(True, good)
        assert ok["connected"] is True and ok["db_server"] == r"localhost\TESTINSTANCE" and ok["target_database"] == "dataops_ecommerce_demo"
        assert calls[0] == {"database": "dataops_ecommerce_demo", "admin": False} and "close" in calls and "dispose" in calls
        failed = diagnose.worker(True, bad)
        assert failed["connected"] is False and failed["failure"]["sqlstate"] == "08001" and failed["failure"]["native_code"] == 2
        assert "connected" not in diagnose.worker(False, bad)                                  # without --connect nothing is attempted
    finally:
        get_settings.cache_clear()


def test_the_diagnostic_never_runs_sql_or_prints_connection_material():
    text = (ROOT / "scripts" / "ecommerce_connection_diagnose.py").read_text(encoding="utf-8")
    for forbidden in (".execute(", "text(", "SELECT ", "INSERT ", "GRANT ", "CREATE ", "db_password", "get_secret_value", "build_odbc_connection_string", "TrustServerCertificate=yes"):
        assert forbidden not in text, forbidden
    assert "guard import" not in text and "verified_ecommerce_connection" not in text      # it reports; it does not wrap or bypass the guard
