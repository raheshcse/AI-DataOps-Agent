# Phase 9 remediation report

Date: 2026-12-13. Evidence labels: **executed here** (Linux engineering environment), **reported by the owner** (a Windows run whose output the owner pasted; not re-executed by engineering), **not run**.
Nothing in this report was executed on Windows by the engineering work, and no ACL, certificate, SQL permission, registry or governance setting was changed.

## 1. Baseline before editing (read-only `git`)
Branch `phase-7-implementation-sync`, HEAD `805c521044295070dbd91c0e2c12dd1924d539b3`, 121 working-tree entries (35 modified, 86 untracked), 0 staged. Guard files unchanged:
`guard.py` 3cdea612…, `target.py` efbcaef4…, `readonly_preflight.py` 48d89854… (full values in docs/phase9-acceptance.md history). No commit or push was made.

## 2. Issues, root causes, fixes
| # | Issue | Root cause | Fix | Status |
|---|---|---|---|---|
| 1 | Acceptance run aborted at `icacls` on `service-key.pem` | the API account is intentionally denied that key; `icacls` access-denied terminated the run | role-specific key checks: a key the role must not read is only probed and must be REFUSED (PASS); never inspected from that account | fixed; owner-reported PASS for `service-key.pem` |
| 2 | Checkout deny reported FAIL | text match on `icacls` output; a full-control deny prints as `(N)` | decisions from the Windows security API (SIDs, masks, inheritance flags); deny ACE plus inherited deny on all top-level entries and the 3 guard files | fixed; owner-reported PASS (root ACE, 36 sampled entries) |
| 3 | `api-client-key` / `ia-signing-private` reported FAIL | brittle text matching of `icacls` output (cause not isolated from the owner's table) | evaluated from access entries (protection, inheritance, broad principals, other account, stray allows) with full per-ACE evidence | fixed; owner-reported PASS |
| 4 | Release manifest FAIL (1) | the script looked for the manifest's paths under the release folder; `MANIFEST.sha256` lists entries INSIDE the wheel | verify the wheel's entries against the manifest | fixed |
| 5 | Release manifest FAIL (2): `UnauthorizedAccessException` on the release folder | the script began with a **recursive** `Get-ChildItem` on a flat folder, **and** the release ACL (`Set-EcommerceServiceAcls.ps1`) gives only SYSTEM, Administrators and `dq_reader` an entry: **the API account has no access to the release folder by design**. The denial is the expected least-privilege result, not a defect | flat, non-recursive enumeration; per-phase diagnostics; for `-Role Api` a denied listing is PASS and integrity is MANUAL; for `-Role Service`/`Admin` a denial is FAIL; new standalone `Test-EcommerceReleaseIntegrity.ps1` | fixed; the API run confirms the expected denial (PASS), and the elevated Admin run confirms the release (40/40) |
| 6 | `dq_reader` cannot run the acceptance script | it lives inside the checkout, which `dq_reader` is denied (intended) | the integrity check is a standalone script that can be copied outside the checkout (see the acceptance guide) | fixed, not yet run |

No ACL was widened to make any check pass. The API account was **not** granted access to the release. The release was not rebuilt or replaced; the owner's independent check of all 40 wheel entries (reported) is consistent with the builder's output, and a regression test proves the builder writes a flat folder whose manifest lists wheel entries.

## 2c. Release ACL: the service account could not open the release (new evidence)
The owner's Windows inspection of the release SDDL showed, for the service account, a deny `0x110156` and an allow read-and-execute `0x1200A9`. Their intersection is SYNCHRONIZE (`0x100000`). `Set-EcommerceServiceAcls.ps1` had added `/deny <service account>:(OI)(CI)(W,D,DC)` after the allow; icacls' simple right W includes SYNCHRONIZE, so the deny blocked opening and listing despite the allow. **Why the tests missed it:** the offline ACL model had no SYNCHRONIZE right and treated reading as R and X only. The model now has SYNCHRONIZE (W carries it; reading needs it), and the unchanged script then fails the old release test, which reproduces the finding.
**Fix:** the deny line is removed. The release DACL is protected with SYSTEM full control, Administrators full control and the service account read and execute only; the files inherit. The script reads the result back after `-Apply`, and `-ReleaseOnly` lets the owner apply just this section, leaving the checkout deny and all PKI ACLs untouched. The permission check in `Test-EcommerceReleaseIntegrity.ps1` previously *required* a deny entry; it now fails on any deny (and names the SYNCHRONIZE overlap), any entry beyond SYSTEM, Administrators and the service account, any write-like allow, an unprotected or inherited entry, and files that do not inherit. Status: **fixed, applied with `-ReleaseOnly`, and verified on Windows as the service account (owner-run, raw output seen: 40/40 entries, permissions PASS, FAILED: 0).** No ACL, key, certificate, SQL or governance setting was changed by engineering.

## 2b. Comparison with the elevated run (new evidence)
`Test-Phase9Acceptance.ps1` has no release logic of its own: it calls `Test-EcommerceReleaseIntegrity.ps1` with the same role. So there is no discrepancy between the two checks. The only difference is the **token**: the elevated Administrators token can read the release folder, the API account's normal token cannot (no ACE by design). The original exception came from the old recursive listing running without that access. Two non-elevated attempts of the Admin role failed for the same reason (`whoami /groups`: Administrators "deny only"). No ACL was changed and the release was not rebuilt.
The one defect found was diagnostic: an Admin-role denial did not say the console was not elevated. The companion now prints `elevated=<bool>` and a "NOT elevated" hint; the check stays read-only and never refuses elevation, while the account-acceptance script still does. This wording is covered by a static test with a mutation check and has **not** been run on Windows.

## 3. Reproduction of the release failure (workstream B)
Reproduced and confirmed by the owner on Windows as `<MACHINE>\<API account>` (the denial) and elevated (the 40/40 pass); engineering did not run it. The cause above is established from the ACL design (`Set-EcommerceServiceAcls.ps1` release section grants no entry to the API account) and the exception text (denied on the folder itself, which is the first operation of the old block). To confirm on Windows run `Test-EcommerceReleaseIntegrity.ps1 -Role Api -Run` as the API account: expected `[enumeration]` denial reported as PASS, integrity MANUAL; then `-Role Admin` elevated or the script as `dq_reader` for the integrity result.

## 4. Files changed in this stretch (all delivered to the working copy, not committed)
`scripts/windows/Test-Phase9Acceptance.ps1`, `scripts/windows/Test-EcommerceReleaseIntegrity.ps1` (new), `tests/test_p910_docs_scripts.py`, `docs/phase9-acceptance.md`, `docs/phase9-remediation-report.md`, `docs/phase9-windows-acceptance-results.md`, `docs/phase9-owner-decisions.md`, `docs/phase9-to-phase10-handover.md` (new). Earlier in the session: the Phase 9.9 LangGraph integration and 9.10 files (see docs/phase9-acceptance.md).

## 5. Remaining risks
* The PowerShell scripts have only static tests; their behaviour on Windows is verified solely by the owner-reported run for the non-release items.
* The manifest does not cover the wheel file or `requirements-service.txt`; their hashes are printed for you to record. The service does not re-verify the manifest at start.
* There is no Windows service installation: `Start-EcommerceService.ps1` starts the process via `runas`; logs and shutdown behaviour are therefore the console's. A service wrapper is an owner decision.
* Items 8-15 are unverified live (see owner decisions).
