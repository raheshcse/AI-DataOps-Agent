<#
.SYNOPSIS
  Starts the Ecommerce Diagnostics Service as the dedicated read-only Windows account (Phase 9.11). Prints the exact launch by default; -Run starts it.

.DESCRIPTION
  DRY RUN BY DEFAULT. With -Run it asks for the service account's password in the standard Windows credential prompt (Get-Credential). The password stays in a
  SecureString inside PowerShell: it is never written to a file, never put on a command line, never converted to text. Nothing is started if a listener already
  exists on the port (no duplicate instance, no stopping of anything).

  The process is started with Start-Process -Credential: the Python executable is the FilePath (PowerShell quotes it, so spaces in "C:\Program Files" are safe) and the
  arguments are ONE string in which the configuration path is quoted. The previous version nested runas + cmd /k + escaped quotes, and cmd.exe cut the command at the first
  space ("'C:\Program' is not recognized"). This script does not use runas or cmd.exe at all.

  It does NOT run elevated (it refuses to), uses ``python -I`` (isolated mode), the EXTERNAL configuration file, and a working directory that the service account can read
  (the configuration folder, never the main checkout, which that account is denied). After starting it waits for the listener and reports the real process id, the
  executable, the owner (when Windows lets this account read it) and the listener address and port. It never touches an ACL, a certificate, SQL Server or the registry.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+$')][string]$ServiceAccount,
    [Parameter(Mandatory = $true)][string]$ServicePython,    # python.exe of the DEDICATED service environment (not the main .venv)
    [Parameter(Mandatory = $true)][string]$ConfigFile,
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [ValidateRange(5, 120)][int]$WaitSeconds = 30,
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

$me = [Security.Principal.WindowsIdentity]::GetCurrent()
if (([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Refusing to run elevated: the launcher needs no administrator rights. Open a normal PowerShell as your own account.'
}
foreach ($p in $ServicePython, $ConfigFile) { if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { throw "Not found: $p" } }
$workDir = Split-Path -Parent (Resolve-Path -LiteralPath $ConfigFile).Path
# ONE argument string; the configuration path is quoted because it contains spaces. Python is isolated (-I) and reads only the external configuration.
$argumentString = '-I -m ecommerce_service --config "' + $ConfigFile + '"'

$existing = @(Get-Listeners $Port)
if ($existing.Count -gt 0) {
    Write-Host "[FAIL] a listener already exists on port $Port; nothing was started (no duplicate instance)."
    foreach ($l in $existing) {
        $f = Get-ProcessFacts ([int]$l.OwningProcess)
        Write-Host ("       {0}:{1}  pid={2}  name={3}  owner={4}" -f $l.LocalAddress, $l.LocalPort, $f.Pid, (Format-Fact $f.Name), (Format-Fact $f.Owner))
        Write-Host ("       path={0}" -f (Format-Fact $f.Path))
    }
    Write-Host '       Use Get-EcommerceServiceStatus.ps1 to inspect it and Stop-EcommerceService.ps1 to stop it.'
    exit 1
}

Write-Host ("PLAN : Start-Process -FilePath '{0}' -ArgumentList '{1}' -Credential <prompt for {2}> -WorkingDirectory '{3}' -PassThru" -f $ServicePython, $argumentString, $ServiceAccount, $workDir)
if (-not $Run) { Write-Host 'Not started (no -Run). Review the line above, then repeat with -Run; Windows will ask for the service account password.'; exit 0 }

$cred = Get-Credential -UserName $ServiceAccount -Message "Password for $ServiceAccount (the Ecommerce Diagnostics Service account)"
if ($null -eq $cred -or $cred.UserName -ine $ServiceAccount) { throw 'The credential prompt was cancelled or named a different account; nothing was started.' }
$proc = Start-Process -FilePath $ServicePython -ArgumentList $argumentString -Credential $cred -WorkingDirectory $workDir -PassThru
$cred = $null

$badListener = $false
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$listening = @()
while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) { Write-Host ("[FAIL] the service process exited with code {0} before listening. Run the same command from a console as the service account to read its message." -f $proc.ExitCode); exit 1 }
    $listening = @(Get-Listeners $Port)
    if ($listening.Count -gt 0) { break }
    Start-Sleep -Milliseconds 500
}
if ($listening.Count -eq 0) { Write-Host "[FAIL] nothing listened on port $Port within $WaitSeconds seconds; the process (pid $($proc.Id)) was left running for inspection."; exit 1 }
foreach ($l in $listening) {
    $f = Get-ProcessFacts ([int]$l.OwningProcess)
    if ($l.LocalAddress -eq '127.0.0.1') { Write-Host ("[PASS] listening {0}:{1} (loopback only); pid {2}; started pid {3}" -f $l.LocalAddress, $l.LocalPort, $f.Pid, $proc.Id) }
    else { Write-Host ("[FAIL] listening {0}:{1}: NOT LOOPBACK; pid {2}. Stop it with Stop-EcommerceService.ps1 and investigate." -f $l.LocalAddress, $l.LocalPort, $f.Pid); $badListener = $true }
    Write-Host ("       name={0}  owner={1}" -f (Format-Fact $f.Name), (Format-Fact $f.Owner))
    Write-Host ("       path={0}" -f (Format-Fact $f.Path))
    Write-Host ("       parent pid={0}  path={1}   (a venv python.exe launches the base interpreter, so the listener may be the child)" -f (Format-Fact $f.ParentPid), (Format-Fact $f.ParentPath))
}
if ($badListener) { exit 1 }
exit 0
