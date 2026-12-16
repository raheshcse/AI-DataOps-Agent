"""Phase 9.3: the isolated release, its import closure, environment isolation, Windows scripts and the unchanged guard.

Windows identity, ACL and live-database behaviour are NOT tested here (see tests/test_p93_windows_acl.py, which only runs on Windows
with an explicit opt-in); nothing in this module connects to SQL Server."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_ecommerce_service_release as build  # noqa: E402
from app.assistant_gov import registry as reg  # noqa: E402

BANNED_TOP = {"openai", "langgraph", "langchain", "langchain_core", "streamlit", "vsl_core", "vsl_langgraph", "httpx", "fastapi", "pandas"}
BANNED_APP = ("app.api", "app.agent", "app.governance", "app.gateway", "app.recovery", "app.simulation", "app.persistence", "app.services",
              "app.mcp_server.server", "app.mcp_server.provider", "app.diagnostics.service", "app.integrations", "app.identity", "app.auth",
              "app.assistant_gov.service", "app.assistant_gov.gates", "app.main")


# ----------------------------------------------------------------------------------------------------- unchanged controls
def test_the_guard_target_and_preflight_are_byte_identical_to_the_reviewed_versions():
    pinned = {"app/ecommerce/guard.py": "3cdea612832e59a6c28032584ab9b4c74400ee006d482242503011702ae054ae",
              "app/ecommerce/target.py": "efbcaef4612b765e9b00bfcbd7558215a74ad66aa7c8f7d942eea679bc8eb2a6",
              "app/db/readonly_preflight.py": "48d898549a2e894b51db3718b89d67e102749d2d0efb137114f10c50468d9fbc"}
    for rel, digest in pinned.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel


def test_no_ecommerce_capability_is_registered_and_the_registry_pin_is_unchanged():
    assert reg.digest() == reg.APPROVED_REGISTRY_DIGEST == "sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822"
    assert not [c for c in reg.CAPABILITIES if "ecommerce" in c.id]
    from app.assistant_gov.service import REVIEWED_EXCEPTIONS
    assert not [c for c in REVIEWED_EXCEPTIONS if "ecommerce" in c]


def test_the_event_codes_stay_unratified_and_no_flag_is_set_by_the_code():
    from app.governance.ledger_port import ASSISTANT_RATIFIED_ENV, assistant_events_active
    for path in list((ROOT / "app").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if path.name == "ledger_port.py":
            continue
        assert not re.search(r"environ\[[\"']?" + ASSISTANT_RATIFIED_ENV, text), path
    saved = os.environ.pop(ASSISTANT_RATIFIED_ENV, None)
    try:
        assert assistant_events_active() is False
    finally:
        if saved is not None:
            os.environ[ASSISTANT_RATIFIED_ENV] = saved


def test_the_mcp_server_still_exports_its_shared_helpers_for_backwards_compatibility():
    from app.mcp_server import common, server
    assert server.READ_ONLY is common.READ_ONLY and server._RejectUnknownArguments is common._RejectUnknownArguments


# ----------------------------------------------------------------------------------------------------- release content
def test_the_release_lists_exactly_the_real_import_closure(tmp_path):
    code = ("import sys; sys.path.insert(0, %r)\n"
            "import app.ecommerce_service.runtime as r, app.ecommerce_service.__main__\n"
            "from app.ecommerce_service.config import ServiceConfig\nfrom app.assistant_gov import registry\n"
            "cfg = ServiceConfig(tls_cert_file='a', tls_key_file='b', client_cert_file='c', client_cert_pin='a'*64, ia_public_key_files=('k',),"
            " registry_digest_pin=registry.APPROVED_REGISTRY_DIGEST, db_server='x')\nr.build_runner(cfg)\n"
            "import json; print(json.dumps(sorted(m for m in sys.modules if m.split('.')[0] in ('app', 'ecommerce_service'))))") % str(ROOT)
    out = subprocess.run([sys.executable, "-I", "-c", code], cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    actual = {m for m in json.loads(out.strip().splitlines()[-1]) if not m.startswith("app.ecommerce_service")}
    assert actual == set(build.APP_MODULES), (sorted(actual - set(build.APP_MODULES)), sorted(set(build.APP_MODULES) - actual))


def test_the_wheel_contains_only_the_allow_list_is_reproducible_and_holds_no_secret_or_state(tmp_path):
    a, b = build.build(tmp_path / "a"), build.build(tmp_path / "b")
    assert a.read_bytes() == b.read_bytes()
    with zipfile.ZipFile(a) as z:
        names = z.namelist()
    payload = [n for n in names if ".dist-info/" not in n]
    assert set(payload) == set(build.release_files())
    assert not [n for n in payload if n.split("/")[0] not in ("app", "config", "ecommerce_service")]
    for banned in (".env", "sqlite3", "jsonl", "dev_auth", "dashboard", "tests", "scripts", "data/", "logs/", ".dev"):
        assert not [n for n in payload if banned in n], banned
    assert "config/data_quality_rules.yaml" in payload and "ecommerce_service/__main__.py" in payload
    assert not [n for n in payload if n.startswith(("app/api", "app/agent", "app/governance", "app/gateway", "app/recovery", "app/simulation",
                                                     "app/persistence", "app/services", "app/integrations"))]
    assert "mcp==2.3.0" in (tmp_path / "a" / "requirements-service.txt").read_text()


def test_the_release_builder_refuses_to_write_inside_the_checkout():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_ecommerce_service_release.py"), "--out", str(ROOT / "dist_x")],
                       capture_output=True, text=True)
    assert r.returncode != 0 and not (ROOT / "dist_x").exists()


# ----------------------------------------------------------------------------------------------------- isolation (python -I, decoys, sentinels)
@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    """The unpacked wheel plus the third-party libraries only (never the main checkout), loaded by an ISOLATED interpreter (``-I``)."""
    base = tmp_path_factory.mktemp("rel")
    wheel = build.build(base / "dist")
    site = base / "site"
    with zipfile.ZipFile(wheel) as z:
        z.extractall(site)
    third = [p for p in sys.path if p.endswith("site-packages") and not (Path(p) / "app").exists() and not (Path(p) / "ecommerce_service").exists()]
    return Path(sys.executable), site, third


def run_isolated(installed, code, *, cwd, env):
    py, site, third = installed
    prefix = f"import sys; sys.path[:0] = {[str(site), *third]!r}\n"      # what a .pth file in the dedicated environment would do
    return subprocess.run([str(py), "-I", "-c", prefix + code], cwd=cwd, env=env, capture_output=True, text=True)


def test_the_installed_release_imports_only_its_own_code_and_no_banned_module(installed, tmp_path):
    decoy = tmp_path / "cwd"; (decoy / "app").mkdir(parents=True)
    (decoy / "app" / "__init__.py").write_text("raise SystemExit('DECOY app imported')\n")
    (decoy / "ecommerce_service").mkdir(); (decoy / "ecommerce_service" / "__init__.py").write_text("raise SystemExit('DECOY service imported')\n")
    (decoy / "json.py").write_text("raise SystemExit('DECOY json imported')\n")
    env = {**os.environ, "PYTHONPATH": str(decoy)}
    code = ("import sys, json, os\nimport ecommerce_service.runtime as r\nimport app.ecommerce_service\n"
            "from ecommerce_service.config import ServiceConfig\nfrom app.assistant_gov import registry\n"
            "cfg = ServiceConfig(tls_cert_file='a', tls_key_file='b', client_cert_file='c', client_cert_pin='a'*64, ia_public_key_files=('k',),"
            " registry_digest_pin=registry.APPROVED_REGISTRY_DIGEST, db_server='x')\nr.build_runner(cfg)\n"
            "import app, ecommerce_service\nprint(json.dumps({'app': app.__file__, 'svc': ecommerce_service.__file__, 'mods': sorted(sys.modules),"
            " 'rules': os.path.exists(os.path.join(os.path.dirname(os.path.dirname(app.__file__)), 'config', 'data_quality_rules.yaml'))}))")
    out = run_isolated(installed, code.replace("import app.ecommerce_service\n", ""), cwd=decoy, env=env)
    assert out.returncode == 0, out.stderr[-600:]
    info = json.loads(out.stdout.strip().splitlines()[-1])
    site = str(installed[1])
    assert info["app"].startswith(site) and info["svc"].startswith(site) and info["rules"] is True
    mods = info["mods"]
    assert not [m for m in mods if m.split(".")[0] in BANNED_TOP], [m for m in mods if m.split(".")[0] in BANNED_TOP]
    assert not [m for m in mods if any(m == b or m.startswith(b + ".") for b in BANNED_APP)]
    assert "tools" not in {m.split(".")[0] for m in mods}


def test_the_rebuilt_environment_hides_every_inherited_secret_and_the_main_env_file(installed, tmp_path):
    cwd = tmp_path / "cwd"; cwd.mkdir()
    (cwd / ".env").write_text("OPENAI_API_KEY=sk-DECOYFILE\nDB_PASSWORD=DECOYFILEPW\nDB_USER=sa\nDB_AUTH_MODE=sql\nDATABASE_URL=mssql://x\n")
    sentinels = {"OPENAI_API_KEY": "sk-SENTINEL", "DB_PASSWORD": "SENTINELPW", "DB_USER": "sentinel_user", "DB_AUTH_MODE": "sql", "DATABASE_URL": "mssql://sentinel",
                 "GITHUB_TOKEN": "ghp_SENTINEL", "APPROVAL_SIGNING_KEY": "SENTINELKEY", "EXECUTION_GRANT_SECRET": "SENTINELGRANT", "API_KEYS": "SENTINELAPI",
                 "ECOMMERCE_IA_SIGNING_KEY": "SENTINELIA", "DB_NAME": "dataops_sim", "DB_SERVER": "sentinel-server"}
    env = {**os.environ, **sentinels}
    code = ("import os, json\nfrom ecommerce_service.bootstrap import scrub_environment\nremoved = scrub_environment()\n"
            "import app.config as c\n\ndef boom(*a, **k):\n    raise SystemExit('get_settings was called')\nc.get_settings = boom\n"
            "from ecommerce_service.config import ServiceConfig, guard_settings\nfrom app.assistant_gov import registry\n"
            "cfg = ServiceConfig(tls_cert_file='a', tls_key_file='b', client_cert_file='c', client_cert_pin='a'*64, ia_public_key_files=('k',),"
            " registry_digest_pin=registry.APPROVED_REGISTRY_DIGEST, db_server='localhost')\ns = guard_settings(cfg)\n"
            "import ecommerce_service.runtime as r\nrunner = r.build_runner(cfg)\n"
            "from app.ecommerce.guard import verified_ecommerce_connection, GuardRefusal\nseen = []\n\n"
            "def factory(settings, **kw):\n    seen.append(settings)\n    raise RuntimeError('stop')\n\n"
            "try:\n    with verified_ecommerce_connection(settings=s, engine_factory=factory):\n        pass\nexcept GuardRefusal as e:\n    refusal = e.kind\n"
            "dump = json.dumps({'env_left': sorted(os.environ), 'removed': removed, 'openai': s.openai_api_key is not None, 'pw': s.db_password is not None,"
            " 'user': s.db_user, 'mode': s.db_auth_mode, 'server': s.db_server, 'refusal': refusal, 'seen_same': seen[0] is s})\nprint(dump)\n")
    out = run_isolated(installed, code, cwd=cwd, env=env)
    assert out.returncode == 0, out.stderr[-800:]
    info = json.loads(out.stdout.strip().splitlines()[-1])
    assert info["openai"] is False and info["pw"] is False and info["user"] is None and info["mode"] == "windows" and info["server"] == "localhost"
    assert info["refusal"] == "connection_failed" and info["seen_same"] is True
    assert set(sentinels) <= set(info["removed"]) and not (set(sentinels) & set(info["env_left"]))
    assert all(v not in out.stdout + out.stderr for v in list(sentinels.values()) + ["DECOYFILE", "DECOYFILEPW"])


def test_scrub_environment_is_an_allow_list_not_a_blacklist():
    from app.ecommerce_service.bootstrap import ALLOWED_ENV, scrub_environment
    env = {"SYSTEMROOT": "C:\\Windows", "systemdrive": "C:", "SOMETHING_NEW_AND_UNKNOWN": "x", "MY_PASSWORD": "x", "PATH": "C:\\evil", "TEMP": "t"}
    removed = scrub_environment(env)
    assert set(removed) == {"SOMETHING_NEW_AND_UNKNOWN", "MY_PASSWORD", "PATH"}
    assert env["PATH"] == "C:\\Windows\\System32;C:\\Windows" or env["PATH"].startswith("C:\\Windows")
    assert not any(re.search(r"KEY|TOKEN|SECRET|PASSWORD|OPENAI|DB_", n) for n in ALLOWED_ENV)


def test_main_refuses_wrong_arguments_and_a_bad_config_without_starting_anything(tmp_path, capsys):
    from app.ecommerce_service.__main__ import main
    assert main(["--bogus"]) == 2 and main([]) == 2
    (tmp_path / "bad.conf").write_text("openai_api_key=sk-SECRETVALUE\n")
    assert main(["--config", str(tmp_path / "bad.conf")]) == 1
    err = capsys.readouterr().err
    assert "not started" in err and "SECRETVALUE" not in err


def test_the_example_configuration_parses_and_contains_no_secret_field():
    from app.ecommerce_service.config import parse_config_text
    text = (ROOT / "config" / "ecommerce_service.conf.example").read_text()
    cfg = parse_config_text(text)
    assert (cfg.host, cfg.port, cfg.workers) == ("127.0.0.1", 8765, 1) and cfg.registry_digest_pin == reg.APPROVED_REGISTRY_DIGEST
    assert not re.search(r"(?im)^(?!#).*(password|secret|api_key|token)", text)


# ----------------------------------------------------------------------------------------------------- Windows scripts (structure only; never executed here)
SCRIPTS = [ROOT / "scripts" / "windows" / n for n in ("Set-EcommerceServiceAcls.ps1", "Start-EcommerceService.ps1")]


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_windows_scripts_create_no_accounts_touch_no_sql_and_ship_no_secret(path):
    text = path.read_text(encoding="utf-8")
    code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))
    for banned in ("New-LocalUser", "net user", "net localgroup", "Add-LocalGroupMember", "Set-ExecutionPolicy", "Invoke-Sqlcmd", "sqlcmd", "GRANT ", "CREATE LOGIN",
                   "CREATE USER", "ALTER ROLE", "Install-", "winget", "choco", "Invoke-WebRequest", "curl ", "ConvertTo-SecureString", "-Password"):
        assert banned.lower() not in code.lower(), banned
    if path.name != "Start-EcommerceService.ps1":      # only the launcher prompts for the service account password (Windows credential prompt; never an argument or a file)
        assert "get-credential" not in code.lower()
    assert "Set-StrictMode" in code and "ErrorActionPreference = 'Stop'" in code


def test_the_acl_script_is_dry_run_by_default_and_denies_the_service_account_the_whole_checkout():
    text = SCRIPTS[0].read_text(encoding="utf-8")
    assert "[switch]$Apply" in text and "if ($Apply)" in text and "DRY :" in text
    assert "/inheritance:r" in text and "/deny" in text and "ServiceAccount -eq $ApiAccount" in text
    assert "(OI)(CI)F" in text and "[string]$CheckoutRoot" in text and "Mandatory = $true)][string]$CheckoutRoot" in text      # whole checkout, not a list of folders
    for rel in (".env", ".dev", "data", "logs"):
        assert f"'{rel}'" not in text                      # the per-folder denies were replaced by the whole-checkout deny
    for key in ("api-client-key.pem", "ia-signing-private.pem", "service-key.pem"):
        assert key in text
    deny_lines = [l for l in text.splitlines() if "'/deny'" in l]
    assert any("ServiceAccount" in l for l in deny_lines) and any("ApiAccount" in l for l in deny_lines)


def test_the_start_script_never_handles_a_password_and_does_not_run_without_the_switch():
    text = SCRIPTS[1].read_text(encoding="utf-8")
    assert "[switch]$Run" in text and "if (-not $Run)" in text and "-I -m ecommerce_service --config" in text and "Get-Credential -UserName $ServiceAccount" in text
    stripped = re.sub(r"<#.*?#>", "", text, flags=re.S)
    assert "runas" not in stripped.lower() and "cmd.exe" not in stripped.lower()   # the old nested runas + cmd /k launcher is gone: it could not carry a quoted path
    assert not re.search(r"(?i)\[string\]\s*\$\w*(password|secret|credential)", text)       # no parameter that could carry a password


def test_the_acl_script_gives_the_release_no_deny_entry_and_verifies_the_result_when_applied():
    text = (ROOT / "scripts" / "windows" / "Set-EcommerceServiceAcls.ps1").read_text(encoding="utf-8")
    text = re.sub(r"<#.*?#>", "", text, flags=re.S)
    code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))
    release = [l for l in code.splitlines() if "$ReleaseDir" in l and "Invoke-Acl" in l]
    assert release and not any("'/deny'" in l for l in release)                                  # no deny entry: (W,D,DC) is 0x110156 and includes SYNCHRONIZE
    assert "(W,D,DC)" not in code
    assert any("/inheritance:r" in l for l in release) and any("'/reset', '/T', '/C'" in l for l in release)
    assert "${ServiceAccount}:(OI)(CI)RX" in code and "ServiceAccount}:(OI)(CI)F" in code        # read-and-execute for the service account; full control only on the checkout deny
    block = code.split("$svcSid =")[1].split("# --- ")[0]                                       # the apply-time verification of the release
    for needle in ("AreAccessRulesProtected", "-eq 'Deny'", "$okSids -notcontains $who", "0xD0156", "0x1200A9", "does not simply inherit"):
        assert needle in block, needle
    assert 0x110156 & 0x1200A9 == 0x100000
