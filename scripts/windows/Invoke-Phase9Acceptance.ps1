<#
.SYNOPSIS
  The one Phase 9 acceptance command (Phase 9.11): runs the existing read-only checks, classifies every result and writes JSON plus a Markdown report.

.DESCRIPTION
  Modes
    Plan    prints every check, its class and who must run it. Executes nothing.
    Test    runs the read-only checks as the CURRENT account (no elevation, no SQL write, no service start/stop): identity/ACL/release checks through
            Test-Phase9Acceptance.ps1 and Test-EcommerceReleaseIntegrity.ps1, the listener status, and (with -ClientCert/-ClientKey/-ServerCert) the mutual-TLS probe.
    Live    Test, plus the SQL-reading readiness script (Test-EcommerceLiveReadiness.ps1, as the service account) when -ServicePython is supplied. Still read-only.
    Report  turns an existing results JSON (-FromJson) into the Markdown report. Executes nothing.
  Result vocabulary: PASS, FAIL, BLOCKED (cannot be done by this account or needs an owner decision), NOT RUN (not executed in this run). A check that was not executed is NEVER PASS.
  Evidence classes: OFFLINE-TESTED, WINDOWS-VERIFIED, LIVE-SQL-VERIFIED, OWNER-BLOCKED, NOT-INTEGRATED. This script can only ever assign WINDOWS-VERIFIED (a check really ran here) or
  LIVE-SQL-VERIFIED (the SQL check really ran and passed); the others come from the repository tests and the owner decisions.
  Owner-controlled items (registry digest approval, EV-A01..EV-A06 ratification, ECOMMERCE_SERVICE_ENABLED, reviewed exceptions, Class B/D, operation:propose, approval:decide) are
  always listed as BLOCKED: this script never changes, activates or approves them and has no parameter that could.
  Nothing here prints a password, key or token; child output is parsed for its status lines and the details are kept as printed by the children (which do not print key material).
  Run it as the account named by -Role from a NON-elevated console, from a folder the account can read (the service account cannot read the checkout: copy the scripts out first).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Plan', 'Test', 'Live', 'Report')][string]$Mode,
    [ValidateSet('Api', 'Service')][string]$Role = 'Api',
    [string]$CheckoutRoot = '',
    [string]$PkiDir = '',
    [string]$ReleaseDir = '',
    [ValidatePattern('^([A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+)?$')][string]$ServiceAccount = '',
    [ValidatePattern('^([A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+)?$')][string]$ApiAccount = '',
    [string]$ServicePython = '',
    [string]$ServerCert = '',
    [string]$ClientCert = '',
    [string]$ClientKey = '',
    [string]$ExpectedClientPin = '',
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [string]$OutDir = '',
    [string]$FromJson = ''
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$results = New-Object System.Collections.Generic.List[object]

function Add-Result([string]$Id, [string]$Check, [string]$Status, [string]$Class, [string]$Detail) {
    $results.Add([pscustomobject]@{ id = $Id; check = $Check; status = $Status; evidence = $Class; detail = $Detail })
}
function Convert-ChildStatus([string]$s) {
    switch ($s) { 'PASS' { 'PASS' } 'FAIL' { 'FAIL' } 'MANUAL' { 'NOT RUN' } 'BLOCKED' { 'BLOCKED' } 'SKIP' { 'NOT RUN' } default { $null } }
}
function Invoke-Child([string]$Id, [string]$Script, [string[]]$Arguments, [string]$Class) {
    $path = Join-Path $here $Script
    if (-not (Test-Path -LiteralPath $path)) { Add-Result $Id $Script 'NOT RUN' 'NOT-INTEGRATED' "script not found next to this one: $Script"; return }
    $argText = (($Arguments | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' ')
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = (Get-Process -Id $PID).Path
    $psi.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $path + '" ' + $argText
    $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true; $psi.UseShellExecute = $false
    $p = [System.Diagnostics.Process]::Start($psi)
    $out = $p.StandardOutput.ReadToEnd(); $err = $p.StandardError.ReadToEnd(); $p.WaitForExit()
    $current = $null
    foreach ($line in ($out -split "`r?`n")) {
        if ($line -match '^\[(PASS|FAIL|MANUAL|BLOCKED|SKIP)\]\s+(.*)$') {
            $current = [pscustomobject]@{ Status = (Convert-ChildStatus $Matches[1]); Name = $Matches[2]; Detail = New-Object System.Collections.Generic.List[string] }
            Add-Result ($Id + ':' + $results.Count) $current.Name $current.Status $Class ''
            $script:lastIndex = $results.Count - 1
        }
        elseif ($line -match '^\s{7}\S' -and $results.Count -gt 0 -and $null -ne $current) {
            $results[$script:lastIndex].detail = (($results[$script:lastIndex].detail + "`n" + $line.Trim()).Trim())
        }
    }
    if ($p.ExitCode -ne 0 -and -not ($results | Where-Object { $_.id -like ($Id + ':*') -and $_.status -eq 'FAIL' })) {
        Add-Result ($Id + ':exit') "$Script exit code" 'FAIL' $Class ("exit code {0}; stderr: {1}" -f $p.ExitCode, ($err.Trim() -replace '\s+', ' '))
    }
    if (-not ($results | Where-Object { $_.id -like ($Id + ':*') })) { Add-Result ($Id + ':none') $Script 'NOT RUN' $Class 'the script produced no status lines (it may have refused to run: read its output by running it directly)' }
}
function Write-Outputs {
    $summary = [ordered]@{ PASS = 0; FAIL = 0; BLOCKED = 0; 'NOT RUN' = 0 }
    foreach ($r in $results) { $summary[$r.status]++ }
    $doc = [ordered]@{ generated = (Get-Date).ToString('s'); mode = $Mode; role = $Role; account = [Security.Principal.WindowsIdentity]::GetCurrent().Name; summary = $summary; results = $results }
    $json = $doc | ConvertTo-Json -Depth 5
    $md = New-Object System.Collections.Generic.List[string]
    $md.Add('# Phase 9 acceptance report'); $md.Add('')
    $md.Add(('Mode **{0}**, role **{1}**, account `{2}`, generated {3}.' -f $Mode, $Role, $doc.account, $doc.generated)); $md.Add('')
    $md.Add(('PASS {0} / FAIL {1} / BLOCKED {2} / NOT RUN {3}. A check that did not run is never counted as PASS.' -f $summary['PASS'], $summary['FAIL'], $summary['BLOCKED'], $summary['NOT RUN'])); $md.Add('')
    $md.Add('| Id | Check | Status | Evidence class | Detail |'); $md.Add('|---|---|---|---|---|')
    foreach ($r in $results) { $md.Add(('| {0} | {1} | {2} | {3} | {4} |' -f $r.id, ($r.check -replace '\|', '/'), $r.status, $r.evidence, (($r.detail -replace '\r?\n', '; ') -replace '\|', '/'))) }
    if ($OutDir -ne '') {
        New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
        Set-Content -LiteralPath (Join-Path $OutDir 'phase9-acceptance.json') -Value $json -Encoding UTF8
        Set-Content -LiteralPath (Join-Path $OutDir 'phase9-acceptance.md') -Value ($md -join "`r`n") -Encoding UTF8
        Write-Host ("Wrote {0} and {1}" -f (Join-Path $OutDir 'phase9-acceptance.json'), (Join-Path $OutDir 'phase9-acceptance.md'))
    }
    $results | ForEach-Object { Write-Host ("[{0}] {1}" -f $_.status, $_.check) }
    Write-Host ''
    Write-Host ('PASS {0}  FAIL {1}  BLOCKED {2}  NOT RUN {3}' -f $summary['PASS'], $summary['FAIL'], $summary['BLOCKED'], $summary['NOT RUN'])
    return $summary
}

$ownerItems = @(
    'Approve the proposed registry digest (the approved registry is not changed by this script)',
    'Ratify event codes EV-A01..EV-A06 (ASSISTANT_EVENT_CODES_RATIFIED is not set by this script)',
    'Set ECOMMERCE_SERVICE_ENABLED (not set by this script)',
    'Reviewed exceptions, Class B/D, operation:propose, approval:decide (not enabled by this script)'
)
$readOnlyPlan = @(
    'identity, ACL and release checks            (Test-Phase9Acceptance.ps1 -Role <Role> -Run)',
    'release integrity and manifest             (Test-EcommerceReleaseIntegrity.ps1 -Run)',
    'listener, owner, loopback binding          (Get-EcommerceServiceStatus.ps1)',
    'mutual TLS: no certificate / TLS 1.2 / pin (ecommerce_mtls_probe.py; needs -ServicePython; the authenticated checks need -ClientCert/-ClientKey, run as the API account)',
    'SQL identity, permissions, nine tables     (Test-EcommerceLiveReadiness.ps1; Live mode; needs -ServicePython; read-only)'
)

if ($Mode -eq 'Report') {
    if ($FromJson -eq '' -or -not (Test-Path -LiteralPath $FromJson)) { Write-Host '[FAIL] -FromJson must name an existing results file'; exit 1 }
    foreach ($r in (Get-Content -LiteralPath $FromJson -Raw | ConvertFrom-Json).results) { Add-Result $r.id $r.check $r.status $r.evidence $r.detail }
    $s = Write-Outputs; exit 0
}
if ($Mode -eq 'Plan') {
    Write-Host 'PLAN (nothing is executed in this mode):'
    $readOnlyPlan | ForEach-Object { Write-Host "  READ-ONLY      $_" }
    Write-Host '  NEEDS ELEVATION  reading the release as an administrator and process owner/path of another account (run the status script from an elevated console)'
    $ownerItems | ForEach-Object { Write-Host "  OWNER-BLOCKED  $_" }
    exit 0
}

$me = [Security.Principal.WindowsIdentity]::GetCurrent()
if (([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { Write-Host '[FAIL] Refusing to run elevated: the acceptance checks are about what the ordinary account can and cannot do.'; exit 1 }
foreach ($need in @(@('CheckoutRoot', $CheckoutRoot), @('PkiDir', $PkiDir), @('ReleaseDir', $ReleaseDir), @('ServiceAccount', $ServiceAccount), @('ApiAccount', $ApiAccount))) {
    if ($need[1] -eq '') { Write-Host ('[FAIL] -{0} is required in {1} mode' -f $need[0], $Mode); exit 1 }
}
$common = @('-Role', $Role, '-CheckoutRoot', $CheckoutRoot, '-PkiDir', $PkiDir, '-ReleaseDir', $ReleaseDir, '-ServiceAccount', $ServiceAccount, '-ApiAccount', $ApiAccount, '-Run')
if ($ExpectedClientPin -ne '') { $common += @('-ExpectedClientPin', $ExpectedClientPin) }
Invoke-Child 'A1' 'Test-Phase9Acceptance.ps1' $common 'WINDOWS-VERIFIED'
$relRole = if ($Role -eq 'Service') { 'Service' } else { 'Api' }
Invoke-Child 'A2' 'Test-EcommerceReleaseIntegrity.ps1' @('-ReleaseDir', $ReleaseDir, '-Role', $relRole, '-ServiceAccount', $ServiceAccount, '-Run') 'WINDOWS-VERIFIED'
# The status script's decision logic, run on THIS machine's Windows PowerShell against built-in mock listeners (it does not look at the real service).
Invoke-Child 'A0' 'Get-EcommerceServiceStatus.ps1' @('-SelfTest') 'WINDOWS-VERIFIED'
$statusArgs = @('-Port', "$Port", '-ServiceAccount', $ServiceAccount); if ($ServicePython -ne '') { $statusArgs += @('-ServicePython', $ServicePython) }
Invoke-Child 'A3' 'Get-EcommerceServiceStatus.ps1' $statusArgs 'WINDOWS-VERIFIED'

if ($ServicePython -ne '' -and $ServerCert -ne '') {
    $probe = Join-Path (Split-Path -Parent $here) 'ecommerce_mtls_probe.py'
    if (Test-Path -LiteralPath $probe) {
        $pa = @('-I', $probe, '--port', "$Port", '--server-cert', $ServerCert)
        if ($ClientCert -ne '' -and $ClientKey -ne '') { $pa += @('--client-cert', $ClientCert, '--client-key', $ClientKey) }
        $text = & $ServicePython @pa 2>&1 | Out-String
        $exit = $LASTEXITCODE
        foreach ($line in ($text -split "`r?`n")) {
            if ($line -match '^\[(PASS|FAIL|NOT RUN)\]\s+(.*)$') { Add-Result ('B:' + $results.Count) ('mTLS probe: ' + $Matches[2]) $Matches[1] 'WINDOWS-VERIFIED' '' }
        }
        if ($exit -ne 0 -and -not ($results | Where-Object { $_.id -like 'B:*' -and $_.status -eq 'FAIL' })) { Add-Result 'B:exit' 'mTLS probe exit code' 'FAIL' 'WINDOWS-VERIFIED' "exit code $exit" }
        if (-not ($results | Where-Object { $_.id -like 'B:*' })) { Add-Result 'B:none' 'mTLS probe' 'NOT RUN' 'WINDOWS-VERIFIED' 'the probe printed no result lines' }
    }
    else { Add-Result 'B:missing' 'mTLS probe' 'NOT RUN' 'NOT-INTEGRATED' 'scripts\ecommerce_mtls_probe.py not found relative to this script' }
}
else { Add-Result 'B:args' 'mTLS probe' 'NOT RUN' 'NOT-INTEGRATED' 'give -ServicePython and -ServerCert (and -ClientCert/-ClientKey as the API account) to run it' }

if ($Mode -eq 'Live') {
    if ($ServicePython -ne '') {
        $ps = (Get-Process -Id $PID).Path
        $live = Join-Path $here 'Test-EcommerceLiveReadiness.ps1'
        $text = & $ps -NoProfile -ExecutionPolicy Bypass -File $live -CheckoutRoot $CheckoutRoot -Python $ServicePython -Run 2>&1 | Out-String
        $exit = $LASTEXITCODE
        $last = (($text -split "`r?`n") | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 3) -join '; '
        $st = if ($exit -eq 0) { 'PASS' } else { 'FAIL' }
        Add-Result 'C1' 'SQL identity, permissions, nine tables (Test-EcommerceLiveReadiness.ps1, exit code only; read its own report)' $st 'LIVE-SQL-VERIFIED' ("exit code {0}; tail: {1}" -f $exit, $last)
    }
    else { Add-Result 'C1' 'SQL identity, permissions, nine tables' 'NOT RUN' 'NOT-INTEGRATED' 'Live mode needs -ServicePython' }
}
else { Add-Result 'C1' 'SQL identity, permissions, nine tables' 'NOT RUN' 'NOT-INTEGRATED' 'not in Test mode: run Live' }
$ownerItems | ForEach-Object -Begin { $i = 0 } -Process { $i++; Add-Result ('O' + $i) $_ 'BLOCKED' 'OWNER-BLOCKED' 'an owner decision; this script does not change or fabricate it' }

$s = Write-Outputs
if ($s['FAIL'] -gt 0) { exit 1 }
exit 0
