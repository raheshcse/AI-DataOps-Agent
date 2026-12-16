"""Security review of scripts/windows/Set-EcommerceServiceAcls.ps1.

These tests run on Linux against (a) the script text and (b) a MODEL of NTFS/icacls fed with the commands the script itself contains
(tests/acl_model.py). They show the plan is logically right. They do NOT show that Windows behaves like the model: the Windows-only
acceptance tests in tests/test_p93_windows_acl.py do that, run by the owner as each account, and are skipped here."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.acl_model import ADMINS, SCRIPT, SYSTEM, Ace, Tree, apply_plan, plan, quote, run_icacls
from tests.acl_model import RIGHTS

TEXT = SCRIPT.read_text(encoding="utf-8")
CODE = "\n".join(l for l in re.sub(r"<#.*?#>", "", TEXT, flags=re.S).splitlines() if not l.strip().startswith("#"))

DQ, API, OTHER = r"RAHESHLAPTOP\dq_reader", r"RAHESHLAPTOP\rahes", r"RAHESHLAPTOP\guest"
AUTH, USERS, PACKAGES, EVERYONE = "AUTH", "USERS", "APPPACKAGES", "EVERYONE"
CHECKOUT = r"C:\Rahesh\X verba\Projects\VSL-Governed-DataOps-Agent-v0.2.0-main\VSL-Governed-DataOps-Agent-v0.2.0-main"
PKI = r"C:\ProgramData\VSL-EcommerceService\pki"
RELEASE = r"C:\ProgramData\VSL-EcommerceService\release"
ENV = {"PkiDir": PKI, "ReleaseDir": RELEASE, "ServiceAccount": DQ, "ApiAccount": API, "CheckoutRoot": CHECKOUT}
KEYS = {"service": "service-key.pem", "api": "api-client-key.pem", "ia": "ia-signing-private.pem"}
PUBLIC = ("service-cert.pem", "api-client-cert.pem", "ia-verify-public.pem")
CHECKOUT_FILES = (r".git\objects\ab\0123", r".git\config", r"app\ecommerce\guard.py", r"tests\test_x.py", r"docs\a.md", r"config\c.yaml", ".env",
                  r".dev\dev_auth.json", r"data\governance_ledger.jsonl", r"logs\app.log", "README.md")
DQ_TOKEN = {DQ, AUTH, USERS, EVERYONE, PACKAGES}
API_TOKEN = {API, AUTH, USERS, EVERYONE}
API_ADMIN_TOKEN = {API, ADMINS, AUTH, USERS, EVERYONE}
OTHER_TOKEN = {OTHER, AUTH, USERS, EVERYONE}


def ace(kind, sid, rights, oi=True, ci=True) -> Ace:
    return Ace(kind, sid, frozenset(RIGHTS[rights]), oi, ci)


def world(with_stale_entries: bool = True) -> Tree:
    """The machine as the review found it: C:\\Rahesh gives Authenticated Users Modify to everything below it."""
    t = Tree()
    t.add("C:", True)
    t.add(r"C:\Rahesh", True, ace("allow", AUTH, "M"), ace("allow", SYSTEM, "F"))
    t.add(r"C:\Rahesh\Other", True)
    t.add(r"C:\Rahesh\Other\secret.txt", False)
    t.add(r"C:\Rahesh\X verba", True)
    t.add(r"C:\Rahesh\X verba\Projects", True)
    t.add(r"C:\Rahesh\X verba\Projects\VSL-Governed-DataOps-Agent-v0.2.0-main", True)
    t.add(CHECKOUT, True)
    seen: set[str] = set()
    for rel in CHECKOUT_FILES:
        parts = rel.split("\\")
        for i in range(1, len(parts)):
            d = CHECKOUT + "\\" + "\\".join(parts[:i])
            if d not in seen:
                t.add(d, True)
                seen.add(d)
        t.add(CHECKOUT + "\\" + rel, False)
    t.add(r"C:\ProgramData", True, ace("allow", USERS, "RX"), ace("allow", AUTH, "M"), ace("allow", PACKAGES, "RX"))
    t.add(r"C:\ProgramData\VSL-EcommerceService", True)
    t.add(PKI, True)
    for f in (*KEYS.values(), *PUBLIC):
        extra = (ace("allow", USERS, "R", False, False),) if with_stale_entries else ()      # e.g. an explicit Users entry left by a copy
        t.add(PKI + "\\" + f, False, *extra)
    t.add(RELEASE, True)
    for rel in (r"ecommerce_service\__main__.py", r"ecommerce_service\sub\mod.py", "requirements-service.txt"):
        parts = rel.split("\\")
        for i in range(1, len(parts)):
            d = RELEASE + "\\" + "\\".join(parts[:i])
            if d.lower() not in t.nodes:
                t.add(d, True)
        t.add(RELEASE + "\\" + rel, False, ace("allow", USERS, "M", False, False))              # an explicit Modify on a file
    return t


def applied(**kw) -> Tree:
    t = world(**kw)
    apply_plan(t, ENV)
    return t


def can(t: Tree, path: str, token, right: str) -> bool:
    return t.allowed(t.get(path), token, right)


# ------------------------------------------------------------------------------- 1-3 the whole checkout
def test_the_model_reproduces_the_finding_before_the_script_runs():
    t = world()
    for rel in ("", *CHECKOUT_FILES):                                           # dq_reader really could read and modify everything
        path = CHECKOUT + ("\\" + rel if rel else "")
        assert can(t, path, DQ_TOKEN, "R") and can(t, path, DQ_TOKEN, "W")


def test_after_the_script_dq_reader_has_no_access_to_the_checkout_root_or_anything_below_it():
    t = applied()
    for node in (t.get(CHECKOUT), *t.descendants(t.get(CHECKOUT))):
        for right in ("R", "X", "W", "D", "DC"):
            assert not can(t, node.path, DQ_TOKEN, right), (node.path, right)


@pytest.mark.parametrize("rel", CHECKOUT_FILES)
def test_the_denial_reaches_each_child_directory_and_file_by_inheritance_alone(rel):
    t = applied()
    node = t.get(CHECKOUT + "\\" + rel)
    assert not can(t, node.path, DQ_TOKEN, "R")
    assert not node.explicit and not node.protected                           # nothing was written on the child: it inherits the deny
    assert any(a.kind == "deny" and a.sid == DQ for a, inherited, _ in t.effective(node) if inherited)


def test_authenticated_users_modify_from_the_parent_is_overridden_for_dq_reader_only():
    t = applied()
    assert can(t, CHECKOUT + r"\README.md", {AUTH}, "W")                       # other holders of Authenticated Users keep it
    assert can(t, CHECKOUT + r"\README.md", OTHER_TOKEN, "R") and can(t, CHECKOUT + r"\.env", API_TOKEN, "R")
    assert not can(t, CHECKOUT + r"\README.md", DQ_TOKEN, "W")


def test_the_per_folder_secret_denies_are_gone_because_the_whole_checkout_deny_covers_them():
    for name in (".env", ".dev", "'data'", "'logs'"):
        assert name not in CODE
    assert not re.search(r"foreach \(\$rel in", CODE)
    commands = plan(ENV)
    assert [c for c in commands if c[0].startswith(CHECKOUT)] == [[CHECKOUT, "/remove:d", DQ], [CHECKOUT, "/deny", f"{DQ}:(OI)(CI)F"]]


def test_the_checkout_root_must_be_the_real_checkout_and_the_script_guards_the_service_folders():
    for needle in (r"app\ecommerce\guard.py", "must not contain each other", "outside the checkout", "release folder is empty", "Mandatory = $true)][string]$CheckoutRoot"):
        assert needle in CODE, needle
    assert "Recurse" in CODE and "AreAccessRulesProtected" in CODE and "IsInherited" in CODE


# ----------------------------------------------------------------------------- 4-6 PKI separation and public certificates
@pytest.mark.parametrize("api_token", [API_TOKEN, API_ADMIN_TOKEN], ids=["api-plain", "api-in-administrators"])
def test_api_and_service_private_keys_are_separated(api_token):
    t = applied()
    k = lambda name: f"{PKI}\\{name}"                                        # noqa: E731
    assert can(t, k(KEYS["api"]), api_token, "R") and can(t, k(KEYS["ia"]), api_token, "R")
    assert not can(t, k(KEYS["api"]), DQ_TOKEN, "R") and not can(t, k(KEYS["ia"]), DQ_TOKEN, "R")
    assert can(t, k(KEYS["service"]), DQ_TOKEN, "R")
    assert not can(t, k(KEYS["service"]), api_token, "R")                       # even when the API account is an administrator: explicit deny


def test_system_and_administrators_keep_full_control_of_every_pki_item():
    t = applied()
    for name in (*KEYS.values(), *PUBLIC):
        for right in ("R", "W", "P"):
            assert can(t, f"{PKI}\\{name}", {SYSTEM}, right) and can(t, f"{PKI}\\{name}", {ADMINS}, right)
    assert can(t, PKI, {ADMINS}, "W") and can(t, PKI, {SYSTEM}, "W")


@pytest.mark.parametrize("stale", [True, False])
def test_no_other_group_keeps_inherited_or_stale_access_to_any_pki_file(stale):
    t = applied(with_stale_entries=stale)
    for name in (*KEYS.values(), *PUBLIC):
        for token in ({USERS}, {AUTH}, {PACKAGES}, {EVERYONE}, OTHER_TOKEN):
            assert not can(t, f"{PKI}\\{name}", token, "R"), (name, token)
    for token in ({USERS}, {AUTH}, {PACKAGES}, OTHER_TOKEN):
        assert not can(t, PKI, token, "X")


def test_the_child_files_not_just_the_folder_carry_their_own_protected_acl():
    t = applied()
    for name in (*KEYS.values(), *PUBLIC):
        node = t.get(f"{PKI}\\{name}")
        assert node.protected and all(not inherited for _, inherited, _ in t.effective(node))
        assert {a.sid for a in node.explicit if a.kind == "allow"} <= {SYSTEM, ADMINS, DQ, API}


def test_directory_access_is_traversal_only_and_does_not_flow_to_the_private_key_files():
    t = applied()
    folder = t.get(PKI)
    for who in (DQ, API):
        assert can(t, PKI, {who}, "R") and can(t, PKI, {who}, "X") and not can(t, PKI, {who}, "W")
        assert next(a for a in folder.explicit if a.sid == who and a.kind == "allow").ci is False        # not inheritable
    assert not can(t, f"{PKI}\\{KEYS['api']}", {DQ}, "R") and not can(t, f"{PKI}\\{KEYS['service']}", {API}, "R")


@pytest.mark.parametrize("name", PUBLIC)
def test_both_identities_can_read_the_public_certificates_but_not_change_them(name):
    t = applied()
    for token in (DQ_TOKEN, API_TOKEN):
        assert can(t, f"{PKI}\\{name}", token, "R") and not can(t, f"{PKI}\\{name}", token, "W")
    assert not can(t, f"{PKI}\\{name}", OTHER_TOKEN, "R")


# ----------------------------------------------------------------------------------------------------- 7 release
def test_the_service_account_can_read_and_execute_the_release_but_not_change_it():
    t = applied()
    release = t.get(RELEASE)
    broad = {AUTH, USERS, EVERYONE, PACKAGES, API, OTHER}
    for node in (release, *t.descendants(release)):
        # enumerate the directory / read the manifest / open the wheel: R and X both need SYNCHRONIZE as well
        assert can(t, node.path, DQ_TOKEN, "R") and can(t, node.path, DQ_TOKEN, "X") and can(t, node.path, DQ_TOKEN, "S"), node.path
        # no write, append, modify, delete, delete-child, write-DAC or write-owner
        for right in ("W", "D", "DC", "P"):
            assert not can(t, node.path, DQ_TOKEN, right), (node.path, right)
        assert can(t, node.path, {ADMINS}, "W") and can(t, node.path, {SYSTEM}, "W")
        for who in broad:                                                                 # no broad group, and not even the API account
            assert not can(t, node.path, {who}, "R"), (node.path, who)
        assert not can(t, node.path, OTHER_TOKEN, "R") and not can(t, node.path, {USERS}, "R")
        assert not node.explicit or node is release                                     # the explicit Modify on the files was reset away
        assert not any(a.kind == "deny" for a, _i, _d in t.effective(node)), node.path  # NO deny entry: the absence of a write grant is the design
    assert release.protected                                                              # nothing is inherited from C:\ProgramData (Users, Authenticated Users, Application Packages)
    assert all(not n.protected for n in t.descendants(release))                           # the files inherit the release folder's entries
    assert {(a.kind, a.sid) for a in release.explicit} == {("allow", SYSTEM), ("allow", ADMINS), ("allow", DQ)}
    dq = next(a for a in release.explicit if a.sid == DQ)
    assert dq.rights == frozenset(RIGHTS["RX"]) and dq.oi and dq.ci


def test_the_previous_generic_write_deny_blocked_reading_and_the_allow_only_dacl_does_not():
    """Regression for the Windows finding: (W,D,DC) is mask 0x110156, which includes SYNCHRONIZE (0x100000)."""
    t = world()
    run_icacls(t, [RELEASE, "/reset"])
    run_icacls(t, [RELEASE, "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", f"{DQ}:(OI)(CI)RX"])
    run_icacls(t, [RELEASE, "/inheritance:r"])
    run_icacls(t, [RELEASE, "/deny", f"{DQ}:(OI)(CI)(W,D,DC)"])
    run_icacls(t, [RELEASE + "\\*", "/reset", "/T", "/C"])
    path = RELEASE + r"\requirements-service.txt"
    assert "S" in RIGHTS["W"] and "S" in RIGHTS["RX"]                                   # the modelled masks overlap on SYNCHRONIZE
    assert not can(t, RELEASE, DQ_TOKEN, "S") and not can(t, RELEASE, DQ_TOKEN, "R")   # the deny wins over the RX allow: it cannot even list the folder
    assert not can(t, path, DQ_TOKEN, "R")                                              # ...nor open a file in it
    assert can(t, path, {ADMINS}, "R")                                                  # Administrators are unaffected, which is why an elevated run passed
    fixed = applied()
    assert can(fixed, RELEASE, DQ_TOKEN, "R") and can(fixed, path, DQ_TOKEN, "R")       # the allow-only DACL permits reading
    assert not any(can(fixed, path, DQ_TOKEN, r) for r in ("W", "D", "DC", "P"))        # and still prevents every write-like right


def test_the_release_plan_contains_no_deny_for_anyone():
    release_lines = [c for c in plan(ENV) if c[0] in (RELEASE, RELEASE + "\\*")]
    assert release_lines and not any(c[1] == "/deny" for c in release_lines)
    assert not any("(W" in " ".join(c) for c in release_lines)
    assert not re.search(r"/deny[^\n]*\$ReleaseDir|ReleaseDir[^\n]*'/deny'", CODE)   # no deny is written for the release in the script text


def test_a_broad_write_grant_on_a_parent_folder_cannot_reach_the_protected_release():
    """Without a deny entry, protection rests on the protected DACL: nothing inherited from a parent applies. (A broad grant written directly ON the release
    folder by someone else would apply, which is why the acceptance script reports any entry beyond SYSTEM, Administrators and the service account.)"""
    t = applied()
    run_icacls(t, [r"C:\ProgramData\VSL-EcommerceService", "/grant", f"{AUTH}:(OI)(CI)M"])
    run_icacls(t, [r"C:\ProgramData", "/grant", f"{USERS}:(OI)(CI)M"])
    path = RELEASE + r"\requirements-service.txt"
    assert not any(can(t, path, DQ_TOKEN, r) for r in ("W", "D", "DC", "P"))
    assert can(t, path, DQ_TOKEN, "R")


# ------------------------------------------------------------------------------------------- 8 repeated application
def test_applying_twice_gives_the_identical_state_and_no_duplicate_entries():
    once, twice = applied(), world()
    for _ in range(2):
        apply_plan(twice, ENV)
    assert once.snapshot() == twice.snapshot()
    for node in {id(n): n for n in twice.nodes.values()}.values():
        keys = [(a.kind, a.sid, a.rights, a.oi, a.ci) for a in node.explicit]
        assert len(keys) == len(set(keys)), node.path
    deny = [a for a in twice.get(CHECKOUT).explicit if a.kind == "deny"]
    assert len(deny) == 1 and deny[0].sid == DQ


def test_a_stale_deny_from_an_earlier_run_is_replaced_not_stacked():
    t = world()
    run_icacls(t, [CHECKOUT, "/deny", f"{DQ}:(OI)(CI)(R,RX)"])                  # what the previous version of the script would have left
    apply_plan(t, ENV)
    assert [(a.sid, a.rights) for a in t.get(CHECKOUT).explicit if a.kind == "deny"] == [(DQ, frozenset(RIGHTS["F"]))]


# ------------------------------------------------------------------------------------ 9 the dry run is the real list
def test_every_acl_command_goes_through_one_function_so_dry_run_equals_apply():
    assert len(re.findall(r"& icacls", CODE)) == 1 and len(re.findall(r"icacls\s+@", CODE)) == 1
    body = re.search(r"function Invoke-Acl.*?\n\}", CODE, flags=re.S).group(0)
    assert "$line = 'icacls '" in body and 'Write-Host "RUN : $line"' in body and 'Write-Host "DRY : $line"' in body
    assert body.count("& icacls @IcaclsArgs") == 1
    outside = CODE.replace(body, "")
    assert not re.search(r"(?<!Invoke-Acl )\bicacls\b(?! @)", re.sub(r"'[^']*'|\"[^\"]*\"", "", outside))
    assert not re.search(r"Set-Acl|SetAccessControl|takeown|Add-Member", CODE)


def test_a_dry_run_for_the_current_paths_is_exactly_this_list():
    got = [quote(c) for c in plan(ENV)]
    assert got == GOLDEN


GOLDEN = [
    rf'icacls "{CHECKOUT}" /remove:d {DQ}',
    rf'icacls "{CHECKOUT}" /deny {DQ}:(OI)(CI)F',
    f"icacls {PKI} /reset",
    f"icacls {PKI} /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F",
    f"icacls {PKI} /inheritance:r",
    f"icacls {PKI} /grant:r {DQ}:(RX) {API}:(RX)",
    *[line for f in PUBLIC for line in (f"icacls {PKI}\\{f} /reset", f"icacls {PKI}\\{f} /grant:r *S-1-5-18:F *S-1-5-32-544:F",
                                        f"icacls {PKI}\\{f} /inheritance:r", f"icacls {PKI}\\{f} /grant:r {DQ}:(R) {API}:(R)")],
    f"icacls {PKI}\\service-key.pem /reset", f"icacls {PKI}\\service-key.pem /grant:r *S-1-5-18:F *S-1-5-32-544:F",
    f"icacls {PKI}\\service-key.pem /inheritance:r", f"icacls {PKI}\\service-key.pem /grant:r {DQ}:(R)",
    f"icacls {PKI}\\service-key.pem /deny {API}:(R,RX)",
    *[line for f in ("api-client-key.pem", "ia-signing-private.pem") for line in (
        f"icacls {PKI}\\{f} /reset", f"icacls {PKI}\\{f} /grant:r *S-1-5-18:F *S-1-5-32-544:F", f"icacls {PKI}\\{f} /inheritance:r",
        f"icacls {PKI}\\{f} /grant:r {API}:(R)", f"icacls {PKI}\\{f} /deny {DQ}:(R,RX)")],
    f"icacls {RELEASE} /reset",
    f"icacls {RELEASE} /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F {DQ}:(OI)(CI)RX",
    f"icacls {RELEASE} /inheritance:r",
    f"icacls {RELEASE}\\* /reset /T /C",
]


def test_the_plan_names_only_the_three_folders_and_the_two_accounts():
    for command in plan(ENV):
        assert command[0].startswith((CHECKOUT, PKI, RELEASE)), command
        for arg in command[2:]:
            if ":" in arg:
                assert arg.split(":")[0] in {DQ, API, SYSTEM, ADMINS}, command


def test_no_broad_principal_is_ever_granted_anything():
    joined = " ".join(" ".join(c) for c in plan(ENV))
    assert not re.search(r"Everyone|Users|Authenticated|S-1-1-0|S-1-5-11|S-1-5-32-545", joined, flags=re.I)
    assert not re.search(r"Everyone|BUILTIN\\Users|Authenticated Users", CODE, flags=re.I)
    for command in plan(ENV):
        if command[1] in ("/grant", "/grant:r"):
            for arg in command[2:]:
                if arg.split(":")[0] in {DQ, API}:
                    assert not re.search(r"\(F\)|:F$|\(M\)|:M$|\(W\)", arg), command
    assert not re.search(r"/T", " ".join(" ".join(c) for c in plan(ENV) if c[0] != RELEASE + "\\*"))


# --------------------------------------------------------------------------------------- 10 nothing else changes
def test_unrelated_folders_users_and_projects_are_left_exactly_as_they_were():
    before, after = world(), applied()
    touched = {n.path for n in [after.get(CHECKOUT), *after.descendants(after.get(CHECKOUT)), after.get(PKI), *after.descendants(after.get(PKI)),
                                after.get(RELEASE), *after.descendants(after.get(RELEASE))]}
    pairs = {id(n): n for n in before.nodes.values()}
    for node in pairs.values():
        if node.path in touched:
            continue
        assert before.snapshot([node]) == after.snapshot([after.get(node.path)]), node.path
    assert before.get(r"C:\Rahesh").explicit == after.get(r"C:\Rahesh").explicit
    # an unrelated user's access to the unrelated project and to the main checkout is unchanged
    for path in (r"C:\Rahesh\Other\secret.txt", CHECKOUT + r"\.env", CHECKOUT + r"\app\ecommerce\guard.py"):
        for right in ("R", "W"):
            assert can(before, path, OTHER_TOKEN, right) == can(after, path, OTHER_TOKEN, right)
    assert can(after, r"C:\Rahesh\Other\secret.txt", DQ_TOKEN, "R")                  # the service account is not cut off from unrelated projects (not asked)


def test_the_checkout_changes_consist_of_the_single_deny_entry_and_nothing_else():
    before, after = world(), applied()
    for n in (after.get(CHECKOUT), *after.descendants(after.get(CHECKOUT))):
        b = before.get(n.path)
        added = [a for a in n.explicit if a not in b.explicit]
        assert (added == [Ace("deny", DQ, frozenset(RIGHTS["F"]), True, True)]) == (n.path == CHECKOUT), n.path
        assert n.protected == b.protected and [a for a in b.explicit if a not in n.explicit] == []


def test_no_account_group_certificate_sql_or_vsl_object_is_touched():
    for banned in ("New-LocalUser", "net user", "net localgroup", "Add-LocalGroupMember", "Set-ExecutionPolicy", "Invoke-Sqlcmd", "sqlcmd", "GRANT ",
                   "CREATE LOGIN", "openssl", "New-SelfSignedCertificate", "Export-", "ConvertTo-SecureString", "Get-Credential", "-Password"):
        assert banned.lower() not in CODE.lower(), banned
    assert "Set-StrictMode" in CODE and "ErrorActionPreference = 'Stop'" in CODE and "[switch]$Apply" in CODE
    assert not re.search(r"\$Apply\s*=\s*\$true", CODE)


# ------------------------------------------------------------------------------------------- 9 release-only mode
def test_release_only_mode_skips_the_checkout_and_every_pki_acl_and_changes_only_the_release():
    assert "[switch]$ReleaseOnly" in TEXT and "[switch]$Apply" in TEXT
    start = CODE.index("if (-not $ReleaseOnly) {")
    skip = CODE.index("else { Write-Host 'SKIP : -ReleaseOnly")
    release_start = CODE.index("Invoke-Acl @($ReleaseDir, '/reset')")
    assert start < skip < release_start
    for m in re.finditer(r"Invoke-Acl @\(.*\)", CODE):                                  # every command that names the checkout or a PKI path is inside the skipped region
        line = m.group(0)
        inside = start < m.start() < skip
        if "$CheckoutRoot" in line or "$PkiDir" in line:
            assert inside, line
        else:
            assert not inside, line
    # the model: applying only the release commands leaves the checkout and PKI entries exactly as they were
    t = world()
    before = {p: t.snapshot([t.get(p)]) for p in (CHECKOUT, PKI, *(PKI + "\\" + f for f in (*KEYS.values(), *PUBLIC)))}
    for command in plan(ENV):
        if command[0].startswith(RELEASE):
            run_icacls(t, command)
    after = {p: t.snapshot([t.get(p)]) for p in before}
    assert after == before
    path = RELEASE + r"\requirements-service.txt"
    assert can(t, path, DQ_TOKEN, "R") and not any(can(t, path, DQ_TOKEN, r) for r in ("W", "D", "DC", "P"))
