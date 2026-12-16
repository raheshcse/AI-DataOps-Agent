"""Phase 9.11: the Windows service control scripts (start, status, stop). No PowerShell exists in the test environment, so these are static checks of the script
text plus a real parse of the command line the launcher builds. The Windows behaviour is established by the owner's run, not by these tests."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIN = ROOT / "scripts" / "windows"


def code(name: str) -> str:
    text = (WIN / name).read_text(encoding="utf-8")
    text = re.sub(r"<#.*?#>", "", text, flags=re.S)
    return "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))


START, STATUS, STOP = code("Start-EcommerceService.ps1"), code("Get-EcommerceServiceStatus.ps1"), code("Stop-EcommerceService.ps1")
SECRET_HANDLING = ("-Password", "ConvertFrom-SecureString", "ConvertTo-SecureString", "GetNetworkCredential", "/savecred", "PlainText", "SecureStringToBSTR")


def test_the_launcher_does_not_use_runas_or_cmd_so_paths_with_spaces_cannot_be_cut_at_the_first_space():
    assert "runas" not in START.lower() and "cmd.exe" not in START.lower() and "cmd /k" not in START.lower()
    assert "Start-Process -FilePath $ServicePython" in START                         # PowerShell quotes the executable path itself
    assert "-ArgumentList $argumentString" in START and "-ArgumentList @(" not in START  # ONE string: an array is joined without quoting in Windows PowerShell 5.1


def test_the_argument_string_is_one_quoted_command_line_that_survives_a_path_with_spaces():
    template = re.search(r"\$argumentString = (.+)", START).group(1)
    assert template == "'-I -m ecommerce_service --config \"' + $ConfigFile + '\"'"
    config = r"C:\Program Files\VSLDataOps\EcommerceService\ecommerce_service.conf"
    built = '-I -m ecommerce_service --config "' + config + '"'                      # exactly what the template evaluates to
    parsed = [t.strip('"') for t in shlex.split(built, posix=False)]
    assert parsed == ["-I", "-m", "ecommerce_service", "--config", config]
    assert shlex.split(built.replace('"', ""), posix=False)[-1] != config            # without the quotes the path WOULD be split (the reported failure)


def test_the_password_is_never_seen_stored_or_passed_as_an_argument():
    for forbidden in SECRET_HANDLING:
        assert forbidden not in START, forbidden
    assert "Get-Credential -UserName $ServiceAccount" in START and "-Credential $cred" in START
    assert "$cred.UserName -ine $ServiceAccount" in START                             # the prompt must name the service account
    assert "$cred = $null" in START                                                  # dropped after the process starts
    assert "Out-File" not in START and "Set-Content" not in START and "Add-Content" not in START and "Write-Host $cred" not in START


def test_the_launcher_is_dry_run_by_default_not_elevated_isolated_and_external_config_only():
    assert START.index("if (-not $Run)") < START.index("Get-Credential")             # nothing is prompted or started without -Run
    assert "IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)" in START and "Refusing to run elevated" in START
    assert "-I -m ecommerce_service" in START and "--config" in START
    assert "-WorkingDirectory $workDir" in START and "Split-Path -Parent (Resolve-Path -LiteralPath $ConfigFile)" in START   # never the denied checkout
    for forbidden in ("icacls", "Set-Acl", "Remove-Item", "taskkill", "Stop-Process", "sqlcmd", "RunAs", "-Verb"):
        assert forbidden not in START, forbidden


def test_the_launcher_refuses_a_duplicate_and_reports_pid_owner_address_and_port():
    assert START.index("$existing = @(Get-Listeners $Port)") < START.index("Start-Process -FilePath $ServicePython")
    assert "no duplicate instance" in START and "exit 1" in START
    for fact in ("OwningProcess", "$f.Owner", "$f.Path", "$l.LocalAddress", "$l.LocalPort", "$proc.Id", "$f.Pid", "$f.ParentPath"):
        assert fact in START, fact
    assert "NOT LOOPBACK" in START and "$proc.HasExited" in START
    assert re.search(r"\[FAIL\] listening \{0\}:\{1\}: NOT LOOPBACK", START) and "if ($badListener) { exit 1 }" in START   # a non-loopback listener is a FAIL, never a PASS


def test_the_status_script_is_read_only_and_flags_anything_that_is_not_one_loopback_listener():
    for forbidden in ("Start-Process", "Stop-Process", "taskkill", "Set-Acl", "Set-Content", "Set-ItemProperty", "Remove-", "icacls", "New-Item", "Out-File"):
        assert forbidden not in STATUS, forbidden
    assert "Get-NetTCPConnection -State Listen" in STATUS and "'127.0.0.1'" in STATUS and "NOT loopback-only" in STATUS
    assert "$listeners.Count -gt 1" in STATUS and "$listeners.Count -eq 0" in STATUS
    assert "(not readable without elevation)" in STATUS                                # unreadable fields say so; they are never invented
    assert "$ServiceAccount" in STATUS and "$ServicePython" in STATUS


def test_the_stop_script_identifies_the_process_first_and_never_kills_by_name_or_blindly():
    assert "$why.Count -gt 0" in STOP and STOP.index("$why.Count -gt 0") < STOP.index("taskkill.exe")
    assert STOP.index("if (-not $Run)") < STOP.index("taskkill.exe")                  # dry run by default
    invocations = [l for l in STOP.splitlines() if "taskkill.exe" in l]
    assert len(invocations) == 1 and "& taskkill.exe /PID $f.Pid" in invocations[0]
    assert not re.search(r"taskkill\S*\s[^\n]*(/F\b|/IM\b|/T\b)", invocations[0]) and "/IM" not in STOP and "-Name" not in STOP
    for need in ("Get-IdentityProblems $Facts $expectedPython $expectedBase $ServiceAccount", "$Listener.LocalAddress -ne '127.0.0.1'", "$listeners.Count -gt 1", "Get-StopProblems $l $f"):
        assert need in STOP, need
    assert "$Facts.Path -ieq $ServicePython" in STOP and "$Facts.Owner -ine $ServiceAccount" in STOP and "ecommerce_service*" in STOP    # the shared identity rules: executable, owner, module
    calls = [l for l in STOP.splitlines() if l.strip().startswith("Stop-Process")]
    assert calls == ["Stop-Process -Id $f.Pid"]                                       # exactly one real call: the -Force path, by id
    force_tail = STOP.split("if (-not $Force)")[1]
    assert "Stop-Process -Id $f.Pid" in force_tail and "refusing to force-stop" in force_tail.replace("\n", " ")   # re-identified immediately before
    for forbidden in ("icacls", "Set-Acl", "Remove-Item", "-ProcessName"):
        assert forbidden not in STOP, forbidden
    assert not re.search(r"\bGet-Process\b(?!Facts)", STOP)                            # never look a process up by name


RUNNER = code("Invoke-Phase9Acceptance.ps1")
RUNNER_RAW = (WIN / "Invoke-Phase9Acceptance.ps1").read_text(encoding="utf-8")


def test_the_runner_has_the_four_modes_and_the_mission_status_vocabulary():
    assert "[ValidateSet('Plan', 'Test', 'Live', 'Report')]" in RUNNER
    for word in ("PASS", "FAIL", "BLOCKED", "NOT RUN"):
        assert f"'{word}'" in RUNNER
    for cls in ("WINDOWS-VERIFIED", "LIVE-SQL-VERIFIED", "OWNER-BLOCKED", "NOT-INTEGRATED"):
        assert cls in RUNNER
    assert "phase9-acceptance.json" in RUNNER and "phase9-acceptance.md" in RUNNER


def test_an_unexecuted_check_can_never_become_pass():
    assert "'MANUAL' { 'NOT RUN' }" in RUNNER and "'SKIP' { 'NOT RUN' }" in RUNNER      # a child's MANUAL/SKIP is NOT RUN, not PASS
    assert RUNNER.index("if ($Mode -eq 'Plan')") < RUNNER.index("Invoke-Child 'A1'")      # Plan returns before anything runs
    assert RUNNER.index("if ($Mode -eq 'Report')") < RUNNER.index("Invoke-Child 'A1'")
    assert "'NOT RUN' 'NOT-INTEGRATED' 'not in Test mode: run Live'" in RUNNER             # SQL not claimed outside Live
    assert "if ($s['FAIL'] -gt 0) { exit 1 }" in RUNNER


def test_owner_controlled_decisions_are_only_ever_reported_blocked_and_never_changed():
    assert RUNNER.count("'BLOCKED' 'OWNER-BLOCKED'") == 1
    for forbidden in ("ASSISTANT_EVENT_CODES_RATIFIED =", "ECOMMERCE_SERVICE_ENABLED =", "$env:", "Set-Item", "[Environment]::SetEnvironmentVariable", "registry.json", "Set-Content -LiteralPath $Registry"):
        assert forbidden not in RUNNER, forbidden
    for item in ("EV-A01..EV-A06", "ECOMMERCE_SERVICE_ENABLED", "proposed registry digest", "operation:propose", "approval:decide"):
        assert item in RUNNER, item


def test_the_runner_is_read_only_not_elevated_and_never_handles_secrets():
    assert "Refusing to run elevated" in RUNNER
    for forbidden in ("icacls", "Set-Acl", "Remove-Item", "Stop-Process", "taskkill", "Start-Service", "Start-Process", "Get-Credential", "sqlcmd", "-Apply", *SECRET_HANDLING):
        assert forbidden not in RUNNER, forbidden
    assert "Test-EcommerceReleaseIntegrity.ps1" in RUNNER and "Test-Phase9Acceptance.ps1" in RUNNER and "Get-EcommerceServiceStatus.ps1" in RUNNER
    assert "$env:TEMP" not in RUNNER and "-FromJson" in RUNNER                             # no hidden default output location; Report reads a given file


def test_the_runner_names_no_personal_instance_and_the_probe_line_format_matches_the_probe():
    assert "SQLEXPRESS" not in RUNNER_RAW and "RAHESHLAPTOP" not in RUNNER_RAW and "rahes" not in RUNNER_RAW
    assert "'^\\[(PASS|FAIL|NOT RUN)\\]\\s+(.*)$'" in RUNNER                               # the probe prints "[STATUS] check"
    probe = (ROOT / "scripts" / "ecommerce_mtls_probe.py").read_text(encoding="utf-8")
    assert 'print(f"[{r[\'status\']}] {r[\'check\']}' in probe
