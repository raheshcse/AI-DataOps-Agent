<#
.SYNOPSIS
  Stops the Ecommerce Diagnostics Service after identifying exactly what is listening (Phase 9.12). Prints what it would do by default; -Run acts.

.DESCRIPTION
  DRY RUN BY DEFAULT. It re-discovers the listener on the port (a process id from an earlier run may be stale) and refuses to act unless ALL of these hold:
    * exactly one listener, on 127.0.0.1;
    * the executable is the service interpreter (-ServicePython), or the base interpreter that the virtual environment's python.exe started (its parent must be that
      venv python.exe: a Windows virtual environment's python.exe is a launcher, so the listener normally reports the base interpreter);
    * the owner equals -ServiceAccount, and the command line runs the ecommerce_service module.
  Windows lets only an administrator (or the owning account) read another account's process details: when they are not readable this script stops and tells you to
  press Ctrl+C in the service's own console window, or to run it from an elevated console. It never stops a process it could not identify.
  The stop is a request first: ``taskkill /PID <pid>`` WITHOUT /F, then it waits and re-checks the port. A forced stop (Stop-Process) happens only with -Force, only after the
  same identification is repeated, and only if the identified process is still listening after the wait. There is no blanket kill by name or by image.
  The service holds no durable state (its replay cache is in memory), so a forced stop loses nothing that a restart does not rebuild.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+$')][string]$ServiceAccount,
    [Parameter(Mandatory = $true)][string]$ServicePython,
    [string]$BasePython = '',
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [ValidateRange(2, 60)][int]$WaitSeconds = 10,
    [switch]$Force,
    [switch]$Run
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# BEGIN shared-identity-helpers (identical in Start-, Stop- and Get-EcommerceServiceStatus.ps1; tests/test_p912_ps51_semantics.py keeps the three copies identical)
function Get-Listeners([int]$LocalPort) {
    # Emits 0, 1 or many objects. Windows PowerShell 5.1 unwraps a single object, so EVERY caller must write @(Get-Listeners $Port) before using .Count or an index.
    Get-NetTCPConnection -State Listen -LocalPort $LocalPort -ErrorAction SilentlyContinue
}
function Format-Fact($Value) {
    if ($null -eq $Value -or "$Value" -eq '') { return '(not readable without elevation)' }
    return "$Value"
}
function Get-ProcessFacts([int]$ProcessId) {
    $facts = [ordered]@{ Pid = $ProcessId; Name = $null; Path = $null; Owner = $null; CommandLine = $null; ParentPid = $null; ParentPath = $null }
    $p = Get-CimInstance -ClassName Win32_Process -Filter ('ProcessId = ' + $ProcessId) -ErrorAction SilentlyContinue
    if ($p) {
        $facts['Name'] = $p.Name
        if ($p.ExecutablePath) { $facts['Path'] = $p.ExecutablePath }
        if ($p.CommandLine) { $facts['CommandLine'] = $p.CommandLine }
        $facts['ParentPid'] = [int]$p.ParentProcessId
        $o = Invoke-CimMethod -InputObject $p -MethodName GetOwner -ErrorAction SilentlyContinue
        if ($o -and $o.ReturnValue -eq 0) { $facts['Owner'] = $o.Domain + '\' + $o.User }
        $pp = Get-CimInstance -ClassName Win32_Process -Filter ('ProcessId = ' + $p.ParentProcessId) -ErrorAction SilentlyContinue
        if ($pp -and $pp.ExecutablePath) { $facts['ParentPath'] = $pp.ExecutablePath }
    }
    [pscustomobject]$facts
}
function Resolve-ExpectedPath([string]$Path) {
    if ($Path -and (Test-Path -LiteralPath $Path)) { return (Resolve-Path -LiteralPath $Path).Path }
    return $Path
}
function Get-BasePython([string]$ServicePython) {
    # The base interpreter a virtual environment was created from, read from <venv>\pyvenv.cfg ("home = <dir>"). Null when it cannot be read.
    try {
        $cfg = Join-Path (Split-Path -Parent (Split-Path -Parent $ServicePython)) 'pyvenv.cfg'
        if (Test-Path -LiteralPath $cfg -PathType Leaf) {
            foreach ($line in (Get-Content -LiteralPath $cfg -ErrorAction Stop)) {
                if ($line -match '^\s*home\s*=\s*(.+?)\s*$') { return (Join-Path $Matches[1] 'python.exe') }
            }
        }
    }
    catch { return $null }
    return $null
}
function Get-ExecutableVerdict($Facts, [string]$ServicePython, [string]$BasePython) {
    # direct: the process IS the venv python.exe.  launcher-child: the process is the base interpreter AND its parent is the venv python.exe
    # (a Windows virtual environment's python.exe is a launcher that starts the base interpreter as a child, so the listener reports the base path).
    if (-not $Facts.Path) { return 'unreadable' }
    if ($Facts.Path -ieq $ServicePython) { return 'direct' }
    if ($BasePython -and ($Facts.Path -ieq $BasePython)) {
        if (-not $Facts.ParentPath) { return 'unreadable' }
        if ($Facts.ParentPath -ieq $ServicePython) { return 'launcher-child' }
    }
    return 'mismatch'
}
function Get-IdentityProblems($Facts, [string]$ServicePython, [string]$BasePython, [string]$ServiceAccount) {
    # Emits one string per problem (so callers write @(Get-IdentityProblems ...)). MISMATCH: = it is something else. UNREADABLE: = Windows does not let this account see it.
    if ($ServicePython -ne '') {
        $verdict = Get-ExecutableVerdict $Facts $ServicePython $BasePython
        if ($verdict -eq 'unreadable') { 'UNREADABLE: the executable path (or its parent process) is not readable from this console' }
        elseif ($verdict -eq 'mismatch') { 'MISMATCH: the executable is ' + (Format-Fact $Facts.Path) + ', neither the service interpreter nor its base interpreter started by the venv launcher' }
    }
    if ($ServiceAccount -ne '') {
        if (-not $Facts.Owner) { 'UNREADABLE: the owner is not readable from this console' }
        elseif ($Facts.Owner -ine $ServiceAccount) { 'MISMATCH: the owner is ' + $Facts.Owner + ', not ' + $ServiceAccount }
    }
    if (-not $Facts.CommandLine) { 'UNREADABLE: the command line is not readable from this console' }
    elseif ($Facts.CommandLine -notlike '*ecommerce_service*') { 'MISMATCH: the command line does not run the ecommerce_service module' }
}
# END shared-identity-helpers

if (-not (Test-Path -LiteralPath $ServicePython -PathType Leaf)) { throw "Not found: $ServicePython" }
$expectedPython = Resolve-ExpectedPath $ServicePython
$expectedBase = if ($BasePython -ne '') { Resolve-ExpectedPath $BasePython } else { [string](Get-BasePython $expectedPython) }

function Get-StopProblems($Listener, $Facts) {
    if ($Listener.LocalAddress -ne '127.0.0.1') { 'the listener is on ' + $Listener.LocalAddress + ', not 127.0.0.1' }
    foreach ($p in @(Get-IdentityProblems $Facts $expectedPython $expectedBase $ServiceAccount)) { $p.Substring($p.IndexOf(':') + 1).Trim() }
}

$listeners = @(Get-Listeners $Port)
if ($listeners.Count -eq 0) { Write-Host "[PASS] nothing is listening on port $Port; nothing to stop"; exit 0 }
if ($listeners.Count -gt 1) { Write-Host "[FAIL] $($listeners.Count) listener entries on port $Port; refusing to guess which to stop"; exit 1 }
$l = $listeners[0]
$f = Get-ProcessFacts ([int]$l.OwningProcess)
Write-Host ('FOUND: {0}:{1} pid={2} name={3}' -f $l.LocalAddress, $l.LocalPort, $f.Pid, (Format-Fact $f.Name))
Write-Host ('       path={0}' -f (Format-Fact $f.Path))
Write-Host ('       owner={0}' -f (Format-Fact $f.Owner))
Write-Host ('       parent pid={0}  path={1}' -f (Format-Fact $f.ParentPid), (Format-Fact $f.ParentPath))
$why = @(Get-StopProblems $l $f)
if ($why.Count -gt 0) {
    Write-Host '[FAIL] not stopped: the process could not be positively identified as the service:'
    foreach ($w in $why) { Write-Host "       - $w" }
    Write-Host '       (if details are not readable: press Ctrl+C in the service window, or run this from an elevated console)'
    exit 1
}
Write-Host '[PASS] identified: the service interpreter, run by the service account, on the loopback address'
if (-not $Run) {
    Write-Host ('PLAN : taskkill /PID {0}   (graceful request, no /F); wait {1}s; re-check the port; -Force would then Stop-Process -Id {0}' -f $f.Pid, $WaitSeconds)
    Write-Host 'Nothing was stopped (no -Run).'
    exit 0
}

& taskkill.exe /PID $f.Pid | Out-Host
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline -and @(Get-Listeners $Port).Count -gt 0) { Start-Sleep -Milliseconds 500 }
if (@(Get-Listeners $Port).Count -eq 0) { Write-Host "[PASS] the service stopped; port $Port is free"; exit 0 }
if (-not $Force) { Write-Host "[FAIL] still listening after $WaitSeconds s (a console process may ignore a close request). Press Ctrl+C in its window, or repeat with -Force."; exit 1 }
$again = @(Get-Listeners $Port)
$againFacts = Get-ProcessFacts $f.Pid
if ($again.Count -ne 1 -or [int]$again[0].OwningProcess -ne [int]$f.Pid -or @(Get-StopProblems $again[0] $againFacts).Count -gt 0) { Write-Host '[FAIL] the process changed; refusing to force-stop it'; exit 1 }
Stop-Process -Id $f.Pid
Start-Sleep -Seconds 1
if (@(Get-Listeners $Port).Count -eq 0) { Write-Host "[PASS] forced stop of the identified service process; port $Port is free"; exit 0 }
Write-Host '[FAIL] the port is still in use'
exit 1
