<#
.SYNOPSIS
  Owner-run, READ-ONLY readiness checks for the Ecommerce diagnostics (Phase 9.4 / 9.10). Prints the plan by default.

.DESCRIPTION
  DRY RUN BY DEFAULT: without -Run this only PRINTS the commands. With -Run it executes ONLY the existing read-only validators
  as the CURRENT Windows account, so start it from a console that runs as <machine>\dq_reader (see docs/phase9-owner-actions.md).
  It never asks for, reads or stores a password, creates no account or login, applies no SQL grant, changes no permission, writes
  nothing to SQL Server, and contacts no model-provider endpoint. NOT privileged: do not run it elevated, and do not run it as an
  administrator (the guard would refuse an admin identity, which is the point).

  Steps
    1. python -m scripts.check_database_identity        identity, original login, database (read-only query)
    2. python -m scripts.ecommerce_check --verify       the guard's live read-only target verification, counts only
    3. python -m scripts.ecommerce_live_validate --confirm-live-read-only --output <report>   the full MCP validation record

.EXAMPLE
  .\Test-EcommerceLiveReadiness.ps1 -CheckoutRoot C:\Rahesh\X verba\Projects\VSL-Governed-DataOps-Agent-v0.2.0-main -Python C:\path\to\.venv\Scripts\python.exe
  (prints)   then the same with -Run from the dq_reader console.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CheckoutRoot,
    [Parameter(Mandatory = $true)][string]$Python,
    [string]$ReportDir = (Join-Path $env:TEMP 'ecommerce-live-readiness'),
    [switch]$Run
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

foreach ($p in $CheckoutRoot, $Python) { if (-not (Test-Path -LiteralPath $p)) { throw "Not found: $p" } }
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if ($Run -and $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Refusing to run elevated: run as the dedicated read-only account, not as an administrator.'
}
$report = Join-Path $ReportDir 'ecommerce_live_validation.json'
$steps = @(
    @('identity',  @('-m', 'scripts.check_database_identity')),
    @('guard + target', @('-m', 'scripts.ecommerce_check', '--verify')),
    @('live validation', @('-m', 'scripts.ecommerce_live_validate', '--confirm-live-read-only', '--output', $report))
)
Write-Host "Current account: $([Security.Principal.WindowsIdentity]::GetCurrent().Name)  (must be <machine>\dq_reader)"
foreach ($s in $steps) {
    $line = "`"$Python`" " + ($s[1] -join ' ')
    if ($Run) {
        Write-Host "RUN : $($s[0]) : $line"
        Push-Location $CheckoutRoot
        try { & $Python @($s[1]) | Out-Host; if ($LASTEXITCODE -ne 0) { throw "Step '$($s[0])' did not verify (exit $LASTEXITCODE). Stop and read the output; do not retry as another account." } }
        finally { Pop-Location }
    } else { Write-Host "DRY : $($s[0]) : $line" }
}
if (-not $Run) { Write-Host 'Nothing was run (no -Run).' }
