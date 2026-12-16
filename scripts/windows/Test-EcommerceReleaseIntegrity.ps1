<#
.SYNOPSIS
  Phase 9.10: READ-ONLY integrity check of one Ecommerce service release folder. Standalone: it needs nothing from the checkout, so it can be copied
  anywhere and run by an account that may read the release (the service account, or an administrator in a console of your choice).

.DESCRIPTION
  The release folder is FLAT: the wheel, requirements-service.txt and MANIFEST.sha256. MANIFEST.sha256 lists the entries INSIDE the wheel (path relative to the
  wheel root and the SHA-256 of that entry's bytes), exactly as scripts/build_ecommerce_service_release.py writes it. This script therefore checks, in order, and
  names the phase in which anything fails:
    [enumeration] [readability] [manifest-parse] [wheel-discovery] [wheel-open] [entry-hash] [compare] [permissions]
  It opens files for reading only, changes nothing, starts nothing and prints no key or credential. Nothing is rebuilt. Without -Run it prints its plan.
  An access-denied is reported with the phase and the account; it is never silently swallowed and never turned into a pass for a role that must read the release.

  -Role Service  the account that runs the service must be able to read the release (a denial is FAIL).
  -Role Api      the API account has NO entry on the release folder by design (docs/phase9-owner-actions.md C.4): a denial at [enumeration] is the EXPECTED result and is
                 reported as PASS (least privilege), and the integrity result is then MANUAL (run this script as the service account or from an admin console).
                 If the API account can nevertheless read it, the full check runs and an INFO line records that the access is wider than designed.
  -Role Admin    an account that may read the release for verification (for example an elevated console); a denial is FAIL.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ReleaseDir,
    [Parameter(Mandatory = $true)][ValidateSet('Service', 'Api', 'Admin')][string]$Role,
    [string]$ServiceAccount = '',
    [switch]$PassThru,
    [switch]$Run
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$results = New-Object System.Collections.Generic.List[object]
function Add-Result([string]$Item, [string]$Status, [string]$Detail) {
    $results.Add([pscustomobject]@{ Item = $Item; Status = $Status; Detail = $Detail })
    if (-not $PassThru) { Write-Host ("[{0}] {1}" -f $Status, $Item); if ($Detail) { ($Detail -split "`n") | ForEach-Object { Write-Host ("       " + $_) } } }
}
function Get-Phase([string]$Phase, [scriptblock]$Body) {
    # Runs one phase; returns @{ Ok; Value; Denied; Detail }. An exception is data labelled with the phase, never swallowed.
    try { return @{ Ok = $true; Value = (& $Body); Denied = $false; Detail = '' } }
    catch [UnauthorizedAccessException] { return @{ Ok = $false; Value = $null; Denied = $true; Detail = "[$Phase] UnauthorizedAccessException: $($_.Exception.Message)" } }
    catch { return @{ Ok = $false; Value = $null; Denied = $false; Detail = "[$Phase] $($_.Exception.GetType().Name): $($_.Exception.Message)" } }
}
$who = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$elevated = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $Run) {
    Write-Host "DRY : [enumeration] flat listing of $ReleaseDir (no recursion); expected entries: one .whl, requirements-service.txt, MANIFEST.sha256"
    Write-Host 'DRY : [readability] open each file for read and close it; [manifest-parse]; [wheel-discovery]; [wheel-open]; [entry-hash] SHA-256 of every wheel entry; [compare]'
    Write-Host 'Not run (no -Run).'
    return
}

# [enumeration]: the release is flat, so enumerate ONE level only (a recursive walk would also demand access to children that do not exist).
$list = Get-Phase 'enumeration' { @(Get-ChildItem -LiteralPath $ReleaseDir -File -Force -ErrorAction Stop) }
if (-not $list.Ok) {
    if ($list.Denied -and $Role -eq 'Api') {
        Add-Result '3 Release folder not readable by the API account' 'PASS' "expected: the API account has no entry on the release folder (least privilege). Running as $who.`n$($list.Detail)"
        Add-Result '3 Release manifest integrity' 'MANUAL' 'not checkable from the API account by design: run Test-EcommerceReleaseIntegrity.ps1 -Role Service as the service account, or -Role Admin from an administrator console'
    } else {
        $hint = ''
        if ($list.Denied -and $Role -eq 'Admin' -and -not $elevated) { $hint = "`nThis console is NOT elevated (the Administrators group is deny-only in this token). Open 'Run as administrator' and repeat; do not change the ACL." }
        Add-Result '3 Release integrity' 'FAIL' "running as $who, role $Role, elevated=$elevated. $($list.Detail)$hint"
    }
    if ($PassThru) { return $results }
    if (@($results | Where-Object { $_.Status -eq 'FAIL' }).Count -gt 0) { exit 1 } else { exit 0 }
}
$files = @($list.Value)
if ($Role -eq 'Api') { Add-Result '3 Release folder readable by the API account' 'INFO' 'wider than designed (the release ACL gives the API account no entry); integrity is still verified below' }
$names = @($files | ForEach-Object { $_.Name })
$wheels = @($files | Where-Object { $_.Extension -eq '.whl' })
Add-Result '3 Release layout' $(if ($wheels.Count -eq 1 -and $names -contains 'requirements-service.txt' -and $names -contains 'MANIFEST.sha256') { 'PASS' } else { 'FAIL' }) ("files: " + ($names -join ', '))

# [readability]
$unread = @()
foreach ($f in $files) {
    $r = Get-Phase 'readability' { $s = [IO.File]::Open($f.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite); $s.Dispose(); $true }
    if (-not $r.Ok) { $unread += "$($f.Name): $($r.Detail)" }
}
if ($unread.Count -eq 0) { Add-Result '3 Release files readable' 'PASS' "$($files.Count) files readable by $who" } else { Add-Result '3 Release files readable' 'FAIL' ($unread -join "`n") }

# [manifest-parse]
$expectedHash = @{}; $malformed = @()
$mp = Get-Phase 'manifest-parse' { Get-Content -LiteralPath (Join-Path $ReleaseDir 'MANIFEST.sha256') -Raw }
if (-not $mp.Ok) { Add-Result '3 Release manifest' 'FAIL' $mp.Detail }
else {
    foreach ($line in ($mp.Value -split "`r?`n")) {
        $line = $line.TrimStart([char]0xFEFF)
        if ($line.Trim() -eq '') { continue }
        if ($line -match '^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$') { $expectedHash[($Matches[2] -replace '\\', '/')] = $Matches[1].ToLowerInvariant() } else { $malformed += $line }
    }
    if ($expectedHash.Count -eq 0 -or $malformed.Count -gt 0) { Add-Result '3 Release manifest' 'FAIL' "[manifest-parse] $($expectedHash.Count) parsed entries, $($malformed.Count) malformed line(s):`n$($malformed -join "`n")" }
    elseif ($wheels.Count -ne 1) { Add-Result '3 Release manifest' 'FAIL' "[wheel-discovery] expected exactly one .whl, found $($wheels.Count)" }
    else {
        # [wheel-open] and [entry-hash]
        $ow = Get-Phase 'wheel-open' { Add-Type -AssemblyName System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::OpenRead($wheels[0].FullName) }
        if (-not $ow.Ok) { Add-Result '3 Release manifest' 'FAIL' $ow.Detail }
        else {
            $zip = $ow.Value; $problems = @(); $seen = @{}; $sha = [Security.Cryptography.SHA256]::Create()
            try {
                foreach ($e in $zip.Entries) {
                    if ($e.FullName.EndsWith('/')) { continue }
                    $h = Get-Phase 'entry-hash' { $st = $e.Open(); try { -join ($sha.ComputeHash($st) | ForEach-Object { $_.ToString('x2') }) } finally { $st.Dispose() } }
                    if (-not $h.Ok) { $problems += "$($e.FullName): $($h.Detail)"; continue }
                    $seen[$e.FullName] = $true
                    if (-not $expectedHash.ContainsKey($e.FullName)) { $problems += "[compare] in wheel but not in manifest: $($e.FullName)  actual=$($h.Value)" }
                    elseif ($expectedHash[$e.FullName] -ne $h.Value) { $problems += "[compare] HASH MISMATCH $($e.FullName)`n    expected=$($expectedHash[$e.FullName])`n    actual  =$($h.Value)" }
                }
            } finally { $zip.Dispose() }
            foreach ($k in $expectedHash.Keys) { if (-not $seen.ContainsKey($k)) { $problems += "[compare] in manifest but not in wheel: $k  expected=$($expectedHash[$k])" } }
            if ($problems.Count -eq 0) { Add-Result '3 Release manifest' 'PASS' "$($expectedHash.Count) wheel entries match MANIFEST.sha256 ($($wheels[0].Name))" }
            else { Add-Result '3 Release manifest' 'FAIL' ("$($problems.Count) difference(s) in $($wheels[0].Name):`n" + ($problems -join "`n")) }
        }
        $hh = Get-Phase 'entry-hash' { (Get-FileHash -LiteralPath $wheels[0].FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
        if ($hh.Ok) { Add-Result '3 Release file hashes (record these)' 'INFO' "the manifest does not cover the wheel file or requirements-service.txt themselves; record this value when the release is built`n  $($wheels[0].Name)  sha256=$($hh.Value)" }
    }
}

# [permissions]: only when asked and only through the security API. Nothing is written, not even a probe: "cannot modify or delete" is established from the
# descriptor (no write-like allow, no group that could confer one, no inherited entry). The live write attempt is tests/test_p93_windows_acl.py, run by the owner.
# The designed DACL is PROTECTED and holds exactly: SYSTEM full control, Administrators full control, the service account read and execute. There is NO deny
# entry: a deny of (W,D,DC) is mask 0x110156, which includes SYNCHRONIZE (0x100000) and stops the service account opening or listing the release at all.
if ($ServiceAccount -ne '') {
    $pp = Get-Phase 'permissions' {
        $svcSid = ([Security.Principal.NTAccount]$ServiceAccount).Translate([Security.Principal.SecurityIdentifier]).Value
        $okSids = @('S-1-5-18', 'S-1-5-32-544', $svcSid)
        $writeLike = 0xD0156      # WRITE_DATA, APPEND_DATA, WRITE_EA, DELETE_CHILD, WRITE_ATTRIBUTES, DELETE, WRITE_DAC, WRITE_OWNER
        $problems = New-Object System.Collections.Generic.List[string]
        $evidence = New-Object System.Collections.Generic.List[string]
        $acl = Get-Acl -LiteralPath $ReleaseDir -ErrorAction Stop
        $evidence.Add('inheritance-protected=' + $acl.AreAccessRulesProtected)
        if (-not $acl.AreAccessRulesProtected) { $problems.Add('inheritance is not protected: entries (Users, Authenticated Users, Application Packages ...) can be inherited from the parent') }
        $rx = 0
        foreach ($r in @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))) {
            $mask = [int]$r.FileSystemRights
            $who = $r.IdentityReference.Value
            $kind = "$($r.AccessControlType)"
            $evidence.Add(('{0}  {1}  mask=0x{2:X}  inherited={3}  inheritFlags={4}' -f $kind, $who, $mask, $r.IsInherited, [int]$r.InheritanceFlags))
            if ($r.IsInherited) { $problems.Add('inherited entry for ' + $who) }
            if ($kind -eq 'Deny') {
                $why = ''
                if (($mask -band 0x100000) -ne 0) { $why = ' and it includes SYNCHRONIZE (0x100000), which blocks opening and listing even with a read allow' }
                $problems.Add('deny entry for ' + $who + ' (mask 0x' + ('{0:X}' -f $mask) + ')' + $why)
            }
            elseif ($okSids -notcontains $who) { $problems.Add('allow entry for ' + $who + ' (no Users, Authenticated Users, Everyone, Application Packages or any other principal may appear)') }
            elseif ($who -eq $svcSid) {
                if (($mask -band $writeLike) -ne 0) { $problems.Add('the service account has a write, append, delete, delete-child, write-DAC or write-owner allow (mask 0x' + ('{0:X}' -f $mask) + ')') }
                if (($mask -band 0x1200A9) -eq 0x1200A9) { $rx++ }
            }
        }
        if ($rx -lt 1) { $problems.Add('the service account has no read-and-execute allow') }
        foreach ($f in $files) {
            $fa = Get-Acl -LiteralPath $f.FullName -ErrorAction Stop
            if ($fa.AreAccessRulesProtected -or @($fa.Access | Where-Object { -not $_.IsInherited }).Count -gt 0) { $problems.Add('file does not simply inherit the release ACL: ' + $f.Name) }
        }
        [pscustomobject]@{ Problems = @($problems); Evidence = @($evidence) }
    }
    if (-not $pp.Ok) { Add-Result '3 Release permissions for the service account' 'FAIL' $pp.Detail }
    elseif ($pp.Value.Problems.Count -eq 0) { Add-Result '3 Release permissions for the service account' 'PASS' ("protected DACL; SYSTEM and Administrators full control; the service account read and execute only; no deny entry, no write-like allow, no broad group; every file inherits`n" + ($pp.Value.Evidence -join "`n")) }
    else { Add-Result '3 Release permissions for the service account' 'FAIL' (($pp.Value.Problems -join "`n") + "`n" + ($pp.Value.Evidence -join "`n")) }
}

if ($PassThru) { return $results }
Write-Host ''
$failed = @($results | Where-Object { $_.Status -eq 'FAIL' }).Count
Write-Host "FAILED: $failed"
if ($failed -gt 0) { exit 1 } else { exit 0 }
