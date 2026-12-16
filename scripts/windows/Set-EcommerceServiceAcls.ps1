<#
.SYNOPSIS
  Restricts who can read the Ecommerce Diagnostics Service's keys, who can use its release, and denies the service account the WHOLE main checkout.

.DESCRIPTION
  PRIVILEGED when -Apply is given (elevated PowerShell). DRY RUN BY DEFAULT: without -Apply this script only PRINTS the icacls commands it
  would run (each line starts with "DRY :"; with -Apply the same line starts with "RUN :"). It creates NO account, changes NO group
  membership, touches NO SQL Server object, generates NO certificate and installs nothing. It edits file-system ACLs only on the three
  folders named below, and never on any other folder or on any account other than the two named.

  Every ACL command goes through ONE function (Invoke-Acl), so the dry run is exactly the list of commands that -Apply executes.

  What it sets
    * $CheckoutRoot  EXPLICIT DENY of the service account (Full control, inherited by every subfolder and file). A deny beats every allow
                     that is inherited from a parent such as "Authenticated Users:(M)", so the service account cannot read, list or change
                     anything in the checkout: .git, source, tests, docs, configuration, .env, .dev, data, logs, keys, everything.
                     Only the ONE deny entry of the service account on this folder is replaced; no other account's entry and no folder
                     above the checkout is touched. After applying, the script inspects every descendant and FAILS if one has inheritance
                     switched off or carries its own explicit ALLOW entry, because an explicit allow would outrank the inherited deny.
    * $PkiDir        each key/certificate file gets its own protected ACL (inheritance removed, so BUILTIN\Users, Authenticated Users,
                     APPLICATION PACKAGES and other inherited entries cannot apply). SYSTEM and Administrators: full control.
                     api-client-key.pem, ia-signing-private.pem : read by the API account only (explicit deny for the service account)
                     service-key.pem                            : read by the service account only (explicit deny for the API account)
                     service-cert.pem, api-client-cert.pem, ia-verify-public.pem : public; read by both accounts
                     The directory itself lets both accounts list/traverse THIS folder only; that entry is not inherited by the files.
    * $ReleaseDir    SYSTEM and Administrators: full control; the service account: read and execute ONLY. Nobody else has any entry
                     (inheritance removed; entries on the files are reset to inherit). There is deliberately NO deny entry: a deny of
                     (W,D,DC) is the mask 0x110156, which includes SYNCHRONIZE (0x100000) and therefore stops the service account from
                     opening or listing the release at all, even with an allow of read and execute. Holding no write permission at all is the
                     least-privilege design; the service account cannot write, append, delete, delete children or change the DACL or owner.

  Safety checks that stop the script before any command is printed: the checkout must contain app\ecommerce\guard.py (so a parent such as
  C:\Rahesh cannot be passed by mistake); the PKI folder, the release folder and the optional service Python folder must be OUTSIDE the
  checkout, and the checkout must not be inside them; the release folder must not be empty; the two accounts must differ.

.PARAMETER ServicePythonDir
  Optional. Only VALIDATED (must lie outside the checkout, so the deny cannot cut the service off from its interpreter); never modified.

.EXAMPLE
  .\Set-EcommerceServiceAcls.ps1 -PkiDir C:\ProgramData\VSL-EcommerceService\pki -ReleaseDir C:\ProgramData\VSL-EcommerceService\release `
      -ServiceAccount 'RAHESHLAPTOP\dq_reader' -ApiAccount 'RAHESHLAPTOP\rahes' -CheckoutRoot 'C:\path\to\main\checkout'
  (prints commands)  then the same with -Apply from an elevated PowerShell after review.
  -ReleaseOnly applies (or prints) ONLY section 3, the release; the checkout deny and the PKI file ACLs are skipped entirely and not touched.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PkiDir,
    [Parameter(Mandatory = $true)][string]$ReleaseDir,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+$')][string]$ServiceAccount,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+$')][string]$ApiAccount,
    [Parameter(Mandatory = $true)][string]$CheckoutRoot,
    [string]$ServicePythonDir,
    [switch]$ReleaseOnly,
    [switch]$Apply
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($ServiceAccount -eq $ApiAccount) { throw 'The service account and the API account must be different identities.' }

function Get-FullPath([string]$Path) { return [System.IO.Path]::GetFullPath($Path).TrimEnd('\') }
function Test-Inside([string]$Child, [string]$Parent) {
    return ((Get-FullPath $Child) + '\').StartsWith(((Get-FullPath $Parent) + '\'), [System.StringComparison]::OrdinalIgnoreCase)
}

# The single place where an ACL command is printed or run.
function Invoke-Acl([string[]]$IcaclsArgs) {
    $line = 'icacls ' + (($IcaclsArgs | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' ')
    if ($Apply) { Write-Host "RUN : $line"; & icacls @IcaclsArgs | Out-Host; if ($LASTEXITCODE -ne 0) { throw "icacls failed: $line" } }
    else        { Write-Host "DRY : $line" }
}

# --- checks that run before anything is printed or changed
foreach ($p in $PkiDir, $ReleaseDir, $CheckoutRoot) { if (-not (Test-Path -LiteralPath $p -PathType Container)) { throw "Folder not found: $p" } }
if (-not (Test-Path -LiteralPath (Join-Path $CheckoutRoot 'app\ecommerce\guard.py'))) { throw "Not the main checkout (app\ecommerce\guard.py not found): $CheckoutRoot" }
foreach ($p in $PkiDir, $ReleaseDir) {
    if ((Test-Inside $p $CheckoutRoot) -or (Test-Inside $CheckoutRoot $p)) { throw "The checkout and $p must not contain each other: the service needs its own folder outside the checkout." }
}
if ((Test-Inside $PkiDir $ReleaseDir) -or (Test-Inside $ReleaseDir $PkiDir)) { throw 'The PKI folder and the release folder must not contain each other.' }
if ($ServicePythonDir) {
    if (-not (Test-Path -LiteralPath $ServicePythonDir -PathType Container)) { throw "Folder not found: $ServicePythonDir" }
    if ((Test-Inside $ServicePythonDir $CheckoutRoot) -or (Test-Inside $CheckoutRoot $ServicePythonDir)) { throw 'The service Python environment must be outside the checkout.' }
}
if (-not (Get-ChildItem -LiteralPath $ReleaseDir -Force | Select-Object -First 1)) { throw "The release folder is empty: $ReleaseDir" }
$PkiFiles = 'service-cert.pem', 'api-client-cert.pem', 'ia-verify-public.pem', 'service-key.pem', 'api-client-key.pem', 'ia-signing-private.pem'
foreach ($f in $PkiFiles) { if (-not (Test-Path -LiteralPath (Join-Path $PkiDir $f) -PathType Leaf)) { throw "Missing PKI file: $(Join-Path $PkiDir $f)" } }

if (-not $ReleaseOnly) {
# --- 1. the whole checkout is closed to the service account (the old per-folder denies are no longer needed)
Invoke-Acl @($CheckoutRoot, '/remove:d', $ServiceAccount)
Invoke-Acl @($CheckoutRoot, '/deny', "${ServiceAccount}:(OI)(CI)F")
if ($Apply) {
    $bad = @(Get-ChildItem -LiteralPath $CheckoutRoot -Recurse -Force | ForEach-Object {
        $acl = Get-Acl -LiteralPath $_.FullName
        if ($acl.AreAccessRulesProtected -or @($acl.Access | Where-Object { -not $_.IsInherited -and $_.AccessControlType -eq 'Allow' }).Count -gt 0) { $_.FullName }
    })
    if ($bad.Count -gt 0) { throw ("These items do not simply inherit the deny (inheritance off, or an explicit allow entry): " + (($bad | Select-Object -First 20) -join '; ') + ". Fix them, then run again.") }
    Write-Host 'CHECK: every descendant of the checkout inherits the deny.'
}
else { Write-Host "DRY : (with -Apply) check that every descendant of $CheckoutRoot inherits the deny: no inheritance-off item, no explicit allow entry" }

# --- 2. the PKI folder: this folder only for traversal; every file has its own protected ACL
Invoke-Acl @($PkiDir, '/reset')
Invoke-Acl @($PkiDir, '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F')
Invoke-Acl @($PkiDir, '/inheritance:r')
Invoke-Acl @($PkiDir, '/grant:r', "${ServiceAccount}:(RX)", "${ApiAccount}:(RX)")
foreach ($f in 'service-cert.pem', 'api-client-cert.pem', 'ia-verify-public.pem') {
    Invoke-Acl @((Join-Path $PkiDir $f), '/reset')
    Invoke-Acl @((Join-Path $PkiDir $f), '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F')
    Invoke-Acl @((Join-Path $PkiDir $f), '/inheritance:r')
    Invoke-Acl @((Join-Path $PkiDir $f), '/grant:r', "${ServiceAccount}:(R)", "${ApiAccount}:(R)")
}
foreach ($f in 'service-key.pem') {
    Invoke-Acl @((Join-Path $PkiDir $f), '/reset')
    Invoke-Acl @((Join-Path $PkiDir $f), '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F')
    Invoke-Acl @((Join-Path $PkiDir $f), '/inheritance:r')
    Invoke-Acl @((Join-Path $PkiDir $f), '/grant:r', "${ServiceAccount}:(R)")
    Invoke-Acl @((Join-Path $PkiDir $f), '/deny', "${ApiAccount}:(R,RX)")
}
foreach ($f in 'api-client-key.pem', 'ia-signing-private.pem') {
    Invoke-Acl @((Join-Path $PkiDir $f), '/reset')
    Invoke-Acl @((Join-Path $PkiDir $f), '/grant:r', '*S-1-5-18:F', '*S-1-5-32-544:F')
    Invoke-Acl @((Join-Path $PkiDir $f), '/inheritance:r')
    Invoke-Acl @((Join-Path $PkiDir $f), '/grant:r', "${ApiAccount}:(R)")
    Invoke-Acl @((Join-Path $PkiDir $f), '/deny', "${ServiceAccount}:(R,RX)")
}

}
else { Write-Host 'SKIP : -ReleaseOnly: the checkout deny and every PKI file ACL are left exactly as they are (not read, not reset, not changed).' }

# --- 3. the release: read and execute for the service account, no write for anyone but SYSTEM and Administrators
Invoke-Acl @($ReleaseDir, '/reset')
Invoke-Acl @($ReleaseDir, '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', "${ServiceAccount}:(OI)(CI)RX")
Invoke-Acl @($ReleaseDir, '/inheritance:r')
Invoke-Acl @((Join-Path $ReleaseDir '*'), '/reset', '/T', '/C')
if ($Apply) {
    $svcSid = ([Security.Principal.NTAccount]$ServiceAccount).Translate([Security.Principal.SecurityIdentifier]).Value
    $okSids = @('S-1-5-18', 'S-1-5-32-544', $svcSid)
    $writeLike = 0xD0156      # WRITE_DATA, APPEND_DATA, WRITE_EA, DELETE_CHILD, WRITE_ATTRIBUTES, DELETE, WRITE_DAC, WRITE_OWNER
    $relProblems = New-Object System.Collections.Generic.List[string]
    $svcRx = New-Object System.Collections.Generic.List[string]
    $racl = Get-Acl -LiteralPath $ReleaseDir
    if (-not $racl.AreAccessRulesProtected) { $relProblems.Add('inheritance is not removed from the release folder') }
    @($racl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) | ForEach-Object {
        $who = $_.IdentityReference.Value
        $mask = [int]$_.FileSystemRights
        if ("$($_.AccessControlType)" -eq 'Deny') { $relProblems.Add('deny entry for ' + $who + ' (mask 0x' + ('{0:X}' -f $mask) + '); a deny that includes SYNCHRONIZE blocks reading') }
        elseif ($okSids -notcontains $who) { $relProblems.Add('allow entry for ' + $who) }
        elseif ($who -eq $svcSid) {
            if (($mask -band $writeLike) -ne 0) { $relProblems.Add('the service account has a write-like allow') }
            if (($mask -band 0x1200A9) -eq 0x1200A9) { $svcRx.Add($who) }
        }
    }
    if ($svcRx.Count -lt 1) { $relProblems.Add('the service account has no read-and-execute allow') }
    @(Get-ChildItem -LiteralPath $ReleaseDir -Recurse -Force) | ForEach-Object {
        $item = $_.FullName
        $ia = Get-Acl -LiteralPath $item
        if ($ia.AreAccessRulesProtected -or @($ia.Access | Where-Object { -not $_.IsInherited }).Count -gt 0) { $relProblems.Add('does not simply inherit: ' + $item) }
    }
    if ($relProblems.Count -gt 0) { throw ('The release ACL is not as designed: ' + ($relProblems -join '; ')) }
    Write-Host 'CHECK: the release is protected; SYSTEM and Administrators full control; the service account read and execute only; no deny entry; every file inherits.'
}
else { Write-Host "DRY : (with -Apply) check that $ReleaseDir is protected, has no deny entry and no write-like allow for the service account, and that every file inherits" }

if (-not $Apply) { Write-Host 'Dry run only. Review the commands, then repeat with -Apply from an elevated PowerShell.' }
