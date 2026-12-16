# Phase 9 final acceptance reconciliation

Updated 2026-12-16 (Phase 9.16) from the repository at HEAD `805c521` (branch `phase-7-implementation-sync`, nothing staged, `git diff --check` clean, all other changes uncommitted user work). Machine-readable copy: `reports/phase9-final-acceptance-reconciliation.json` (the `reports/` folder is git-ignored, like the other generated reports). This revision incorporates the raw Windows files archived under `C:\Temp\phase9-live-acceptance\evidence`.

## 1. Executive summary

**Outcome: NOT READY — OWNER APPROVALS REMAIN.** Phase 9 is not complete and must not be reported as complete or production-ready.

The disposition is stated as five separate statuses, never merged:

| Outcome | Answer | Basis |
|---|---|---|
| Engineering implementation | **COMPLETE** | No software defect is open: the connection, rule-file and test defects are fixed and the full suite passes on both Python versions. Qualification: the SQL Server integration suite (O9) and the Windows ACL pytest suite (O10) were never run; they are optional, owner-side runs. |
| Live infrastructure and security baseline | **VERIFIED** | Raw 15 and 16 Dec Windows evidence: service running loopback-only under the service account; five mutual-TLS probe checks and /healthz 200; client-certificate pin; checkout, key, public-certificate and release ACLs; live SQL with the eight tools. Named exceptions: W13 is MANUAL; P1, S1-S3, S23, S24, M10, W14, the service-role run and the release comparison are owner-supplied; the active PKI directory is PKI-99a7ba6e... (owner-supplied). |
| Full Phase 9 acceptance | **INCOMPLETE** | The governed path (admission, replay, eight tools through the assistant route, audit evidence, workflow, cancellation) is owner-blocked, W13 is MANUAL and 17 owner decisions are open. |
| Production readiness | **NOT READY** | Mandatory owner-controlled gates are unresolved and no governed live check has run. |
| Phase 10 entry | **NOT READY** | Phase 9 acceptance is incomplete and the Phase 10 scope decision (register 15) is open. |

* **Master scorecard (76 unique checks): PASS 65, FAIL 0, BLOCKED 7, MANUAL 1, NOT RUN 3.** Mandatory checks only: PASS 57, FAIL 0, BLOCKED 6, MANUAL 1, NOT RUN 0. This is separate from the runner's own scorecard for the latest run (16 Dec, PASS 32, FAIL 0, BLOCKED 7, NOT RUN 6, 45 rows), which overlaps the master checks and is mapped onto them in section 4 so nothing is counted twice. The earlier 15 Dec run (PASS 24, FAIL 1, BLOCKED 7, NOT RUN 8, 40 rows) is preserved as history.
* **What closed in the 16 Dec evidence:** the service is running and the live service checks pass in the raw runner report: loopback-only listener, expected process and account (M1, M2), the five mutual-TLS probe checks (M3-M7) and `/healthz` 200 (M8), and the client-certificate pin (W8). Earlier: live SQL (S4-S25), the connection and rule-file defects and the cancellation-test race.
* **Correction to the previous revision:** it counted M1 as FAIL and M2-M8 as NOT RUN because the 15 Dec raw run was made with the service stopped. That was accurate for that run and is now superseded, not wrong. It also called a cited 'PASS 32 / FAIL 0 / BLOCKED 7 / NOT RUN 6' report uncorroborated; that report is the 16 Dec run, which did not yet exist when the earlier file was read, and it is now read and hashed.
* **What blocks closure:** the whole governed path is owner-blocked (G1-G6, O1-O4 in the runner); 17 owner decisions are open; one mandatory check is MANUAL (W13, the independent descriptor inspection of the two denied private keys); and two supporting suites were never run (O9, O10).
* Phase 10 is **not ready to begin**. Phase 9 acceptance is INCOMPLETE and nothing is production-ready.

## 2. Evidence sources, provenance and dates

| Code | Meaning | Checks |
|---|---|---|
| ENG-RUN | engineering executed it on 2026-12-15 | 15 |
| ENG-RAW | raw output or file from an owner Windows run that engineering read | 40 |
| OWNER-DOC | owner-reported summary recorded in the repository docs | 1 |
| OWNER-SUPPLIED | owner-supplied in a request; the source output was not available to engineering | 9 |
| NONE | no evidence | 11 |

Mapping to the labels used in the request: REPOSITORY-VERIFIED = engineering's own run on the repository (ENG-RUN with OFFLINE-TESTED); WINDOWS-VERIFIED and LIVE-SQL-VERIFIED are the evidence classes in the matrix; OWNER-SUPPLIED is a provenance code, and a check with that provenance is never presented as engineering-verified.

Raw evidence files read by engineering (device, folder `C:\Temp\phase9-live-acceptance\evidence`):

| File | Bytes | SHA-256 |
|---|---|---|
| `phase9-ecommerce-live-validation.json` | 30,063 | `47ec26bda511ebb22c7e6f804606ee6bb7eddc4acea956eb942b968f94513e4d` |
| `phase9-acceptance.json` | 15,369 | `ca4c0a96918f296aa16257a6959d3478690a5cfad77803ff53c2c50f4f3ce8f5` |
| `phase9-acceptance.md` | 6,259 | `c4b1ff44d105300b17204e18b6a0a9eb83e62d07a26e9cb13f4a32f3292e8a5c` |
| `run-after-start\phase9-acceptance.json` | 17,169 | `d93f5021bde64810044634ba6d6d31753cb668c020d797716e101b6f7baef27b` |
| `run-after-start\phase9-acceptance.md` | 6,921 | `7592fd8d9f977915f9fa4f9ce8806553b0b493ac0a3ec3799b18075c628cf4e5` |

The live JSON hash and size equal the values the owner reported. These files were not modified. The runner report is preserved exactly as written, including its FAIL.

Other sources: `docs/phase9-acceptance.md`, `docs/phase9-windows-acceptance-results.md`, `docs/phase9-11-mtls-and-service-control.md`, `docs/phase9-owner-decisions.md`, `docs/phase9-to-phase10-handover.md`, `docs/testing-and-verification.md`, `scripts/windows/Invoke-Phase9Acceptance.ps1`, `scripts/windows/Get-EcommerceServiceStatus.ps1`, git state, the public certificates in the connected PKI folder (fingerprints only; no private key was opened), and the owner's messages. Console output the owner reported but that is not in a file (S1-S3, S23, S24, M10, the service-key ACL, the release run as the service account, the pin comparison, the release-manifest comparison) is marked OWNER-SUPPLIED.

Verified against the repository or the raw files before carrying anything forward:

* The archived live JSON confirms: outcome VERIFIED, verified true, problems/warnings/blocked empty; database expected, read-only verified, Windows integrated authentication, expected reader without impersonation; `dataops_sim` not accessible and denied; zero writable tables; nine of nine tables, row counts summing to 1,550,922; catalogue 8 of 8, all read-only; all eight tools completed with no MCP error, timeout or cleanup warning.
* The four findings are in the JSON: OLIST-005 8, OLIST-006 2, OLIST-008 7,826 (business_signal), OLIST-009 789 groups (pending investigation; the rule stays disabled). They equal the figures expected in `docs/ecommerce-agent.md`.
* The latest runner file (16 Dec, `run-after-start`) has 45 rows and PASS 32, FAIL 0, BLOCKED 7, NOT RUN 6, matching the owner's figures; the earlier file (15 Dec) has 40 rows, PASS 24, FAIL 1, BLOCKED 7, NOT RUN 8. Both were read in full and are kept unmodified. The process exit code 0 is the owner's statement; the report file does not record it.
* `app/ecommerce/readonly_preflight.py` named in some requests does not exist; the pinned file is `app/db/readonly_preflight.py`. All three pinned hashes are unchanged.

## 3. Acceptance matrix (master scorecard)

Each row uses the most recent valid evidence for that one check. Nothing is aggregated across runs; a related check passing never promotes another. Status vocabulary: PASS, FAIL, BLOCKED, MANUAL, NOT RUN (MANUAL: a step that only a person at an elevated console can perform, so no tool result exists; it is neither PASS nor FAIL). 'Gate': mandatory for closure, or supporting.


### 1 Offline engineering

| ID | Check | Status | Evidence class | Provenance | Date | Gate | Notes |
|---|---|---|---|---|---|---|---|
| O1 | Full test suite, Python 3.12.3 | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | 4107 passed, 87 skipped, 0 failed, 1 warning. Linux, no SQL Server, no Windows. |
| O2 | Full test suite, Python 3.10.20 | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | 4107 passed, 87 skipped, 0 failed. See T2 for the earlier concurrent-run failure and its fix. |
| O3 | Pinned guard hashes unchanged (guard.py, target.py, readonly_preflight.py) | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | sha256 3cdea612..., efbcaef4..., 48d89854... equal to the pinned values in the cloud tree, the repository and the staged acceptance copy. Note: readonly_preflight.py lives in app/db/, not app/ecommerce/. |
| O4 | Git-ignore assertions skipped in the cloud run (8 tests, tests/test_api_static.py) | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | The same eight `git check-ignore` assertions were run read-only against the real repository: all eight local-state names are ignored. |
| O5 | Real-socket mutual-TLS tests A-H against the built server | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | tests/test_p911_mtls_network.py is part of the full suite above; earlier engineering runs also passed on uvicorn 0.30.0, 0.40.0, 0.54.0 and 0.56.0. A stand-in server, not the deployed service. |
| O6 | Rule file validates with the real reader and keeps its invariants | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | scripts.ecommerce_config_check: 10 rules, execution read_only, OLIST-008 business_signal, OLIST-009 present and disabled. sha256 988bc51a...4186. |
| O7 | Approved production registry digest unchanged in code | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | app/assistant_gov/registry.py and config/ecommerce_service.conf.example still carry sha256:1bd91bfd...ff822; the proposed digest is not pinned anywhere. |
| O8 | Enablement flags not set by any repository file | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | mandatory | ECOMMERCE_SERVICE_ENABLED is not set in any config or example; ASSISTANT_EVENT_CODES_RATIFIED appears only as a commented 0 in .env.example. |
| O9 | SQL Server integration tests (44 opt-in, RUN_SQLSERVER_TESTS=1) | **NOT RUN** | NOT-INTEGRATED | NONE | 2026-12-15 | supporting | Skipped, not passed. They target a disposable test database; the live Ecommerce acceptance below does not replace them. |
| O10 | Windows ACL acceptance pytest suite (34 skipped: 28 acceptance, 6 API-account-only) | **NOT RUN** | NOT-INTEGRATED | NONE | 2026-12-15 | supporting | Skipped, not passed. Equivalent ACL checks were run by the acceptance scripts (section 2), not by these tests. |
| O11 | Live OpenAI request test (1 skipped) | **BLOCKED** | OWNER-BLOCKED | NONE | 2026-12-15 | supporting | Needs the owner's explicit approval (cost and data retention). Phase 10 concern. |

### 2 Windows API role, ACL and PKI

| ID | Check | Status | Evidence class | Provenance | Date | Gate | Notes |
|---|---|---|---|---|---|---|---|
| W1 | API account identity | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Re-run 15 Dec: runner A1:0, non-elevated as the API account (raw file read by engineering). |
| W2 | Checkout root deny entry for the service account | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A1:1: full-control deny for the service account, container+object inherit, propagating. |
| W3 | Deny inherited by descendants | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A1:2: 37 sampled entries (all top-level items and the 3 pinned guard files) carry the inherited deny. |
| W4 | service-key.pem denied to the API account | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A1:3: access denied to the API account, as required. The descriptor is not inspected from that account (see W14). |
| W5 | api-client-key.pem readable with restricted ACL | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A1:4: readable by the API account; only that account, SYSTEM and Administrators allowed, not inherited. A content-access probe, not a DACL display (see W13). |
| W6 | ia-signing-private.pem readable with restricted ACL | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A1:5: same as W5 for ia-signing-private.pem. |
| W7 | service-cert.pem, api-client-cert.pem, ia-verify-public.pem readable with expected ACL | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A1:7-A1:12: all three public files readable and ACL-checked, no broad groups. |
| W8 | Client certificate pin matches | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner A1:13 (16 Dec run, -ExpectedClientPin given): PASS, computed fingerprint 49dd3a80dad9f4936ef7ea8a36a9e458cadee6f52f7e219183052f6caa87195d equals the expected pin. The comparison is now recorded by the tool, no longer owner-supplied. It is a pin comparison; the live handshake is M3-M8. Which PKI folder the runner read is not in the report (P1). |
| W9 | Release folder not readable by the non-elevated API account | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A1:14 and A2:21 (one check, two rows): the release folder is not readable by the API account, UnauthorizedAccessException, the expected denial. Release folder name Release-1cf2adbb... |
| W10 | Release integrity, elevated Admin role: layout, manifest, 40 wheel entries match, 0 failed | **PASS** | WINDOWS-VERIFIED | OWNER-DOC | before 2026-12-14 (date not recorded) | mandatory | Owner-reported summary; wheel sha256 7da782b2...f696 not independently recomputed. |
| W11 | Corrected release ACL applied (Set-EcommerceServiceAcls.ps1 -ReleaseOnly, dry run then apply) | **PASS** | WINDOWS-VERIFIED | ENG-RAW | before 2026-12-14 (date not recorded) | mandatory | Every icacls step 0 failed; read-back check passed; checkout and PKI ACLs skipped. |
| W12 | Release integrity as the service account (-Role Service) | **PASS** | WINDOWS-VERIFIED | ENG-RAW | before 2026-12-14 (date not recorded) | mandatory | Service-account run, raw output seen earlier (wheel 7da782b2...f696); repeated 15 Dec as dq_reader (owner-supplied): layout, 3 files readable, 40 of 40 wheel entries match, permissions PASS, read-and-execute only, no write-like entry, same wheel hash. |
| W13 | api-client-key.pem and ia-signing-private.pem DACL display | **MANUAL** | OWNER-MANUAL | NONE | 2026-12-16 (runner 12:41 local) | mandatory | Independent descriptor inspection of api-client-key.pem and ia-signing-private.pem is MANUAL: as dq_reader, icacls returned Access denied for both (expected: that account is denied them; owner-supplied, 16 Dec); the runner's A1:6 (elevated display-only icacls) is NOT RUN. Neither PASS nor FAIL. Not claimed: earlier raw icacls output engineering saw is kept in the audit trail only and is not counted here. Content-access evidence for the same keys is W5 and W6 (PASS). Do not alter permissions or take ownership. |
| W14 | service-key.pem DACL display (elevated) | **PASS** | WINDOWS-VERIFIED | OWNER-SUPPLIED | 2026-12-15 (runner 22:42 local) | mandatory | Owner-supplied icacls output of service-key.pem: API account DENY (RX), service account Read, Administrators Full, SYSTEM Full. The output file was not available to engineering. Matches the earlier owner report. |

### 3 Release integrity comparison

| ID | Check | Status | Evidence class | Provenance | Date | Gate | Notes |
|---|---|---|---|---|---|---|---|
| R1 | Deployed MANIFEST.sha256 entries equal a fresh build from current source | **PASS** | WINDOWS-VERIFIED | OWNER-SUPPLIED | before 2026-12-15 (date not stated) | mandatory | Owner-supplied: 40 deployed, 40 source, 40 identical, verdict IDENTICAL-ENTRIES; deployed wheel preserved. The tool's source report was not available to engineering; run location not stated. |
| R2 | Deployed wheel file hash equals a fresh build's wheel file hash | **NOT RUN** | NOT-INTEGRATED | NONE | 2026-12-15 | supporting | Not a defect check: the hashes differ (deployed 7da782b2... vs fresh 171bf0c2...), which scripts/compare_release_manifest.py documents as a zip-container difference when every entry is identical. That reading is consistent with R1 but not independently proven. Owner decision 7 (release sign-off) stays open. |

### 4 Live SQL Server (dq_reader, 2026-12-15)

| ID | Check | Status | Evidence class | Provenance | Date | Gate | Notes |
|---|---|---|---|---|---|---|---|
| S1 | scripts.check_database_identity as dq_reader | **PASS** | LIVE-SQL-VERIFIED | OWNER-SUPPLIED | 2026-12-15 | mandatory | Server and database match the configured ones; exit 0 (also owner-reported earlier). |
| S2 | Parent SQL connection opened and closed (ecommerce_connection_diagnose --connect) | **PASS** | LIVE-SQL-VERIFIED | OWNER-SUPPLIED | 2026-12-15 | mandatory |  |
| S3 | Updated child SQL connection opened and closed; child environment equals the parent | **PASS** | LIVE-SQL-VERIFIED | OWNER-SUPPLIED | 2026-12-15 | mandatory | Closes the MCP child-environment defect (docs/phase9-11-mtls-and-service-control.md section 7). |
| S4 | Target is the expected database (dataops_ecommerce_demo) | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | database_is_expected: true |
| S5 | Read-only verified by the guard | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | read_only_verified: true |
| S6 | Windows integrated authentication | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | windows_integrated_authentication: true |
| S7 | Expected reader account, no impersonation | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | expected_reader_without_impersonation: true |
| S8 | Simulation database denied to the reader | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | dataops_sim_accessible: 0, dataops_sim_denied: true |
| S9 | No writable table | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | writable_table_count: 0 |
| S10 | All nine expected tables found | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: tables_found 9 of 9, missing_tables [], and the nine row counts sum to 1,550,922 (equals the figure reported for S23). No repository baseline exists for the count. |
| S11 | Diagnostic catalogue: 8 expected, 8 actual, all read-only | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | matches: true, all_read_only: true |
| S12 | Tool completed: check_ecommerce_target | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S13 | Tool completed: check_referential_integrity | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S14 | Tool completed: check_delivery_completeness | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S15 | Tool completed: check_delivery_timeline | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S16 | Tool completed: check_missing_values | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S17 | Tool completed: check_duplicate_keys | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S18 | Tool completed: profile_ecommerce_timestamps | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S19 | Tool completed: run_ecommerce_diagnostics | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: completed true, no error code, no timeout, no cleanup warning. Called directly through the MCP client, not through the governed assistant route (see G3). |
| S20 | No MCP errors, timeouts or connection-cleanup warnings | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: all eight tools mcp_is_error false, timeout_observed false, connection_cleanup_warning false. |
| S21 | scripts.ecommerce_live_validate outcome | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: outcome VERIFIED, verified true, problems [], warnings [], blocked [] (schema 2, Windows, Python 3.10.11). |
| S22 | Rule file loads on the staged copy (ECOM-RULE-CONFIG resolved) | **PASS** | LIVE-SQL-VERIFIED | ENG-RAW | 2026-12-15 (file written 21:40 local) | mandatory | Archived JSON: rule results for OLIST-001..010 and the ECOM-* rules are present, which needs the rule file. The staged config\data_quality_rules.yaml is byte-identical to the repository's (sha256 988bc51a...4186, checked by engineering). |
| S23 | scripts.ecommerce_check --verify after both fixes, reported on its own | **PASS** | LIVE-SQL-VERIFIED | OWNER-SUPPLIED | 2026-12-16 | mandatory | Owner-supplied: `status: ok`, read-only verified, tables 9 of 9, total rows 1,550,922, as dq_reader, Python 3.10.11. The console output was not available; the figures agree with the archived JSON (S10, S21), which is a different command's output. |
| S24 | scripts.ecommerce_config_check on the staged copy | **PASS** | LIVE-SQL-VERIFIED | OWNER-SUPPLIED | 2026-12-16 | supporting | Owner-supplied: ten rules loaded, hash 988bc51a...4186, read_only and OLIST-008 business_signal invariants passed, OLIST-009 present and disabled. Engineering ran the same check on the repository file (O6) with the same result. |
| S25 | Original live JSON archived and checked by engineering | **PASS** | LIVE-SQL-VERIFIED | ENG-RUN | 2026-12-16 | mandatory | Engineering read the archived file on the device: C:\Temp\phase9-live-acceptance\evidence\phase9-ecommerce-live-validation.json, 30,063 bytes, sha256 47ec26bda511ebb22c7e6f804606ee6bb7eddc4acea956eb942b968f94513e4d, equal to the owner's value. It parses, and S4-S22 were checked against it. The file holds no timestamp; its write time is 15 Dec 21:40 local. |

### 5 Service, mutual TLS and automation

| ID | Check | Status | Evidence class | Provenance | Date | Gate | Notes |
|---|---|---|---|---|---|---|---|
| M1 | A service is listening on the loopback port (runner A3) | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner A3:33 (16 Dec): listening on 127.0.0.1:8765, loopback only; pid 38688, python.exe under the PythonRuntime folder, owner dq_reader, parent the service venv launcher. Supersedes the 15 Dec FAIL (no listener), which was an unmet precondition: the service was started by the owner between the runs. |
| M2 | Listener owned by the service account; executable relationship correct | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner A3:34: the expected executable, the service account and the ecommerce_service module. The base interpreter with the venv launcher as parent is the pattern the self-test (M9) describes; whether to accept that pattern is owner decision 14, not decided here. |
| M3 | Connection without a client certificate refused | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner B:35 (16 Dec, mTLS probe as the API account): no client certificate is refused. Live handshake against the running service. |
| M4 | TLS 1.2 refused | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner B:36 (16 Dec, mTLS probe as the API account): TLS 1.2 is refused. Live handshake against the running service. |
| M5 | Client pinning an incorrect server certificate rejects the service | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner B:37 (16 Dec, mTLS probe as the API account): a client pinning a different server certificate rejects this server. Live handshake against the running service. |
| M6 | Service presents the pinned server certificate | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner B:38 (16 Dec, mTLS probe as the API account): the service presents the pinned server certificate. Live handshake against the running service. |
| M7 | Pinned client certificate accepted over TLS 1.3 | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner B:39: the pinned client certificate is accepted over TLS 1.3. One probe check also carries M8. |
| M8 | /healthz returns HTTP 200 | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Runner B:39: /healthz answers HTTP 200 over mutual TLS (the same probe check as M7). The runner's own A1:16 'Service health' row stays NOT RUN in the raw report because that row is a placeholder for the separate step; the live result is in B:39. Service-role runs report mTLS and health as MANUAL (they do not run HTTPS probes), so there is no conflict and no double count. |
| M9 | Get-EcommerceServiceStatus.ps1 -SelfTest on Windows PowerShell 5.1 | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-15 (runner 22:42 local) | mandatory | Runner A0:23-A0:32: the ten self-test cases pass (zero listeners, expected listener, launcher-child, multiple, non-loopback, unexpected executable, orphan base interpreter, wrong account, different program, details unavailable). Mock decision logic only, not live service health. The report does not record the PowerShell edition or version; the owner states Windows PowerShell 5.1 (capture $PSVersionTable in the next run). |
| M10 | Start-EcommerceService.ps1 and Stop-EcommerceService.ps1 dry runs | **PASS** | WINDOWS-VERIFIED | OWNER-SUPPLIED | 2026-12-16 | supporting | Owner-supplied: the start dry run printed the expected launch plan; the stop dry run reported no listener on port 8765. Neither used -Run, nothing was started or stopped. The console output was not available. |
| M11 | Consolidated runner report (Invoke-Phase9Acceptance) archived and checked | **PASS** | WINDOWS-VERIFIED | ENG-RAW | 2026-12-16 (runner 12:41 local) | mandatory | Two runner reports archived, both read and hashed by engineering: 15 Dec (PASS 24 / FAIL 1 / BLOCKED 7 / NOT RUN 8, service stopped) and 16 Dec run-after-start (PASS 32 / FAIL 0 / BLOCKED 7 / NOT RUN 6, 45 rows, process exit 0 per the owner, service running). The latest report is section 4; its own result is a runner scorecard, not a master check. |

### 6 Governed path (live)

| ID | Check | Status | Evidence class | Provenance | Date | Gate | Notes |
|---|---|---|---|---|---|---|---|
| G1 | Invocation Authorisation admission, live | **BLOCKED** | OWNER-BLOCKED | NONE | 2026-12-15 | mandatory | Needs the approved registry change and EV-A01..EV-A06 ratification (owner decisions 1-4). |
| G1o | Invocation Authorisation admission, offline | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | supporting | Fixture registry and stand-ins; part of the full suite (tests/test_p93_invocation_auth.py, test_p94_integration.py). Not live acceptance. |
| G2 | Replay protection, live | **BLOCKED** | OWNER-BLOCKED | NONE | 2026-12-15 | mandatory | Needs the approved registry change and EV-A01..EV-A06 ratification (owner decisions 1-4). |
| G2o | Replay protection, offline | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | supporting | Fixture registry and stand-ins; part of the full suite (tests/test_p93_invocation_auth.py, test_p93_service.py). Not live acceptance. |
| G3 | Eight governed tools through the assistant route, live | **BLOCKED** | OWNER-BLOCKED | NONE | 2026-12-15 | mandatory | Needs the approved registry change and EV-A01..EV-A06 ratification (owner decisions 1-4). The eight tools did run directly against SQL Server (S12-S19); that does not exercise admission, replay protection or audit evidence. |
| G3o | Eight governed tools through the assistant route, offline | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | supporting | Fixture registry and stand-ins; part of the full suite (tests/test_ecommerce_*.py, test_p93_api.py). Not live acceptance. |
| G4 | Governance audit evidence (EV-A01..EV-A06), live | **BLOCKED** | OWNER-BLOCKED | NONE | 2026-12-15 | mandatory | Needs the approved registry change and EV-A01..EV-A06 ratification (owner decisions 1-4). |
| G4o | Governance audit evidence (EV-A01..EV-A06), offline | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | supporting | Fixture registry and stand-ins; part of the full suite (tests/test_p93_*.py). Not live acceptance. |
| G5 | Ten-stage LangGraph workflow through the real route, live | **BLOCKED** | OWNER-BLOCKED | NONE | 2026-12-15 | mandatory | Needs the approved registry change and EV-A01..EV-A06 ratification (owner decisions 1-4). |
| G5o | Ten-stage LangGraph workflow through the real route, offline | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | supporting | Fixture registry and stand-ins; part of the full suite (tests/test_p99_route.py, test_p94_integration.py). Not live acceptance. |
| G6 | Cancellation and failure behaviour, live | **BLOCKED** | OWNER-BLOCKED | NONE | 2026-12-15 | mandatory | Needs the approved registry change and EV-A01..EV-A06 ratification (owner decisions 1-4). |
| G6o | Cancellation and failure behaviour, offline | **PASS** | OFFLINE-TESTED | ENG-RUN | 2026-12-15 | supporting | Fixture registry and stand-ins; part of the full suite (tests/test_p99_route.py, test_p93_dispatch_cancel.py). Not live acceptance. |

### 7 PKI and listener sign-offs

| ID | Check | Status | Evidence class | Provenance | Date | Gate | Notes |
|---|---|---|---|---|---|---|---|
| P1 | Live PKI directory confirmed | **PASS** | WINDOWS-VERIFIED | OWNER-SUPPLIED | 2026-12-16 (runner 12:41 local) | mandatory | Active PKI directory identified: PKI-99a7ba6e61f34d3db45e5b78c95d55c1 (owner-supplied, 16 Dec). The running service command line references ecommerce_service.conf, read as dq_reader; its configured client certificate is PKI-99a7ba6e.../api-client-cert.pem and its configured pin is 49dd3a80dad9f4936ef7ea8a36a9e458cadee6f52f7e219183052f6caa87195d; the fingerprint utility computed the same value from that certificate; and the 16 Dec API acceptance command supplied the same directory and certificate path. Engineering did not see the configuration, the utility output or the command (it is not connected to that folder). PKI-rotated-3a40... is therefore not the active directory: its client certificate (fingerprint b6002d2e...c234, engineering-computed from the public file) explains the earlier mismatch. Scope: identification only. No ACL or security sign-off follows from this. |

## 4. The runner scorecard for the latest run, 16 December (M11), kept separate

`run-after-start\phase9-acceptance.json`: Mode Test, role Api, as the API account, not elevated, service running. **PASS 32 / FAIL 0 / BLOCKED 7 / NOT RUN 6** (45 rows). These are runner rows, not master checks: several rows repeat one master check (A1:14 and A2:21; A1:15 and A2:22), ten rows are one self-test (M9), B:39 evidences two master checks (M7 and M8), and the mapping shows where each lands, so the two scorecards are never added. Service-role runs (owner-supplied) report mutual TLS and service health as MANUAL because the service role does not run HTTPS probes; those MANUAL rows are not additional checks, and the API-role rows B:35-B:39 are the evidence.

| Runner row | Check | Runner status | Master check |
|---|---|---|---|
| A1:0 | 2 Account identity | PASS | W1 |
| A1:1 | 1 Checkout deny (root ACE) | PASS | W2 |
| A1:2 | 1 Checkout deny inherited by descendants | PASS | W3 |
| A1:3 | 4 service-key.pem | PASS | W4 |
| A1:4 | 4 api-client-key.pem | PASS | W5 |
| A1:5 | 4 ia-signing-private.pem | PASS | W6 |
| A1:6 | 4 private-key DACLs of the denied keys | NOT RUN | W13 (MANUAL) |
| A1:7 | 4 service-cert.pem readable by <API account> | PASS | W7 |
| A1:8 | 4 service-cert.pem ACL | PASS | W7 |
| A1:9 | 4 api-client-cert.pem readable by <API account> | PASS | W7 |
| A1:10 | 4 api-client-cert.pem ACL | PASS | W7 |
| A1:11 | 4 ia-verify-public.pem readable by <API account> | PASS | W7 |
| A1:12 | 4 ia-verify-public.pem ACL | PASS | W7 |
| A1:13 | 4 client certificate pin | PASS | W8 (PASS this run) |
| A1:14 | 3 Release folder not readable by the API account | PASS | W9 |
| A1:15 | 3 Release manifest integrity | NOT RUN | W10, W12 (not checkable from the API role by design) |
| A1:16 | 8 Service health | NOT RUN | M8 (placeholder row; live result is B:39) |
| A1:17 | 9 Mutual TLS | NOT RUN | M3-M7 (placeholder row; live result is B:35-B:39) |
| A1:18 | 10-12 IA, replay, eight tools | BLOCKED | G1, G2, G3 |
| A1:19 | 13-14 Governance evidence, workflow | BLOCKED | G4, G5 |
| A1:20 | 15 Cancellation and failure | BLOCKED | G6 |
| A2:21 | 3 Release folder not readable by the API account | PASS | W9 (same check as A1:14) |
| A2:22 | 3 Release manifest integrity | NOT RUN | W12 (same as A1:15) |
| A0:23 | selftest: zero listeners | PASS | M9 |
| A0:24 | selftest: exactly one listener, expected venv executable, account matches | PASS | M9 |
| A0:25 | selftest: exactly one listener, base interpreter started by the venv launcher | PASS | M9 |
| A0:26 | selftest: multiple listener entries | PASS | M9 |
| A0:27 | selftest: non-loopback listener | PASS | M9 |
| A0:28 | selftest: unexpected executable | PASS | M9 |
| A0:29 | selftest: base interpreter whose parent is not the venv launcher | PASS | M9 |
| A0:30 | selftest: service account does not match | PASS | M9 |
| A0:31 | selftest: a different program (command line is not the service module) | PASS | M9 |
| A0:32 | selftest: process details unavailable to this security context | PASS | M9 |
| A3:33 | listening on 127.0.0.1:8765 (loopback only) | PASS | M1 |
| A3:34 | identity: the expected executable, the service account and the ecommerce_service module | PASS | M2 |
| B:35 | mTLS probe: no client certificate is refused | PASS | M3 |
| B:36 | mTLS probe: TLS 1.2 is refused | PASS | M4 |
| B:37 | mTLS probe: a client pinning a different server certificate rejects this server | PASS | M5 |
| B:38 | mTLS probe: the service presents the pinned server certificate | PASS | M6 |
| B:39 | mTLS probe: the pinned client certificate is accepted over TLS 1.3 and /healthz answers 200 | PASS | M7, M8 |
| C1 | SQL identity, permissions, nine tables | NOT RUN | S1-S23 (Live mode only) |
| O1 | Approve the proposed registry digest (the approved registry is not changed by this script) | BLOCKED | register 1 |
| O2 | Ratify event codes EV-A01..EV-A06 (ASSISTANT_EVENT_CODES_RATIFIED is not set by this script) | BLOCKED | register 3 |
| O3 | Set ECOMMERCE_SERVICE_ENABLED (not set by this script) | BLOCKED | register 4 |
| O4 | Reviewed exceptions, Class B/D, operation:propose, approval:decide (not enabled by this script) | BLOCKED | register 5-8 |

### The 15 December FAIL, and what changed

The earlier run (15 Dec, service stopped) recorded one FAIL, `no listener on port 8765 (the service is not running)`. That was the status script working as designed (zero listeners exits 1, enforced by its self-test) against an unmet precondition, not a software defect, and nothing was changed to alter it. The owner then started the service, and the 16 Dec run shows: A3:33 and A3:34 PASS, five mTLS probe rows PASS, and A1:13 (pin) PASS because `-ExpectedClientPin` was given. Rows unchanged between the runs: A1:6 NOT RUN (elevated DACL display), A1:15 and A2:22 NOT RUN (the manifest cannot be checked from the API role), A1:16 and A1:17 NOT RUN (placeholder rows; the live results are in B), C1 NOT RUN (Test mode), and O1-O4 BLOCKED. The 15 Dec raw files are unmodified (hashes above).

## 5. Live SQL evidence (15 December 2026)

The archived raw JSON is the evidence; engineering read it and checked every supplied figure against it. Account `<MACHINE>\dq_reader`, Python 3.10.11, Windows, local SQL Server instance, database `dataops_ecommerce_demo`.

| Item | In the archived JSON |
|---|---|
| Outcome | VERIFIED; verified true; problems []; warnings []; blocked [] |
| Target | database_is_expected true; read_only_verified true; Windows integrated authentication true; expected reader without impersonation true |
| Simulation isolation | dataops_sim_accessible 0; dataops_sim_denied true |
| Permissions | writable_table_count 0 |
| Tables | 9 found, 9 expected, none missing; row counts sum to 1,550,922 |
| Catalogue | 8 expected, 8 actual, matches, all read-only |
| Tools | all eight completed; no MCP error, timeout or connection-cleanup warning |

Direct tool execution is not governed execution: these eight calls went through the MCP client, not the admission, replay and audit path, which stays BLOCKED (G1-G6).

### Data-quality findings (separate from execution results)

These are findings about the data, not failures of the run or of acceptance.

| Rule | Finding |
|---|---|
| OLIST-005 | 8 violations |
| OLIST-006 | 2 violations |
| OLIST-008 | 7,826 flagged business signals (late deliveries; a service-level signal, not corruption) |
| OLIST-009 | 789 duplicate groups pending investigation; the rule stays disabled |

## 6. Release integrity and security verification

| Item | Result | Evidence |
|---|---|---|
| Release as the service account | layout, 3 files readable, 40 of 40 wheel entries match, permissions PASS (read-and-execute only, no write-like allow or deny); wheel sha256 `7da782b2d44b4c898386b486a76dfafb6be5d0638e7457dde37c76da1f7af696` | W12: raw output seen earlier; repeated 15 Dec, owner-supplied |
| Release not readable by the API account | expected denial on `Release-1cf2adbb...` | W9: runner A1:14 and A2:21 (raw file) |
| Deployed entries equal a fresh build | 40 of 40, IDENTICAL-ENTRIES | R1: owner-supplied |
| Deployed release rebuilt or replaced | no; the deployed release must not be rebuilt or replaced without a documented reason and explicit release approval | register 11, 12 |
| Checkout isolation | deny for the service account at the root, inherited by 37 sampled entries including the 3 pinned guard files | W2, W3: runner A1:1, A1:2 |
| `service-key.pem` | denied to the API account (content test, W4); DACL: API account DENY (RX), service account Read, Administrators Full, SYSTEM Full (owner-supplied, W14) | |
| `api-client-key.pem`, `ia-signing-private.pem` | readable by the API account only, plus SYSTEM and Administrators, not inherited (content probe, W5, W6); the independent descriptor inspection is MANUAL (W13) | |
| `icacls` as the service account on those two keys | Access denied | expected: that account is denied them. It is not a DACL inspection, so it is not counted as one and does not change W13. |
| Two kinds of evidence, not double-counted | a content-access probe (the runner's key checks) and a DACL display (icacls) are separate evidence for one master check each; the runner's A1:6 'DACLs of the denied keys' (an elevated, display-only step) is NOT RUN in the runner and is not a separate master check | |
| Client certificate pin | the 16 Dec runner recomputed `49dd3a80dad9f4936ef7ea8a36a9e458cadee6f52f7e219183052f6caa87195d` and compared it with the expected pin: A1:13 PASS (raw report). A pin comparison, not proof of a live connection; the live handshake is M3-M8 (PASS, B:35-B:39) | W8 |
| Fingerprint in the PKI folder engineering can see | `b6002d2e0e466df46c3992ee74d7bbda6e37c15ad94c4efb72e610d2cd47c234` (re-computed 16 Dec, unchanged); service certificate `efcdc46933533e3c0b2f83c88014f4feb5da6bcefcdc5a2317b6424b27d874ab`; both valid 13 Dec 2026 to 13 Mar 2027. This directory is NOT the active one: the active directory is PKI-99a7ba6e61f34d3db45e5b78c95d55c1 (owner-supplied, P1) | engineering, public certificates only; T7, P1 |

Remaining private-key ACL evidence: the independent descriptor inspection of `api-client-key.pem` and `ia-signing-private.pem` is MANUAL (W13): an administrator reads them with an elevated, display-only `icacls <PkiDir>\<key>`; the runner refuses to run elevated, so it is a separate owner step. It is counted neither as PASS nor FAIL. The effect of those ACLs is evidenced separately and passes: the API account can read the two keys and nothing broad is allowed (W5, W6), and the service account is denied them (owner-supplied, 16 Dec). Do not change permissions or take ownership to obtain the display.

## 7. Live service and mutual-TLS checks: status

M1-M8 now pass in the 16 Dec raw runner report, run as the API account against the running service. What they do not show: that the service will be started the same way next time (owner decision 9), that the listener pattern (the base interpreter started by the venv launcher, seen in A3:33) is accepted (decision 14). The PKI directory in use is identified as PKI-99a7ba6e61f34d3db45e5b78c95d55c1 (owner-supplied, P1); that is identification only, not an ACL or security sign-off. The service is not stopped or restarted by engineering.

Whether the SQL evidence is enough for S23-S25: yes, closed (S23 and S24 owner-supplied, S25 verified by engineering from the file). The service-role SQL checks the owner reports (login and user mapping, no db_owner, db_datareader or db_datawriter membership, SELECT allowed and INSERT, UPDATE, DELETE denied on all nine tables, no access to the three simulation databases) are owner-supplied corroboration of the same permission model the archived JSON already shows (writable_table_count 0, dataops_sim denied); they add no new check and no provenance upgrade because the console output was not available to engineering. A further Windows run is needed only for the optional MANUAL step and to name the PKI folder.

## 8. Failures, superseded results, blocked and NOT RUN

**Current FAIL: 0. Current MANUAL: 1 (W13).** Earlier results that have since changed (kept for the audit trail):

| Check | Earlier result | Current |
|---|---|---|
| Release folder opened by the service account | FAIL (SYNCHRONIZE overlap) | PASS (W11, W12) |
| ecommerce_check --verify: connection_failed | FAIL | cause fixed in 9.13; S3, S21 and S23 PASS |
| ecommerce_check --verify: ECOM-RULE-CONFIG | FAIL | cause fixed in 9.14 (rule file staged); S22 and S23 PASS |
| Runner: status script exit code ('Count' property) | FAIL (14/1/7/8 report) | fixed: the self-test passes (M9) |
| Service and mutual-TLS results, 14-15 Dec | owner-supplied PASS (no source), then 15 Dec raw: M1 FAIL, M2-M8 NOT RUN (service stopped) | 16 Dec raw: M1-M8 PASS (B:35-B:39, A3:33, A3:34) |
| Runner report cited as PASS 32 / FAIL 0 / BLOCKED 7 / NOT RUN 6 | not yet available when the 15 Dec file was read | the 16 Dec run-after-start report; read and hashed; figures match |
| Independent private-key descriptor inspection (W13) | PASS (earlier raw icacls) | MANUAL: outstanding by owner instruction; dq_reader icacls was Access denied, not an inspection |

Findings and observations (technical findings only; owner decisions are in section 9):

| ID | Severity | Observation |
|---|---|---|
| T1 | minor | **Stale live-validation report in the repository.** reports/ecommerce_live_validation.json (14 Dec) is the earlier NOT_VERIFIED run; the real 15 Dec result is now archived under C:\Temp\phase9-live-acceptance\evidence. Neither was changed; keep the dated archive as the evidence and treat the repository copy as obsolete. |
| T2 | minor, test-only (fixed) | **Cancellation test raced against admission under load.** tests/test_p99_route.py::test_cancellation_while_a_run_is_in_flight... raised its cancel flag from a fixed 0.3 s timer and then asserted exactly one provider call. If admission was slower than the timer (it failed once when two full suites ran at once) the count was 0. The cancel is now raised when the stand-in service reports the call has entered, so it cannot precede the call. Every assertion is unchanged. The old form could not be made to fail on demand (0 of 28 under heavy load), so this is removal of a clock dependency, not a demonstrated before-and-after. |
| T3 | documentation (fixed) | **Skip breakdown in docs/testing-and-verification.md was wrong.** Measured: 44 SQL Server, 1 live OpenAI, 28 Windows ACL acceptance, 6 API-account-only, 8 git-tree assertions (run separately on the real repository). |
| T4 | documentation (fixed) | **Earlier Phase 9 documents lagged the evidence.** Updated in this change with the 15 Dec raw runner report, the archived live JSON and the service-stopped finding. |
| T5 | pre-existing risk, not new | **Older planner path can reach the Ecommerce MCP server directly.** Recorded in the Phase 9 handover as a bypass concern. Not exercised or changed here. |
| T6 | resolved | **15 Dec runner FAIL: no listener on port 8765.** By design (status script exits 1 on zero listeners, enforced by its self-test) against an unmet precondition; nothing was changed. The 16 Dec run, with the service started by the owner, shows A3:33 and A3:34 PASS. Both raw reports are preserved. |
| T7 | resolved | **The certificate in use was not in the PKI folder engineering could see.** Resolved by owner-supplied evidence (16 Dec): the active directory is PKI-99a7ba6e..., which engineering is not connected to. PKI-rotated-3a40... (client certificate fingerprint b6002d2e...c234) is not active; the earlier mismatch was a different directory, not a defect. Provenance OWNER-SUPPLIED. |
| T8 | evidence gap | **PowerShell edition not recorded.** The runner report does not state the PowerShell edition or version, so the Windows PowerShell 5.1 claim for M9 rests on the owner's statement. The next run should capture $PSVersionTable.PSVersion. |
| T9 | resolved | **Pin comparison now recorded by the runner.** With -ExpectedClientPin, A1:13 is a real PASS (16 Dec); previously it was NOT RUN and left to the reader. |
| T10 | evidence gap | **Report files do not record the exit code or the PowerShell version.** The process exit code 0 is the owner's statement; neither report states the PowerShell edition. Capture $PSVersionTable.PSVersion in the next run. |

**BLOCKED:** O11, G1, G2, G3, G4, G5, G6.

**NOT RUN:** O9, O10, R2.

## 9. Owner approval register

No approval below has been given, simulated or pre-filled by this reconciliation. All 17 items are preserved. 'Effect' is what the decision unblocks; for Class B/D, `operation:propose` and `approval:decide` it is a recommendation to leave them disabled, not an approval.

| # | Decision | State | Evidence and what is open | Effect |
|---|---|---|---|---|
| 1 | Approve the Ecommerce capabilities in the production registry (proposed digest sha256:d1a26606...74f2) | NOT DECIDED | Proposal and tests exist; production digest sha256:1bd91bfd...ff822 is unchanged. Open: whether the eight tools are Class A, and REVIEWED_EXCEPTIONS. | Blocks G1-G6 live. |
| 2 | Confirm the new digest and re-pin it in the API and the service config | NOT DECIDED | Depends on decision 1. | Service refuses to start on a mismatching pin. |
| 3 | Ratify audit event codes EV-A01..EV-A06 and set ASSISTANT_EVENT_CODES_RATIFIED=1 (API process only) | NOT DECIDED | Codes and tests exist; nothing in the repository ratifies them. | Blocks G1, G4. |
| 4 | Set ECOMMERCE_SERVICE_ENABLED=1 | NOT DECIDED | Wiring tested offline; routes answer 503 while unset. | Blocks live governed use. |
| 5 | Reviewed exceptions | NOT REQUESTED | None exist. Phase 9 does not need any. | Leave empty unless the owner decides otherwise. |
| 6 | Class B and Class D capabilities | NOT ENABLED | Disabled by design; not needed to close Phase 9. | Leave disabled. |
| 7 | operation:propose | NOT ENABLED | Disabled by design; not needed to close Phase 9. | Leave disabled. |
| 8 | approval:decide | NOT ENABLED | Disabled by design; not needed to close Phase 9. | Leave disabled. |
| 9 | Service startup model, logging and shutdown (runas or Windows service), and how the service is started for later runs | NOT DECIDED | The service has been started by the owner (16 Dec run: listening on 127.0.0.1:8765 as the service account); how it should be started, supervised, logged and stopped is the open decision. Start and stop dry runs: owner-supplied. Engineering started and stopped nothing. Decision 5. | Needed before the service is relied on beyond Phase 9. |
| 10 | Security sign-off on ACL and PKI state | NOT DECIDED | service-key.pem DACL supplied (API account deny, service account Read, Administrators and SYSTEM Full); the two other keys: content-access evidence passes (W5, W6) and the descriptor inspection (W13) is MANUAL. Decision 6. | Owner records the sign-off, including the MANUAL item. |
| 11 | Release sign-off (manifest and wheel hash) | NOT DECIDED | Service-account run: 40 of 40 entries, read-and-execute only (owner-supplied; earlier raw run agrees); wheel sha256 7da782b2...f696; owner-supplied comparison IDENTICAL-ENTRIES. Decision 7. | Owner records the wheel hash they accept. |
| 12 | Whether to build and deploy a new release | NOT DECIDED | IDENTICAL-ENTRIES (owner-supplied) means by the tool's definition no rebuild is needed. The deployed release must not be rebuilt or replaced without a documented reason and release approval. Decision 10. | Owner confirms no rebuild. |
| 13 | Which PKI folder is live | IDENTIFIED | Resolved by owner-supplied evidence (16 Dec): the active directory is PKI-99a7ba6e61f34d3db45e5b78c95d55c1 (service config client certificate and pin 49dd3a80...195d; the same fingerprint calculated independently; the 16 Dec acceptance command used the same path). PKI-rotated-3a40... is not active. Identification only: it is not an ACL or security sign-off (decision 10), and engineering did not see the sources. Decision 9. | None further for identification. |
| 14 | Accept the venv-launcher parent pattern for the listener | NOT DECIDED | Seen live (A3:33, 16 Dec): python.exe under the PythonRuntime folder, owner dq_reader, parent the service venv launcher; the check passes. Whether that pattern is the intended deployment is the decision. Decision 11. | Owner accepts or rejects. |
| 15 | Phase 10 scope | NOT DECIDED | The repository and the owner's prompts define two different Phase 10 scopes. Decision 8. | Gates the start of Phase 10. |
| 16 | Live model (OpenAI) use, spend and data retention | NOT DECIDED | Not requested for Phase 9. Relevant to Phase 10.1. | Gates any live model call. |
| 17 | Database read-only role sign-off (suggested addition, not in docs/phase9-owner-decisions.md) | NOT DECIDED | The archived JSON shows a read-only reader, no writable table and the simulation database denied. | Owner records acceptance of the permission model. |

Cross-reference to `docs/phase9-owner-decisions.md` (its numbers in brackets): register 1 [1], 2 [2], 3 [3], 4 [4], 9 [5], 10 [6], 11 [7], 12 [10], 13 [9], 14 [11], 15 [8]. Register 5-8, 16 and 17 are not in that document; they are listed because this reconciliation was asked to inspect them.

## 10. Final sign-off recommendation and remaining actions

**NOT READY — OWNER APPROVALS REMAIN.** No software defect is open and the live service and mutual-TLS baseline is verified. What stands between this and closure: (a) mandatory items that need a person or an owner statement: W13; and (b) the owner-controlled gates, which alone prevent closure (G1-G6 live, register 1-4, 9-15). Phase 9 stays INCOMPLETE until (b) is decided and the governed live checks have passed. Do not sign off before then.

Remaining actions, smallest list:

1. Optional: point the MANUAL descriptor display (next item) at the active directory PKI-99a7ba6e61f34d3db45e5b78c95d55c1; nothing else is needed for P1. (closes W13)
2. Optional MANUAL step (W13): display the two private-key descriptors from an elevated console. Display only; send the output back, or record it yourself. (closes W13)

   ```powershell
   # MANUAL step (W13), optional corroboration: from an ELEVATED console, display only. Do not change any permission or take ownership.
   icacls 'C:\Program Files\VSLDataOps\EcommerceService\PKI-99a7ba6e61f34d3db45e5b78c95d55c1\api-client-key.pem'
   icacls 'C:\Program Files\VSLDataOps\EcommerceService\PKI-99a7ba6e61f34d3db45e5b78c95d55c1\ia-signing-private.pem'
   ```
3. Make the owner decisions in the register (engineering cannot): none was made or assumed here. (closes G1-G6, registers 1-4 and 9-15)

The commands never set `ASSISTANT_EVENT_CODES_RATIFIED` or `ECOMMERCE_SERVICE_ENABLED`, never change a digest, ACL, certificate or permission, and never start or stop the service. After the owner decisions: apply them through the owner's own process, then run the governed live checks G1-G6 and rerun this reconciliation.

## 11. Regression test results

| Run | Result |
|---|---|
| Python 3.12.3, full suite, 15 Dec | 4107 passed, 87 skipped, 0 failed |
| Python 3.10.20, full suite, 15 Dec | 4107 passed, 87 skipped, 0 failed |

Skipped is not passed. The 87 skips: 44 SQL Server integration (opt-in), 1 live OpenAI, 28 Windows ACL acceptance, 6 API-account-only, 8 git-ignore assertions that need a git work tree (run separately on the real repository: all 8 hold). All runs are Linux and offline; nothing in this section is Windows or live evidence. The only source file changed in Phase 9.16 is a test, `tests/test_p99_route.py` (T2).

## 12. Phase 10 entry checklist

| Entry condition | Status | Basis |
|---|---|---|
| Phase 9 backend architecture stable | MET (offline) | Full suite 4107 passed on Python 3.10 and 3.12; no service source changed. |
| Diagnostics service securely deployable | MET live, with one MANUAL item | Release ACL and integrity (W11, W12), ACLs (W1-W7, W9), pin (W8) and the running service (M1, M2) verified on Windows; W13 is MANUAL and the live PKI folder is unnamed (T7). |
| Mutual TLS works | MET live | Offline real-socket tests (O5) and the five live probe checks plus /healthz 200 against the running service (M3-M8, runner B:35-B:39, 16 Dec). |
| Database permissions verified | MET (live SQL) | Read-only reader, no writable table, simulation database denied, nine of nine tables, eight of eight tools; raw JSON archived and hashed (S4-S25). |
| VSL governance integration tested | MET offline; live BLOCKED | Fixture registry only; production digest unchanged; proposed digest and EV-A01..EV-A06 unapproved. |
| Investigation workflow integrated | MET offline; live BLOCKED | Ten-stage workflow through the real API route offline; live needs the owner decisions. |
| Audit evidence verified | NOT MET live | Needs ratified event codes. |
| Regression tests pass | MET | 4107 passed, 0 failed on both Python versions. |
| Release reproducible | PARTLY | Entries identical (owner-supplied); the wheel file hash differs from a fresh build, explained as zip-container metadata but not independently proven; owner sign-off open. |
| Open owner decisions documented | MET | 17 decisions, none made. |

**Recommendation: NOT READY for Phase 10.** The gate (Phase 9 accepted) is not met, and the scope decision (register 15) is open. No Phase 10 work was started.

## 13. What this reconciliation did not do

It changed no application source, no pinned file, no database permission, no TLS setting, no certificate, no ACL and no release; it set no flag and no digest; it started and stopped nothing; it made no approval; and it did not stage, commit or push. It changed one test (T2), updated documents, and read the archived evidence without modifying it.
