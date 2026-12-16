"""Phase 9.10: the owner-facing scripts and documents stay safe and honest. Static checks only; nothing is executed."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.assistant_gov import registry as reg
from app.assistant_gov import registry_proposal as prop

ROOT = Path(__file__).resolve().parents[1]
PS1 = sorted((ROOT / "scripts" / "windows").glob("*.ps1"))
DOCS = [ROOT / "docs" / n for n in ("phase9-owner-actions.md", "phase9-registry-proposal.md", "phase9-performance.md", "phase9-acceptance.md")]


READ_ONLY_SCRIPTS = {"Get-EcommerceServiceStatus.ps1", "Invoke-Phase9Acceptance.ps1"}
CREDENTIAL_PROMPT_SCRIPT = "Start-EcommerceService.ps1"


@pytest.mark.parametrize("path", PS1, ids=lambda p: p.name)
def test_every_windows_script_is_a_dry_run_unless_told_otherwise_and_handles_no_password(path):
    text = path.read_text(encoding="utf-8")
    if path.name not in READ_ONLY_SCRIPTS:      # the status script and the runner never change anything; the runner's own tests assert that
        assert re.search(r"\[switch\]\$(Run|Apply)", text), "an explicit switch is required to act"
    assert not re.search(r"ConvertTo-SecureString|ConvertFrom-SecureString|-Password\b|\bPWD=|\$password\s*=|GetNetworkCredential|/savecred", text, re.I)
    if path.name != CREDENTIAL_PROMPT_SCRIPT:   # only the launcher may ask for the service account's password, and only through the Windows credential prompt
        assert "Get-Credential" not in text
    assert not re.search(r"New-LocalUser|CREATE LOGIN|net user|GRANT |Set-ExecutionPolicy|Invoke-Sqlcmd|OPENAI", text, re.I)


def test_the_readiness_script_refuses_elevation_and_only_calls_the_existing_read_only_validators():
    text = (ROOT / "scripts/windows/Test-EcommerceLiveReadiness.ps1").read_text(encoding="utf-8")
    assert "Refusing to run elevated" in text
    called = set(re.findall(r"scripts\.(\w+)", text))
    assert called == {"check_database_identity", "ecommerce_check", "ecommerce_live_validate"}
    assert "--confirm-live-read-only" in text and "--verify" in text
    for module in called:
        assert (ROOT / "scripts" / f"{module}.py").exists()


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_the_phase9_documents_exist_and_claim_nothing_unverified(path):
    assert path.exists(), path
    text = path.read_text(encoding="utf-8")
    low = text.lower()
    assert "production ready" not in low and "production-ready" not in low
    assert not re.search(r"sk-[A-Za-z0-9]{10,}|password\s*[:=]\s*\S+", text)


def test_the_registry_document_states_the_real_digests():
    text = (ROOT / "docs/phase9-registry-proposal.md").read_text(encoding="utf-8")
    assert prop.proposed_digest() in text and reg.APPROVED_REGISTRY_DIGEST in text
    assert "NOT APPLIED" in text and "ASSISTANT_EVENT_CODES_RATIFIED" in text


def test_the_owner_document_covers_every_step_the_scripts_support_and_names_only_the_ecommerce_database():
    text = (ROOT / "docs/phase9-owner-actions.md").read_text(encoding="utf-8")
    for needle in ("localhost\\YOUR_INSTANCE", "dataops_ecommerce_demo", "dq_reader", "Set-EcommerceServiceAcls.ps1", "Start-EcommerceService.ps1",
                   "Test-EcommerceLiveReadiness.ps1", "scripts.db_grants", "PRIVILEGED", "ecommerce_index_recommendations.sql"):
        assert needle in text, needle
    assert not re.search(r"dataops_sim(_test)?\b(?![^\n]*(never|no |not |without|access to))", text)
    for script in re.findall(r"scripts[\\/]windows[\\/]([\w-]+\.ps1)", text):
        assert (ROOT / "scripts" / "windows" / script).exists(), script


def test_the_service_config_example_has_no_secret_fields_and_the_owner_instance():
    text = (ROOT / "config/ecommerce_service.conf.example").read_text(encoding="utf-8")
    keys = {line.split("=", 1)[0] for line in text.splitlines() if line and not line.startswith("#") and "=" in line}
    assert not {k for k in keys if re.search(r"password|secret|pwd|key$|token|user", k) and k not in {"tls_key_file"}}
    assert "db_server=localhost" in text and "SQLEXPRESS03" not in text and "db_auth" not in text


ACCEPT = ROOT / "scripts/windows/Test-Phase9Acceptance.ps1"


def _accept() -> str:
    return ACCEPT.read_text(encoding="utf-8")


def test_the_acceptance_script_is_read_only_never_reads_a_private_key_and_refuses_elevation():
    text = _accept()
    assert "Refusing to run elevated" in text and "exit 1" in text and re.search(r"\[switch\]\$Run", text)
    assert not re.search(r"icacls(\.exe)?\s+\S*\s*/(grant|deny|reset|remove|inheritance|setowner)", text, re.I)
    assert not re.search(r"Set-Acl|Remove-Item|Set-Content|Out-File|New-Item|Start-Process|Invoke-WebRequest|INSERT INTO|UPDATE |DELETE FROM|ALTER |CREATE ", text)
    for key in ("service-key.pem", "api-client-key.pem", "ia-signing-private.pem"):
        assert not re.search(rf"(ReadAll|Get-Content|Get-FileHash|X509Certificate2)[^\n]*{re.escape(key)}", text)
    keys_block = text.split("# 4 PKI permissions")[1].split("foreach ($f in $publicCerts)")[0]
    assert not re.search(r"ReadAll|Get-Content|Get-FileHash|ReadByte|\.Read\(|StreamReader|CopyTo", keys_block)       # content of a key is never read
    assert text.count("'MANUAL'") + text.count("'BLOCKED'") >= 5


def test_decisions_use_the_security_api_never_icacls_text_and_a_denied_read_is_data():
    text = _accept()
    code = re.sub(r"<#.*?#>", "", text, flags=re.S)
    assert not re.search(r"(&|Start-Process)\s+icacls", code) and "icacls.exe" not in code            # icacls appears only in text for a human admin
    assert "Get-Acl -LiteralPath" in code and "GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])" in code
    assert not re.search(r"-match\s+\(?\[regex\]::Escape\(\$(ServiceAccount|ApiAccount|expected)", code.split("# 5-7 SQL")[0])   # no account-name substring matching of ACLs
    assert "(N)" in text and "icacls renders a full-control deny as (N)" in text
    helper = code.split("function Get-Rules")[1].split("# One line per ACE")[0]
    assert "catch [UnauthorizedAccessException]" in helper and "Denied = $true" in helper and "return" in helper
    assert "AreAccessRulesProtected" in helper
    probe = code.split("function Test-FileReadAccess")[1][:900]
    assert "catch [UnauthorizedAccessException]" in probe and "'denied'" in probe and "FileAccess]::Read" in probe and "Dispose()" in probe
    assert "FileAccess]::Write" not in code and "FileAccess]::ReadWrite" not in code


def test_the_checkout_deny_is_evaluated_as_an_ace_inherited_by_descendants():
    code = re.sub(r"<#.*?#>", "", _accept(), flags=re.S)
    assert "$FULL = 0x1F01FF" in code                                                                    # FullControl, which icacls prints as (N) for a deny
    pred = code.split("function Test-FullDenyInherited")[1].split("\n", 1)[0]
    assert "'Deny'" in pred and "$FULL" in pred and "-band 3) -eq 3" in pred and "Propagation -eq 0" in pred
    checkout = code.split("# 1 ACLs")[1].split("# 4 PKI permissions")[0]
    api_branch = checkout.split("\n} else {\n")[1]
    assert "Get-Rules $CheckoutRoot" in api_branch and "Test-FullDenyInherited" in api_branch
    assert "$_.Inherited" in api_branch and "Get-ChildItem -LiteralPath $CheckoutRoot -Force" in api_branch
    for pinned in ("app\\ecommerce\\guard.py", "app\\ecommerce\\target.py", "app\\db\\readonly_preflight.py"):
        assert pinned in api_branch
    assert "'1 Checkout deny inherited by descendants' 'FAIL'" in api_branch and "($bad -join" in api_branch      # every failing path is printed
    service_branch = checkout.split("\n} else {\n")[0]
    assert "Get-Rules" not in service_branch                                                              # the service role never reads the denied descriptor


def test_each_private_key_has_exactly_one_intended_reader_role_and_private_key_evidence_is_printed():
    text = _accept()
    assert re.search(r"'service-key\.pem'\s*=\s*'Service'", text)
    assert re.search(r"'api-client-key\.pem'\s*=\s*'Api'", text) and re.search(r"'ia-signing-private\.pem'\s*=\s*'Api'", text)
    keys = text.split("# 4 PKI permissions")[1].split("Add-Result '4 private-key DACLs")[0]
    forbidden = keys.split("if (-not $mine) {")[1].split("continue\n    }")[0]
    assert "Get-Rules" not in forbidden
    assert re.search(r"-eq 'denied'\) \{ Add-Result \"4 \$f\" 'PASS'", forbidden)
    assert re.search(r"-eq 'readable'\) \{ Add-Result \"4 \$f\" 'FAIL'", forbidden) and "unexpected result of the access probe" in forbidden
    owned = keys.split("if (-not $mine) {")[1].split("continue\n    }", 1)[1]
    assert "if ($access -ne 'readable') { Add-Result \"4 $f\" 'FAIL'" in owned and "$evidence" in owned and "Format-Rules $info" in owned
    assert "if (-not $info.Ok) { Add-Result \"4 $f\" 'FAIL'" in owned
    for needle in ("access-rules-protected", "inherited entries present", "broad principal allowed", "allow entries beyond the owner, SYSTEM and Administrators"):
        assert needle in owned
    assert "'FAIL' \"missing" in keys


def test_public_certificates_must_be_readable_by_both_roles():
    text = _accept()
    pub = text.split("foreach ($f in $publicCerts) {")[1].split("# 4 pin")[0]
    assert "-eq 'readable'" in pub and "a public certificate must be readable by both accounts" in pub
    assert "$hasApi -and $hasSvc" in pub and "'FAIL'" in pub


def test_a_full_failure_is_never_truncated_and_results_are_printed_as_they_happen():
    text = _accept()
    assert "Format-Table" not in text                                                                    # a table truncates long evidence
    assert "function Add-Result" in text and "Write-Host (\"       \" + $_)" in text.replace("'", '"') or "Write-Host (\"       \"" in text
    assert "SUMMARY" in text and "exit 1" in text


def test_the_manifest_is_verified_against_the_wheel_entries_because_that_is_what_the_builder_hashes(tmp_path):
    import hashlib
    import zipfile

    from scripts import build_ecommerce_service_release as b
    out = tmp_path / "rel"
    wheel = b.build(out)
    on_disk = {p.name for p in out.iterdir()}
    assert on_disk == {wheel.name, "requirements-service.txt", "MANIFEST.sha256"}
    lines = [l.split("  ", 1) for l in (out / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines() if l]
    assert lines and all(name not in on_disk and not (out / name).exists() for _, name in lines)         # a path-under-the-folder check can never pass
    with zipfile.ZipFile(wheel) as z:
        names = {i.filename for i in z.infolist()}
        assert names == {name for _, name in lines}
        assert all(hashlib.sha256(z.read(name)).hexdigest() == digest for digest, name in lines)
    assert wheel.name not in {name for _, name in lines} and "requirements-service.txt" not in {name for _, name in lines}   # not covered by the manifest
    rel = _release()
    assert "ZipFile]::OpenRead" in rel and "HASH MISMATCH" in rel and "expected=" in rel and "actual  =" in rel
    assert "in manifest but not in wheel" in rel and "in wheel but not in manifest" in rel and "-split \"`r?`n\"" in rel
    assert "Join-Path $ReleaseDir $Matches" not in rel
    assert "sha256=" in rel and "the manifest does not cover the wheel file" in rel


RELEASE = ROOT / "scripts/windows/Test-EcommerceReleaseIntegrity.ps1"


def _release() -> str:
    return RELEASE.read_text(encoding="utf-8")


def test_the_release_check_enumerates_the_flat_folder_once_without_recursion_and_names_every_phase():
    text = _release()
    code = re.sub(r"<#.*?#>", "", text, flags=re.S)
    assert "-Recurse" not in code                                                                          # the root cause: a recursive walk of a flat, restricted folder
    assert "Get-ChildItem -LiteralPath $ReleaseDir -File -Force -ErrorAction Stop" in code
    for phase in ("enumeration", "readability", "manifest-parse", "wheel-discovery", "wheel-open", "entry-hash", "compare", "permissions"):
        assert f"[{phase}]" in text, phase
    assert "[IO.FileAccess]::Read" in code and "FileAccess]::Write" not in code and "Set-Content" not in code and "Remove-Item" not in code
    assert "$Matches[2]" in code and "UnauthorizedAccessException" in code
    assert "foreach ($f in $files)" in code and "$unread" in code                                           # every unreadable file is listed, not just the first


def test_a_denied_release_listing_is_pass_for_the_api_role_only_and_never_hides_a_required_access():
    code = re.sub(r"<#.*?#>", "", _release(), flags=re.S)
    block = code.split("if (-not $list.Ok) {")[1].split("$files = @($list.Value)")[0]
    assert "$list.Denied -and $Role -eq 'Api'" in block
    assert "'3 Release folder not readable by the API account' 'PASS'" in block
    assert "'3 Release manifest integrity' 'MANUAL'" in block                                              # integrity is NOT claimed for the API account
    fail_branch = block.split("} else {", 1)[1]
    assert fail_branch.lstrip().startswith("$hint = ''") and "Add-Result '3 Release integrity' 'FAIL'" in fail_branch   # service, admin and any non-denial error fail
    assert "'PASS'" not in fail_branch
    assert "ValidateSet('Service', 'Api', 'Admin')" in code
    assert "'INFO' 'wider than designed" in code                                                           # readable by the API account: reported, integrity still checked


def test_the_acl_design_gives_the_api_account_no_entry_on_the_release_folder():
    acl = (ROOT / "scripts/windows/Set-EcommerceServiceAcls.ps1").read_text(encoding="utf-8")
    line = [l for l in acl.splitlines() if "'/grant:r'" in l and "$ReleaseDir" in l][0]
    assert "$ApiAccount" not in line and "${ServiceAccount}:(OI)(CI)RX" in line                             # why the API role cannot list it


def test_the_main_script_delegates_the_release_check_to_the_companion_and_passes_the_role():
    text = _accept()
    rel = text.split("# 3 release integrity:")[1].split("# 5-7 SQL")[0]
    assert "Test-EcommerceReleaseIntegrity.ps1" in rel and "-Role $Role" in rel and "-PassThru -Run" in rel and "'FAIL' \"companion script not found" in rel
    assert "Get-ChildItem" not in rel                                                                      # no second, divergent enumeration


def test_administrative_dacl_verification_is_separate_and_reported_as_manual():
    text = _accept()
    assert "ADMIN step, separate from this check" in text and "Refusing to run elevated" in text
    line = [l for l in text.splitlines() if "private-key DACLs of the denied keys" in l][0]
    assert "'MANUAL'" in line and "elevated console" in line


def test_the_acceptance_script_braces_and_quotes_balance():
    text = re.sub(r"<#.*?#>", "", _accept(), flags=re.S)
    code = "\n".join(l.split(" #")[0] if not l.lstrip().startswith("#") else "" for l in text.splitlines())
    code = re.sub(r"'[^'\n]*'", "''", code)
    code = re.sub(r'"(?:`.|[^"`\n])*"', '""', code)
    assert code.count("{") == code.count("}") and code.count("(") == code.count(")")


def test_the_pin_helper_uses_the_projects_algorithm_and_refuses_private_keys(tmp_path):
    import subprocess
    import sys

    from scripts import ecommerce_service_pki as pki
    cert, key = pki.make_self_signed("x", client=True)
    (tmp_path / "c.pem").write_bytes(cert)
    (tmp_path / "k.pem").write_bytes(key)
    ok = subprocess.run([sys.executable, str(ROOT / "scripts/ecommerce_cert_pin.py"), str(tmp_path / "c.pem")], capture_output=True, text=True)
    assert ok.returncode == 0 and ok.stdout.split()[-1] == pki.sha256_fingerprint(cert) and len(ok.stdout.split()[-1]) == 64
    bad = subprocess.run([sys.executable, str(ROOT / "scripts/ecommerce_cert_pin.py"), str(tmp_path / "k.pem")], capture_output=True, text=True)
    assert bad.returncode == 3 and "PRIVATE" not in bad.stdout + bad.stderr.replace("private key material", "")


def test_the_companion_reports_elevation_on_a_denied_admin_listing_and_never_refuses_elevation():
    src = _release()
    assert "IsInRole" in src and "elevated=$elevated" in src and "NOT elevated" in src
    assert "Refusing to run elevated" not in src  # the Admin role legitimately needs an elevated console
    main = (ROOT / "scripts/windows/Test-Phase9Acceptance.ps1").read_text(encoding="utf-8")
    assert "Refusing to run elevated" in main  # the account-acceptance script stays non-elevated
    for forbidden in ("icacls", "Set-Acl", "SetAccessControl", "Remove-Item", "-Recurse"):
        assert forbidden not in src


def test_the_sqlcmd_call_receives_the_expanded_read_only_query_and_never_a_literal_variable_name():
    src = (ROOT / "scripts/windows/Test-Phase9Acceptance.ps1").read_text(encoding="utf-8")
    code = re.sub(r"<#.*?#>", "", src, flags=re.S)
    calls = [ln for ln in code.splitlines() if "sqlcmd.exe" in ln and "&" in ln]
    assert len(calls) == 1
    call = calls[0]
    assert "-Q $q" in call and "-Q '" not in call and '-Q "$' not in call      # the variable is passed as an argument, never quoted as literal text
    assert not re.search(r"\$Sql\b", code)                                      # no variable of that name exists; its literal text would reach SQL Server verbatim ($SqlInstance is a different name)
    assert "@'" not in code                                                     # a single-quoted here-string never expands variables
    assert "-E" in call and "-b" in call                                        # Windows authentication of the current account; abort on error
    for secret in ("-P ", "-U ", "-U'"):
        assert secret not in call
    qline = next(ln for ln in code.splitlines() if ln.lstrip().startswith("$q = "))
    assert qline.split("=", 1)[1].lstrip().startswith('"SET NOCOUNT ON;')       # a double-quoted string, so $perm expands
    perm = next(ln for ln in code.splitlines() if ln.lstrip().startswith("$perm = "))
    assert "ForEach-Object" in perm and "-join ' UNION ALL '" in perm
    tables = re.search(r"\$tables = (.+)", code).group(1)
    names = re.findall(r"'(ecom_[a-z_]+)'", tables)
    assert len(names) == 9 and len(set(names)) == 9                             # fixed allow-list, no caller-supplied identifier reaches the query
    # emulate the PowerShell expansion of $perm and check the text SQL Server would receive
    sql = " UNION ALL ".join(
        f"SELECT '{t}' t, HAS_PERMS_BY_NAME('dbo.{t}','OBJECT','SELECT') s, HAS_PERMS_BY_NAME('dbo.{t}','OBJECT','INSERT') i, "
        f"HAS_PERMS_BY_NAME('dbo.{t}','OBJECT','UPDATE') u, HAS_PERMS_BY_NAME('dbo.{t}','OBJECT','DELETE') d" for t in names)
    assert "$" not in sql and sql.count("SELECT '") == 9 and sql.count("'") % 2 == 0 and sql.count("(") == sql.count(")")
    full = qline
    for word in ("INSERT INTO", "UPDATE ecom", "DELETE FROM", "DROP ", "ALTER ", "CREATE ", "GRANT ", "EXEC", "TRUNCATE", "MERGE"):
        assert word not in full.upper().replace("HAS_PERMS_BY_NAME", "")


def test_the_release_permission_check_requires_the_allow_only_dacl_and_never_a_deny_or_a_write_probe():
    code = re.sub(r"<#.*?#>", "", _release(), flags=re.S)
    code = "\n".join(l for l in code.splitlines() if not l.strip().startswith("#"))
    block = code.split("if ($ServiceAccount -ne '') {")[1]
    assert "DenyWrite" not in block and "0x10156" not in block                                  # the old check REQUIRED a deny entry
    assert "-eq 'Deny'" in block and "0x100000" in block and "SYNCHRONIZE" in block              # any deny is a problem; the SYNCHRONIZE overlap is named
    assert "AreAccessRulesProtected" in block and "IsInherited" in block                         # protected DACL, nothing inherited
    assert "$okSids -notcontains $who" in block and "'S-1-5-18', 'S-1-5-32-544', $svcSid" in block  # only SYSTEM, Administrators and the service account
    assert "0xD0156" in block                                                                    # write, append, EA, delete-child, attributes, delete, write-DAC, write-owner
    assert "0x1200A9" in block                                                                   # read and execute is required
    assert "foreach ($f in $files)" in block and "Get-Acl -LiteralPath $f.FullName" in block     # every file inherits the release ACL
    for write in ("WriteAllBytes", "New-Item", "Out-File", "Set-Content", "Add-Content", "Remove-Item", "Set-Acl", "SetAccessControl", "icacls", "[IO.File]::Create"):
        assert write not in code, write                                                          # the check is read-only, not even a probe
    assert 0xD0156 == 0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000
    assert (0x110156 & 0x1200A9) == 0x100000                                                     # the old deny and the RX allow overlap on SYNCHRONIZE only


def test_the_main_script_runs_the_release_permission_check_for_the_service_role_through_the_companion():
    main = (ROOT / "scripts/windows/Test-Phase9Acceptance.ps1").read_text(encoding="utf-8")
    assert "-ServiceAccount $ServiceAccount -PassThru -Run" in main                              # the companion receives the account, so [permissions] runs
    assert "no deny entry" in main and "read and execute only" in main                            # the dry-run plan describes the allow-only design


def test_the_companion_joins_evidence_lines_with_real_line_breaks_not_a_literal_backslash_n():
    src = _release()
    assert "`\\n" not in src                       # a backtick before a backslash is a literal backslash in PowerShell: it printed "\n" on screen
    assert src.count("`n") >= 3
