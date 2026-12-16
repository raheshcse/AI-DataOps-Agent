"""Phase 9.12: Windows PowerShell 5.1 array semantics in the service scripts.

The defect: a function that returns one object hands the caller that object, not a one-element array, so `$x = Get-Listeners $Port; $x.Count` fails under
`Set-StrictMode -Version Latest` with "The property 'Count' cannot be found on this object" exactly when ONE listener exists. No PowerShell exists in the test
environment, so these are static checks (a lint for the whole bug class, mutation-tested) plus checks that the scripts' own -SelfTest covers the required scenarios.
The behaviour on Windows is established only by running `Get-EcommerceServiceStatus.ps1 -SelfTest` there."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIN = ROOT / "scripts" / "windows"
SERVICE_SCRIPTS = ("Start-EcommerceService.ps1", "Stop-EcommerceService.ps1", "Get-EcommerceServiceStatus.ps1")
SAFE_RHS = ("@(", "@{", "New-Object", "[ordered]", "[pscustomobject]", "[string[]]", "[int[]]", "[System.Collections", "'", '"', "$null", "[array]")


def stripped(text: str) -> str:
    text = re.sub(r"<#.*?#>", "", text, flags=re.S)
    return "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))


def code(name: str) -> str:
    return stripped((WIN / name).read_text(encoding="utf-8"))


def lint(text: str) -> list[str]:
    """Findings: a variable used with .Count or [n] whose assignment is not array-preserving, and a bare (Get-X ...).Count."""
    found = []
    names = set(re.findall(r"\$(\w+)\.Count\b", text)) | set(re.findall(r"\$(\w+)\[\d", text))
    for n in sorted(names):
        for m in re.finditer(r"(?m)^\s*\$" + n + r"\s*=\s*(.+)$", text):
            if not m.group(1).strip().startswith(SAFE_RHS):
                found.append(f"${n} = {m.group(1).strip()[:80]}")
    for m in re.finditer(r"(?<!@)\((?:Get|Select|Where|Sort)-[^()]*\)\.Count", text):
        found.append("bare " + m.group(0))
    return found


def test_no_script_uses_count_or_an_index_on_a_value_that_powershell_5_1_may_unwrap():
    for path in sorted(WIN.glob("*.ps1")):
        assert lint(code(path.name)) == [], path.name


def test_the_lint_catches_the_reported_defect_and_its_variants():
    original = "$listeners = Get-Listeners $Port\nif ($listeners.Count -eq 0) { exit 1 }\n"            # the exact reported failure
    assert lint(original) and "Get-Listeners" in lint(original)[0]
    assert lint("$x = Get-NetTCPConnection\n$x[0]\n")
    assert lint("if ((Get-Listeners $Port).Count -eq 0) { }")
    assert not lint("$listeners = @(Get-Listeners $Port)\nif ($listeners.Count -eq 0) { exit 1 }\n")
    assert not lint("if (@(Get-Listeners $Port).Count -eq 0) { }")


def test_every_call_of_get_listeners_and_every_scriptblock_source_is_array_wrapped():
    for name in SERVICE_SCRIPTS:
        text = code(name)
        for line in text.splitlines():
            if "Get-Listeners" in line and not line.lstrip().startswith(("function Get-Listeners", "Get-NetTCPConnection")) and "{ param($p) Get-Listeners $p }" not in line:
                assert "@(Get-Listeners" in line or "@(Get-Listeners" in line.replace(" ", ""), (name, line)
    status = code("Get-EcommerceServiceStatus.ps1")
    assert "$listeners = @(& $ListenerSource $CheckPort)" in status
    assert "$problems = @(Get-IdentityProblems" in status
    stop = code("Stop-EcommerceService.ps1")
    assert "$listeners = @(Get-Listeners $Port)" in stop and "$why = @(Get-StopProblems $l $f)" in stop and "$again = @(Get-Listeners $Port)" in stop
    start = code("Start-EcommerceService.ps1")
    assert "$existing = @(Get-Listeners $Port)" in start and "$listening = @(Get-Listeners $Port)" in start


def test_the_shared_identity_helpers_are_byte_identical_in_the_three_service_scripts():
    blocks = []
    for name in SERVICE_SCRIPTS:
        text = (WIN / name).read_text(encoding="utf-8")
        m = re.search(r"# BEGIN shared-identity-helpers.*?# END shared-identity-helpers", text, re.S)
        assert m, name
        blocks.append(m.group(0))
    assert blocks[0] == blocks[1] == blocks[2]
    for fn in ("Get-Listeners", "Format-Fact", "Get-ProcessFacts", "Resolve-ExpectedPath", "Get-BasePython", "Get-ExecutableVerdict", "Get-IdentityProblems"):
        assert f"function {fn}" in blocks[0], fn


def test_the_venv_launcher_is_understood_not_mistaken_for_a_wrong_program():
    helpers = (WIN / "Get-EcommerceServiceStatus.ps1").read_text(encoding="utf-8")
    assert "return 'launcher-child'" in helpers and "$Facts.ParentPath -ieq $ServicePython" in helpers
    assert "if (-not $Facts.ParentPath) { return 'unreadable' }" in helpers                    # a base-interpreter listener is accepted ONLY when its parent is the venv python.exe
    assert re.search(r"home\\s\*=\\s\*", helpers) and "pyvenv.cfg" in helpers                  # the base interpreter comes from the venv's own configuration
    # an unreadable detail is INFO, a proven difference is FAIL; neither unreadable nor mismatch may be reported as a pass
    status = code("Get-EcommerceServiceStatus.ps1")
    assert "StartsWith('MISMATCH:')" in status and "[INFO] " in status and "$problems.Count -eq 0" in status


def test_the_status_selftest_covers_every_required_scenario_with_the_right_expectation():
    status = (WIN / "Get-EcommerceServiceStatus.ps1").read_text(encoding="utf-8")
    cases = re.findall(r"@\{ Name = '([^']+)';.*?Exit = (\d);", status)
    expect = {name: int(code_) for name, code_ in cases}
    required = {
        "zero listeners": 1,
        "exactly one listener, expected venv executable, account matches": 0,
        "exactly one listener, base interpreter started by the venv launcher": 0,
        "multiple listener entries": 1,
        "non-loopback listener": 1,
        "unexpected executable": 1,
        "service account does not match": 1,
        "process details unavailable to this security context": 0,
    }
    for name, exit_code in required.items():
        assert expect.get(name) == exit_code, name
    assert "base interpreter whose parent is not the venv launcher" in expect and expect["base interpreter whose parent is not the venv launcher"] == 1
    assert "Forbid = '[PASS] identity'" in status                                                 # unreadable details must never be reported as a verified identity
    # the single-listener cases are fed through a scriptblock, which reproduces the 5.1 unwrapping the real function suffers
    assert "{ param($p) $script:MockListeners }" in status and "Listeners = @($loop)" in status
    assert "it did not look at the real service" in status                                        # the self-test never claims to have checked the service
    assert "if ($failed -gt 0) { exit 1 }" in status


def test_the_selftest_touches_nothing_real():
    status = code("Get-EcommerceServiceStatus.ps1")
    body = status.split("if ($SelfTest) {")[1].split("$pythonPath = Resolve-ExpectedPath")[0]
    for real in ("Get-NetTCPConnection", "Get-CimInstance", "Invoke-CimMethod", "Get-Listeners", "Get-ProcessFacts", "taskkill", "Stop-Process", "Start-Process"):
        assert real not in body, real


def test_the_acceptance_runner_executes_the_status_selftest_and_passes_the_service_account():
    runner = code("Invoke-Phase9Acceptance.ps1")
    assert "Invoke-Child 'A0' 'Get-EcommerceServiceStatus.ps1' @('-SelfTest')" in runner
    assert "'-ServiceAccount', $ServiceAccount" in runner
    assert runner.index("'A0'") < runner.index("'A3'")                                        # the logic is exercised before it is trusted on the real listener
