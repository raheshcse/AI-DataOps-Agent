<#
.SYNOPSIS
  Phase 9.10 consolidated, READ-ONLY Windows acceptance checks. Prints the plan by default; -Run executes the checks.

.DESCRIPTION
  DRY RUN BY DEFAULT: without -Run it only prints what it would look at. With -Run it reads security descriptors (Windows security API), file hashes, wheel entries,
  certificate bytes and, for the SQL checks, runs read-only permission queries with Windows authentication as the CURRENT account.
  It changes no ACL, no file, no SQL object and no permission; it creates no account or login; it asks for and stores no secret; it never
  opens a private key (only its ACL is displayed); it starts nothing. Not privileged: do not run it elevated.

  -Role Api      run from a normal console as the API account:   api-client-key and ia-signing-private readable, service-key DENIED (expected PASS),
                 public certificates readable, identity, release manifest, pin comparison.
  -Role Service  run from a console started AS the service account (dq_reader): service-key readable, api-client-key and ia-signing-private DENIED
                 (expected PASS), public certificates readable, checkout denied, identity, SQL permission queries.
  An expected denial is PASS. A denial where access is required, an unexpected access success, a missing file or any other error is FAIL.

  Every line ends in one of: PASS, FAIL, MANUAL (needs the step named in docs/phase9-acceptance.md), BLOCKED (needs an owner decision).
  The exit code is 1 when any check FAILED, otherwise 0. MANUAL and BLOCKED are NOT passes; this script alone never proves readiness.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Api', 'Service')][string]$Role,
    [Parameter(Mandatory = $true)][string]$CheckoutRoot,
    [Parameter(Mandatory = $true)][string]$PkiDir,
    [Parameter(Mandatory = $true)][string]$ReleaseDir,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+$')][string]$ServiceAccount,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_.-]+\\[A-Za-z0-9_.$-]+$')][string]$ApiAccount,
    [string]$ExpectedClientPin = '',
    [string]$SqlInstance = 'localhost',
    [string]$Database = 'dataops_ecommerce_demo',
    [switch]$Run
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$results = New-Object System.Collections.Generic.List[object]
function Add-Result([string]$Item, [string]$Status, [string]$Detail) {
    $results.Add([pscustomobject]@{ Item = $Item; Status = $Status; Detail = $Detail })
    if ($Run) { Write-Host ("[{0}] {1}" -f $Status, $Item); if ($Detail) { ($Detail -split "`n") | ForEach-Object { Write-Host ("       " + $_) } } }
}
function Plan([string]$Item, [string]$What) { Write-Host "DRY : $Item : $What" }

$me = [Security.Principal.WindowsIdentity]::GetCurrent()
$elevated = ([Security.Principal.WindowsPrincipal]$me).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($Run -and $elevated) { throw 'Refusing to run elevated: run from a normal console as the account for this role.' }
$expected = if ($Role -eq 'Api') { $ApiAccount } else { $ServiceAccount }

$privateKeys = 'service-key.pem', 'api-client-key.pem', 'ia-signing-private.pem'
$publicCerts = 'service-cert.pem', 'api-client-cert.pem', 'ia-verify-public.pem'

# Security descriptors are read through the Windows security API (Get-Acl / SecurityIdentifier / FileSystemRights), never by matching the text that
# icacls prints: icacls renders a full-control deny as (N), abbreviates masks and localises names. Nothing here changes an ACL.
$FULL = 0x1F01FF; $READ = 0x1; $RX = 0x1200A9; $WRITELIKE = 0x10156     # FullControl, ReadData, ReadAndExecute, Write|Append|EA|Attr|Delete|DeleteChild
$BROAD = @{ 'S-1-1-0' = 'Everyone'; 'S-1-5-11' = 'Authenticated Users'; 'S-1-5-32-545' = 'BUILTIN\Users'; 'S-1-15-2-1' = 'ALL APPLICATION PACKAGES'; 'S-1-15-2-2' = 'ALL RESTRICTED APPLICATION PACKAGES' }
$SYSTEM_SID = 'S-1-5-18'; $ADMINS_SID = 'S-1-5-32-544'

function Resolve-AccountSid([string]$Account) {
    try { return ([Security.Principal.NTAccount]$Account).Translate([Security.Principal.SecurityIdentifier]).Value } catch { return $null }
}
function Get-SidLabel([string]$Sid) {
    try { return ([Security.Principal.SecurityIdentifier]$Sid).Translate([Security.Principal.NTAccount]).Value } catch { return $Sid }
}
# Ok / Rules / Protected / Denied / Detail. Never throws: access-denied is data, and so is any other failure.
function Get-Rules([string]$Path) {
    try {
        $acl = Get-Acl -LiteralPath $Path -ErrorAction Stop
        $rules = @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]) | ForEach-Object {
            [pscustomobject]@{ Sid = $_.IdentityReference.Value; Type = "$($_.AccessControlType)"; Rights = [int]$_.FileSystemRights; Inherited = [bool]$_.IsInherited
                               InheritFlags = [int]$_.InheritanceFlags; Propagation = [int]$_.PropagationFlags } })
        return [pscustomobject]@{ Ok = $true; Rules = $rules; Protected = [bool]$acl.AreAccessRulesProtected; Denied = $false; Detail = '' }
    } catch [UnauthorizedAccessException] {
        return [pscustomobject]@{ Ok = $false; Rules = @(); Protected = $false; Denied = $true; Detail = 'access denied reading the security descriptor' }
    } catch {
        return [pscustomobject]@{ Ok = $false; Rules = @(); Protected = $false; Denied = $false; Detail = ('' + $_.Exception.GetType().Name + ': ' + $_.Exception.Message) }
    }
}
# One line per ACE: the evidence printed with every FAIL (account names, masks and flags; nothing secret).
function Format-Rules($Info) {
    $lines = @("  inheritance-protected=$($Info.Protected)")
    foreach ($r in $Info.Rules) {
        $lines += ('  {0,-5} {1}  mask=0x{2:X}  inherited={3}  inheritFlags={4}  propagation={5}' -f $r.Type, (Get-SidLabel $r.Sid), $r.Rights, $r.Inherited, $r.InheritFlags, $r.Propagation)
    }
    return ($lines -join "`n")
}
function Test-FullDenyInherited($Rule) { ($Rule.Type -eq 'Deny') -and (($Rule.Rights -band $FULL) -eq $FULL) -and (($Rule.InheritFlags -band 3) -eq 3) -and ($Rule.Propagation -eq 0) }

# One open-for-read probe, closed immediately; no bytes are read. 'readable' | 'denied' | 'missing' | 'error:<ExceptionType>'
function Test-FileReadAccess([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return 'missing' }
    try {
        $fs = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        $fs.Dispose()
        return 'readable'
    } catch [UnauthorizedAccessException] { return 'denied' }
    catch { return ('error:' + $_.Exception.GetType().Name) }
}

if (-not $Run) {
    Plan '1 Windows ACLs' "security descriptors of $CheckoutRoot (propagating full-control deny for $ServiceAccount, inherited by its descendants), $PkiDir and $ReleaseDir; no broad groups on private keys"
    Plan '2 Account identity' "whoami must equal $expected"
    Plan '3 Release integrity' "Test-EcommerceReleaseIntegrity.ps1: flat listing of $ReleaseDir (the API account has no entry there by design, so a denial is the expected PASS for -Role Api and the integrity is MANUAL); for -Role Service the release DACL is checked (protected; read and execute only for the service account; no deny entry, no write-like allow, no broad group; files inherit) and every wheel entry is hashed against MANIFEST.sha256"
    Plan '4 PKI permissions and pins' "role $Role : keys this role must read are probed readable and their security descriptor inspected; keys it must not read are probed and must be DENIED (their descriptor is not read from this account); public certificates readable by both; pin vs -ExpectedClientPin"
    if ($Role -eq 'Service') {
        Plan '5-7 SQL' "sqlcmd -E -S $SqlInstance -d ${Database}: login/user mapping, role membership, SELECT/INSERT/UPDATE/DELETE on the nine tables, HAS_DBACCESS for dataops_sim*"
    }
    Plan '8-15' 'MANUAL or BLOCKED lines naming the step in docs/phase9-acceptance.md (service health, mTLS, IA, replay, eight tools, governance, workflow, cancellation)'
    Write-Host 'Not run (no -Run). Repeat with -Run from a non-elevated console.'
    return
}

# 2 identity
if ($me.Name -ieq $expected) { Add-Result '2 Account identity' 'PASS' $me.Name } else { Add-Result '2 Account identity' 'FAIL' "running as $($me.Name), expected $expected" }

# 1 ACLs
$svcSid = Resolve-AccountSid $ServiceAccount
$apiSid = Resolve-AccountSid $ApiAccount
if (-not $svcSid -or -not $apiSid) { Add-Result '1 Account resolution' 'FAIL' "could not resolve $ServiceAccount ($svcSid) or $ApiAccount ($apiSid) to a SID" ; $svcSid = "$svcSid"; $apiSid = "$apiSid" }
if ($Role -eq 'Service') {
    # The service account is denied the whole checkout, so reading its descriptor is expected to be refused: not attempted.
    try { $null = Get-ChildItem -LiteralPath $CheckoutRoot -ErrorAction Stop; Add-Result '1 Checkout unreadable as service' 'FAIL' 'the service account can list the checkout' }
    catch [System.UnauthorizedAccessException] { Add-Result '1 Checkout unreadable as service' 'PASS' 'access denied, as required' }
    catch { if ($_.CategoryInfo.Category -eq 'PermissionDenied') { Add-Result '1 Checkout unreadable as service' 'PASS' 'access denied, as required' } else { Add-Result '1 Checkout unreadable as service' 'FAIL' "unexpected error: $($_.Exception.GetType().Name)" } }
    Add-Result '1 Checkout deny entry' 'MANUAL' 'the deny entry itself is verified from the API or an administrator console'
} else {
    $root = Get-Rules $CheckoutRoot
    if (-not $root.Ok) { Add-Result '1 Checkout deny' 'FAIL' "could not read the checkout descriptor: $($root.Detail)" }
    else {
        $deny = @($root.Rules | Where-Object { $_.Sid -eq $svcSid -and (Test-FullDenyInherited $_) })
        $allowSvc = @($root.Rules | Where-Object { $_.Sid -eq $svcSid -and $_.Type -eq 'Allow' })
        if ($deny.Count -ge 1 -and $allowSvc.Count -eq 0) { Add-Result '1 Checkout deny (root ACE)' 'PASS' ("full-control deny for $ServiceAccount, container+object inherit, propagating`n" + (Format-Rules $root)) }
        else { Add-Result '1 Checkout deny (root ACE)' 'FAIL' ("expected exactly a propagating full-control DENY for $ServiceAccount ($svcSid) and no allow entry; found deny=$($deny.Count) allow=$($allowSvc.Count)`n" + (Format-Rules $root)) }
        # descendants: every top-level entry plus the three pinned guard files must carry the INHERITED deny and no explicit allow for the service account
        $sample = @(Get-ChildItem -LiteralPath $CheckoutRoot -Force -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
        foreach ($rel in 'app\ecommerce\guard.py', 'app\ecommerce\target.py', 'app\db\readonly_preflight.py') { $sample += (Join-Path $CheckoutRoot $rel) }
        $bad = @(); $n = 0
        foreach ($path in ($sample | Select-Object -Unique)) {
            $n++
            $d = Get-Rules $path
            if (-not $d.Ok) { $bad += "$path : cannot read descriptor ($($d.Detail))"; continue }
            $inh = @($d.Rules | Where-Object { $_.Sid -eq $svcSid -and $_.Inherited -and ($_.Type -eq 'Deny') -and (($_.Rights -band $FULL) -eq $FULL) })
            $al = @($d.Rules | Where-Object { $_.Sid -eq $svcSid -and $_.Type -eq 'Allow' })
            if ($inh.Count -lt 1) { $bad += "$path : no inherited full-control deny for the service account (inheritance-protected=$($d.Protected))" }
            elseif ($al.Count -gt 0) { $bad += "$path : explicit allow entry for the service account" }
        }
        if ($bad.Count -eq 0) { Add-Result '1 Checkout deny inherited by descendants' 'PASS' "$n sampled entries (all top-level items and the 3 pinned guard files) carry the inherited deny" }
        else { Add-Result '1 Checkout deny inherited by descendants' 'FAIL' ("$($bad.Count) of $n sampled entries do not:`n" + ($bad -join "`n")) }
    }
}

# 4 PKI permissions: role-specific. Each key has ONE intended reader.
$keyOwner = @{ 'service-key.pem' = 'Service'; 'api-client-key.pem' = 'Api'; 'ia-signing-private.pem' = 'Api' }
$mySid = if ($Role -eq 'Api') { $apiSid } else { $svcSid }
$otherSid = if ($Role -eq 'Api') { $svcSid } else { $apiSid }
foreach ($f in $privateKeys) {
    $p = Join-Path $PkiDir $f
    $mine = ($keyOwner[$f] -eq $Role)
    $access = Test-FileReadAccess $p
    if ($access -eq 'missing') { Add-Result "4 $f" 'FAIL' "missing: $p"; continue }
    if (-not $mine) {
        # Intentionally forbidden to this role: the probe must be refused; its descriptor is NOT read from this account.
        if ($access -eq 'denied') { Add-Result "4 $f" 'PASS' "access denied to $expected, as required (descriptor not inspected from this account)" }
        elseif ($access -eq 'readable') { Add-Result "4 $f" 'FAIL' "$expected CAN read a key it must not read" }
        else { Add-Result "4 $f" 'FAIL' "unexpected result of the access probe: $access" }
        continue
    }
    $info = Get-Rules $p
    $evidence = "probe=$access" + $(if ($info.Ok) { "`n" + (Format-Rules $info) } else { "`n  descriptor unreadable: $($info.Detail) (denied=$($info.Denied))" })
    if ($access -ne 'readable') { Add-Result "4 $f" 'FAIL' "$expected must be able to read this key; $evidence"; continue }
    if (-not $info.Ok) { Add-Result "4 $f" 'FAIL' "could not read the descriptor of a key this role owns; $evidence"; continue }
    $problems = @()
    if (-not $info.Protected) { $problems += 'inheritance is not disabled (access-rules-protected is False)' }
    if (@($info.Rules | Where-Object { $_.Inherited }).Count -gt 0) { $problems += 'inherited entries present' }
    $broadHit = @($info.Rules | Where-Object { $_.Type -eq 'Allow' -and $BROAD.ContainsKey($_.Sid) } | ForEach-Object { $BROAD[$_.Sid] })
    if ($broadHit.Count -gt 0) { $problems += ('broad principal allowed: ' + ($broadHit -join ', ')) }
    if (@($info.Rules | Where-Object { $_.Type -eq 'Allow' -and $_.Sid -eq $mySid -and (($_.Rights -band $READ) -eq $READ) }).Count -lt 1) { $problems += "$expected has no allow entry that includes read" }
    if (@($info.Rules | Where-Object { $_.Type -eq 'Allow' -and $_.Sid -eq $otherSid }).Count -gt 0) { $problems += "the other account has an ALLOW entry on a key it must not read" }
    $stray = @($info.Rules | Where-Object { $_.Type -eq 'Allow' -and $_.Sid -notin @($mySid, $SYSTEM_SID, $ADMINS_SID) } | ForEach-Object { Get-SidLabel $_.Sid })
    if ($stray.Count -gt 0) { $problems += ('allow entries beyond the owner, SYSTEM and Administrators: ' + ($stray -join ', ')) }
    if ($problems.Count -eq 0) { Add-Result "4 $f" 'PASS' "readable by $expected; only that account plus SYSTEM and Administrators are allowed, not inherited`n$evidence" }
    else { Add-Result "4 $f" 'FAIL' (($problems -join '; ') + "`n$evidence") }
}
Add-Result '4 private-key DACLs of the denied keys' 'MANUAL' 'ADMIN step, separate from this check: from an elevated console run  icacls <PkiDir>\<key>  (display only) for each key this role cannot read'
foreach ($f in $publicCerts) {
    $p = Join-Path $PkiDir $f
    $access = Test-FileReadAccess $p
    if ($access -eq 'missing') { Add-Result "4 $f" 'FAIL' "missing: $p"; continue }
    if ($access -eq 'readable') { Add-Result "4 $f readable by $expected" 'PASS' '' } else { Add-Result "4 $f readable by $expected" 'FAIL' "a public certificate must be readable by both accounts; probe result: $access" }
    $info = Get-Rules $p
    if (-not $info.Ok) { Add-Result "4 $f ACL" 'FAIL' "could not read the descriptor: $($info.Detail)"; continue }
    $hasApi = @($info.Rules | Where-Object { $_.Type -eq 'Allow' -and $_.Sid -eq $apiSid -and (($_.Rights -band $READ) -eq $READ) }).Count -gt 0
    $hasSvc = @($info.Rules | Where-Object { $_.Type -eq 'Allow' -and $_.Sid -eq $svcSid -and (($_.Rights -band $READ) -eq $READ) }).Count -gt 0
    $broadHit = @($info.Rules | Where-Object { $_.Type -eq 'Allow' -and $BROAD.ContainsKey($_.Sid) })
    if ($hasApi -and $hasSvc -and $broadHit.Count -eq 0) { Add-Result "4 $f ACL" 'PASS' 'both accounts have a read allow entry, no broad groups' }
    else { Add-Result "4 $f ACL" 'FAIL' ("api read=$hasApi service read=$hasSvc broad=$($broadHit.Count)`n" + (Format-Rules $info)) }
}

# 4 pin
try {
    $cert = [Security.Cryptography.X509Certificates.X509Certificate2]::new((Join-Path $PkiDir 'api-client-cert.pem'))
    $sha = [Security.Cryptography.SHA256]::Create()
    $pin = -join ($sha.ComputeHash($cert.RawData) | ForEach-Object { $_.ToString('x2') })
    if ($ExpectedClientPin -eq '') { Add-Result '4 client certificate pin' 'MANUAL' "computed $pin; compare with client_cert_pin in the service config" }
    elseif ($pin -eq $ExpectedClientPin.ToLowerInvariant()) { Add-Result '4 client certificate pin' 'PASS' $pin }
    else { Add-Result '4 client certificate pin' 'FAIL' "computed $pin, expected $ExpectedClientPin" }
} catch { Add-Result '4 client certificate pin' 'FAIL' "could not read the certificate: $($_.Exception.GetType().Name)" }

# 3 release integrity: delegated to the standalone companion so the same logic can also run from a copy outside the checkout (the service account is denied the
# checkout and so cannot run THIS script). The release folder is flat and has no entry for the API account by design: for -Role Api a denied listing is the
# expected, least-privilege result (PASS) and the integrity itself is MANUAL; for -Role Service a denial is a FAIL. Phases are named in every message.
$companion = Join-Path $PSScriptRoot 'Test-EcommerceReleaseIntegrity.ps1'
if (-not (Test-Path -LiteralPath $companion)) { Add-Result '3 Release integrity' 'FAIL' "companion script not found next to this script: $companion" }
else {
    try {
        foreach ($r in @(& $companion -ReleaseDir $ReleaseDir -Role $Role -ServiceAccount $ServiceAccount -PassThru -Run)) { if ($r -and $r.PSObject.Properties['Status']) { Add-Result $r.Item $r.Status $r.Detail } }
    } catch { Add-Result '3 Release integrity' 'FAIL' "companion failed: $($_.Exception.GetType().Name): $($_.Exception.Message)" }
}

# 5-7 SQL (service role only; read-only queries as the current Windows account)
$tables = 'ecom_customers', 'ecom_geolocation', 'ecom_orders', 'ecom_order_items', 'ecom_order_payments', 'ecom_order_reviews', 'ecom_products', 'ecom_sellers', 'ecom_category_translation'
if ($Role -eq 'Service') {
    $sqlcmd = Get-Command sqlcmd.exe -ErrorAction SilentlyContinue
    if (-not $sqlcmd) { Add-Result '5-7 SQL' 'MANUAL' 'sqlcmd.exe not found; run the queries in docs/phase9-acceptance.md in SSMS as the service account' }
    else {
        $perm = ($tables | ForEach-Object { "SELECT '$_' t, HAS_PERMS_BY_NAME('dbo.$_','OBJECT','SELECT') s, HAS_PERMS_BY_NAME('dbo.$_','OBJECT','INSERT') i, HAS_PERMS_BY_NAME('dbo.$_','OBJECT','UPDATE') u, HAS_PERMS_BY_NAME('dbo.$_','OBJECT','DELETE') d" }) -join ' UNION ALL '
        $q = "SET NOCOUNT ON; SELECT 'login', SUSER_SNAME(); SELECT 'dbuser', USER_NAME(); SELECT 'owner', IS_MEMBER('db_owner'), 'reader', IS_MEMBER('db_datareader'), 'writer', IS_MEMBER('db_datawriter'); $perm; SELECT 'sim', HAS_DBACCESS('dataops_sim'), HAS_DBACCESS('dataops_sim_test'), HAS_DBACCESS('dataops_demo_test');"
        $out = & sqlcmd.exe -S $SqlInstance -d $Database -E -b -h -1 -W -s '|' -Q $q 2>&1
        if ($LASTEXITCODE -ne 0) { Add-Result '5-7 SQL' 'FAIL' 'sqlcmd did not connect or a query failed (output withheld)' }
        else {
            $text = $out | Out-String
            if ($text -match [regex]::Escape($ServiceAccount)) { Add-Result '5 SQL login and user mapping' 'PASS' "login $ServiceAccount" } else { Add-Result '5 SQL login and user mapping' 'FAIL' 'the connection did not resolve to the service account' }
            if ($text -match 'owner\|0\|reader\|0\|writer\|0') { Add-Result '5 Role memberships' 'PASS' 'db_owner, db_datareader, db_datawriter all 0' } else { Add-Result '5 Role memberships' 'FAIL' 'a broad role membership is present or unreadable' }
            $badRows = @($out | Where-Object { $_ -match '^ecom_' } | Where-Object { $_ -notmatch '\|1\|0\|0\|0\s*$' })
            if (@($out | Where-Object { $_ -match '^ecom_' }).Count -eq 9 -and $badRows.Count -eq 0) { Add-Result '6 Nine-table read-only' 'PASS' 'SELECT=1, INSERT/UPDATE/DELETE=0 on all nine' } else { Add-Result '6 Nine-table read-only' 'FAIL' "$($badRows.Count) table row(s) differ, or not all nine were returned" }
            if ($text -match 'sim\|0\|0\|0') { Add-Result '7 Simulation isolation' 'PASS' 'no access to dataops_sim, dataops_sim_test, dataops_demo_test' } else { Add-Result '7 Simulation isolation' 'FAIL' 'a simulation database is accessible' }
        }
    }
}
Add-Result '8 Service health' 'MANUAL' 'service not started by this script; see docs/phase9-acceptance.md step 8'
Add-Result '9 Mutual TLS' 'MANUAL' 'offline tests prove TLS 1.3 + client certificate; the live handshake is step 9'
Add-Result '10-12 IA, replay, eight tools' 'BLOCKED' 'needs the owner-approved registry (production admission is refused today) and a running service'
Add-Result '13-14 Governance evidence, workflow' 'BLOCKED' 'same owner decision (registry digest, EV-A01..EV-A06 ratification)'
Add-Result '15 Cancellation and failure' 'BLOCKED' 'same owner decision; offline behaviour is covered by tests/test_p99_route.py'

Write-Host ''
Write-Host 'SUMMARY'
$results | ForEach-Object { Write-Host ('  [{0}] {1}' -f $_.Status, $_.Item) }
$failed = @($results | Where-Object { $_.Status -eq 'FAIL' }).Count
Write-Host "FAILED: $failed   (MANUAL and BLOCKED are not passes)"
if ($failed -gt 0) { exit 1 } else { exit 0 }
