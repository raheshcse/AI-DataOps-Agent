<#
.SYNOPSIS
  READ-ONLY status of the Ecommerce Diagnostics Service listener (Phase 9.12). Changes nothing, starts nothing, stops nothing.

.DESCRIPTION
  Re-discovers the listener on the port every time (a process id seen earlier may be stale) and reports, for each listener: the local address and port, the process id, name,
  executable path, owner, command line and parent. Windows lets a non-administrator read another account's process details only when elevated: a field it cannot read is shown
  as "(not readable without elevation)" and is reported as [INFO], never guessed and never counted as a pass.
  A Windows virtual environment's python.exe is a launcher that starts the BASE interpreter as a child, so the listening process normally reports the base interpreter path
  with the venv python.exe as its parent. That is accepted as the service interpreter when -ServicePython is given and the parent really is that venv python.exe.
  Whether the listener really enforces mutual TLS is not decided here: run scripts\ecommerce_mtls_probe.py (the acceptance runner does).
  -SelfTest runs the decision logic against built-in mock listeners (zero, one, many, non-loopback, expected and unexpected executable, matching and different account, unreadable
  details) WITHOUT touching the system. It exists so the logic can be exercised on the real Windows PowerShell 5.1 with one command.
  Exit code 0: one loopback listener and nothing proven wrong. 1: no listener, several, non-loopback, or something proven to be a different program or account.
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [string]$ServicePython = '',
    [string]$BasePython = '',
    [ValidatePattern('^([A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+)?$')][string]$ServiceAccount = '',
    [switch]$SelfTest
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

$script:Lines = New-Object System.Collections.Generic.List[string]
$script:ExitCode = 0
$script:Quiet = $false
function Say([string]$Text) {
    $script:Lines.Add($Text)
    if (-not $script:Quiet) { Write-Host $Text }
}

function Invoke-StatusCheck([int]$CheckPort, [string]$Python, [string]$Base, [string]$Account, [scriptblock]$ListenerSource, [scriptblock]$FactsSource) {
    $script:ExitCode = 0
    $listeners = @(& $ListenerSource $CheckPort)
    if ($listeners.Count -eq 0) { Say "[FAIL] no listener on port $CheckPort (the service is not running)"; $script:ExitCode = 1; return }
    if ($listeners.Count -gt 1) { Say "[FAIL] $($listeners.Count) listener entries on port $CheckPort (expected exactly one)"; $script:ExitCode = 1 }
    foreach ($l in $listeners) {
        $f = & $FactsSource ([int]$l.OwningProcess)
        if ($l.LocalAddress -eq '127.0.0.1') { Say ('[PASS] listening on {0}:{1} (loopback only)' -f $l.LocalAddress, $l.LocalPort) }
        else { Say ('[FAIL] listening on {0}:{1}: NOT loopback-only' -f $l.LocalAddress, $l.LocalPort); $script:ExitCode = 1 }
        Say ('       pid={0}  name={1}' -f $f.Pid, (Format-Fact $f.Name))
        Say ('       path={0}' -f (Format-Fact $f.Path))
        Say ('       owner={0}' -f (Format-Fact $f.Owner))
        Say ('       parent pid={0}  path={1}' -f (Format-Fact $f.ParentPid), (Format-Fact $f.ParentPath))
        $problems = @(Get-IdentityProblems $f $Python $Base $Account)
        foreach ($p in $problems) {
            if ($p.StartsWith('MISMATCH:')) { Say ('[FAIL] ' + $p.Substring(9).Trim()); $script:ExitCode = 1 }
            else { Say ('[INFO] ' + $p.Substring(11).Trim() + ' (not a failure; run from an elevated console to see it)') }
        }
        if ($Python -ne '' -and (Get-ExecutableVerdict $f $Python $Base) -eq 'launcher-child') { Say '[INFO] the listener is the base interpreter started by the venv launcher (expected for a Windows virtual environment)' }
        if ($problems.Count -eq 0 -and ($Python -ne '' -or $Account -ne '')) { Say '[PASS] identity: the expected executable, the service account and the ecommerce_service module' }
    }
}

if ($SelfTest) {
    function New-MockListener([string]$Address, [int]$ProcessId) { [pscustomobject]@{ LocalAddress = $Address; LocalPort = 8765; OwningProcess = $ProcessId } }
    function New-MockFacts($Path, $Owner, $CommandLine, $ParentPath) {
        [pscustomobject]@{ Pid = 111; Name = 'python.exe'; Path = $Path; Owner = $Owner; CommandLine = $CommandLine; ParentPid = 100; ParentPath = $ParentPath }
    }
    $py = 'C:\svc\venv\Scripts\python.exe'; $base = 'C:\base\python.exe'; $acct = 'TESTPC\dq_reader'
    $good = 'python.exe -I -m ecommerce_service --config "C:\x\y.conf"'
    $loop = New-MockListener '127.0.0.1' 111
    $cases = @(
        @{ Name = 'zero listeners'; Listeners = @(); Facts = $null; Exit = 1; Expect = 'no listener' },
        @{ Name = 'exactly one listener, expected venv executable, account matches'; Listeners = @($loop); Facts = (New-MockFacts $py $acct $good $null); Exit = 0; Expect = '[PASS] identity' },
        @{ Name = 'exactly one listener, base interpreter started by the venv launcher'; Listeners = @($loop); Facts = (New-MockFacts $base $acct $good $py); Exit = 0; Expect = 'venv launcher (expected' },
        @{ Name = 'multiple listener entries'; Listeners = @($loop, (New-MockListener '127.0.0.1' 222)); Facts = (New-MockFacts $py $acct $good $null); Exit = 1; Expect = '2 listener entries' },
        @{ Name = 'non-loopback listener'; Listeners = @((New-MockListener '0.0.0.0' 111)); Facts = (New-MockFacts $py $acct $good $null); Exit = 1; Expect = 'NOT loopback-only' },
        @{ Name = 'unexpected executable'; Listeners = @($loop); Facts = (New-MockFacts 'C:\other\python.exe' $acct $good $null); Exit = 1; Expect = 'neither the service interpreter' },
        @{ Name = 'base interpreter whose parent is not the venv launcher'; Listeners = @($loop); Facts = (New-MockFacts $base $acct $good 'C:\other\python.exe'); Exit = 1; Expect = 'neither the service interpreter' },
        @{ Name = 'service account does not match'; Listeners = @($loop); Facts = (New-MockFacts $py 'TESTPC\someone' $good $null); Exit = 1; Expect = 'the owner is TESTPC\someone' },
        @{ Name = 'a different program (command line is not the service module)'; Listeners = @($loop); Facts = (New-MockFacts $py $acct 'python.exe -m http.server' $null); Exit = 1; Expect = 'does not run the ecommerce_service module' },
        @{ Name = 'process details unavailable to this security context'; Listeners = @($loop); Facts = (New-MockFacts $null $null $null $null); Exit = 0; Expect = '[INFO] the owner is not readable'; Forbid = '[PASS] identity' }
    )
    $failed = 0
    $script:Quiet = $true
    foreach ($c in $cases) {
        $script:MockListeners = $c.Listeners
        $script:MockFacts = $c.Facts
        $script:Lines.Clear()
        Invoke-StatusCheck 8765 $py $base $acct { param($p) $script:MockListeners } { param($p) $script:MockFacts }
        $text = $script:Lines -join "`n"
        $ok = ($script:ExitCode -eq $c.Exit) -and $text.Contains($c.Expect)
        if ($c.ContainsKey('Forbid') -and $text.Contains($c.Forbid)) { $ok = $false }
        $script:Quiet = $false
        if ($ok) { Write-Host ('[PASS] selftest: ' + $c.Name) } else { Write-Host ('[FAIL] selftest: ' + $c.Name + '  (exit ' + $script:ExitCode + ')'); $text -split "`n" | ForEach-Object { Write-Host ('       ' + $_) }; $failed++ }
        $script:Quiet = $true
    }
    $script:Quiet = $false
    Write-Host ''
    Write-Host ('SELFTEST: {0} cases, {1} failed (this ran only the decision logic on mock data; it did not look at the real service)' -f $cases.Count, $failed)
    if ($failed -gt 0) { exit 1 }
    exit 0
}

$pythonPath = Resolve-ExpectedPath $ServicePython
$basePath = if ($BasePython -ne '') { Resolve-ExpectedPath $BasePython } elseif ($pythonPath -ne '') { Get-BasePython $pythonPath } else { $null }
Invoke-StatusCheck $Port $pythonPath ([string]$basePath) $ServiceAccount { param($p) Get-Listeners $p } { param($p) Get-ProcessFacts $p }
exit $script:ExitCode
