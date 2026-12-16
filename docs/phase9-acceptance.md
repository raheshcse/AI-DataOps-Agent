# Phase 9.10: consolidated acceptance procedure

One procedure, fifteen items, run in order. Every item has a command, the expected result, who runs it, and which of five statuses it can hold.
Nothing in this document has been executed by the automated engineering work; the statuses below are what the **repository** can claim today.
Placeholders: `<MACHINE>`, `<API>` (the API account), `<CHECKOUT>`, `<PKI>`, `<RELEASE>`, `localhost\YOUR_INSTANCE`.

## Status vocabulary (never merged)
| Status | Meaning |
|---|---|
| OFFLINE-TESTED | covered by the automated suite (Linux/CI, SQLite stand-ins, a stand-in service). Proves the code, not your machine |
| WINDOWS-VERIFIED | a Windows check you ran and saw pass |
| LIVE-SQL-VERIFIED | a query/tool run against the real SQL Server as `<MACHINE>\dq_reader` and seen to pass |
| OWNER-BLOCKED | cannot run until an owner-only action is done (listed in the last section) |
| NOT-INTEGRATED | does not exist yet |

Production readiness is **not** claimed anywhere. It needs items 1-15 all WINDOWS/LIVE-VERIFIED, plus the owner decisions below.

## The read-only checker
`scripts\windows\Test-Phase9Acceptance.ps1` prints its plan by default and with `-Run` performs only read-only checks (icacls display, hashes,
certificate bytes, read-only SQL permission queries). It never reads a private key's content (each key gets one open-for-read access probe, closed at once; keys a role must NOT read must be refused, which is a PASS, and are not inspected with icacls), starts nothing, changes nothing, refuses to run elevated and
exits 1 on any FAIL. MANUAL and BLOCKED lines are not passes.
```
# as <API>, normal console
.\scripts\windows\Test-Phase9Acceptance.ps1 -Role Api -CheckoutRoot <CHECKOUT> -PkiDir <PKI> -ReleaseDir <RELEASE> -ServiceAccount '<MACHINE>\dq_reader' -ApiAccount '<MACHINE>\<API>' -ExpectedClientPin <pin>
# as dq_reader, console started with runas (the password is typed into the runas prompt, never into a script)
.\scripts\windows\Test-Phase9Acceptance.ps1 -Role Service -CheckoutRoot <CHECKOUT> -PkiDir <PKI> -ReleaseDir <RELEASE> -ServiceAccount '<MACHINE>\dq_reader' -ApiAccount '<MACHINE>\<API>' -SqlInstance 'localhost\YOUR_INSTANCE'
```
Per role: the API account must read `api-client-key.pem` and `ia-signing-private.pem` and be denied `service-key.pem`; the service account the reverse; both read the public certificates. The full DACL of the keys a role cannot read is an elevated, separate administrator check (`icacls <PkiDir>\<key>`, display only); the script reports it as MANUAL.
Decisions are taken from the Windows security API (Get-Acl, SIDs, access masks, inheritance flags), not from `icacls` text, and every FAIL prints its full evidence (probe result and one line per ACE). A full-control deny is shown by `icacls` as `(N)`; the script checks the mask. Release hash mismatches print the entry name with expected and actual SHA-256.
The release folder has no access entry for the API account by design, so `-Role Api` reports a denied listing as an expected PASS and the manifest check as MANUAL. The manifest is verified by the standalone `scripts\windows\Test-EcommerceReleaseIntegrity.ps1` (flat, non-recursive, phase-labelled output): run it with `-Role Service` as the service account from a copy placed OUTSIDE the checkout (the service account is denied the checkout), or with `-Role Admin` from an administrator console.
Run each without `-Run` first and read the plan. The script was written without a PowerShell interpreter available to the engineering environment: its
syntax and logic are covered by static tests only, so its first execution is itself part of acceptance. Read any FAIL as a finding, not as a script bug, until you have looked.

## The fifteen items
| # | Item | How | Who | Offline today | Live today |
|---|---|---|---|---|---|
| 1 | Windows ACLs | script above (checkout deny, PKI, release); `tests/test_p93_windows_acl.py` with `P93_WINDOWS_ACL_ACCEPTANCE=1` once per account | both accounts | OFFLINE-TESTED (ACL model including SYNCHRONIZE, golden dry-run) | not run |
| 2 | Account identity | `whoami` equals the role's account; the service refuses any other identity at start | both | OFFLINE-TESTED (identity guard) | not run |
| 3 | Release integrity | the script hashes every entry of the release WHEEL and compares with `MANIFEST.sha256` (the manifest lists wheel entries, not files in the release folder); it also prints the hashes of the wheel file and `requirements-service.txt`, which the manifest does not cover, for you to record. The service does not itself re-verify the manifest at start | either | OFFLINE-TESTED | not run |
| 4 | PKI permissions and pins | script; `python scripts/ecommerce_cert_pin.py <PKI>\api-client-cert.pem` must equal `client_cert_pin` | API | OFFLINE-TESTED (pin algorithm, key separation model) | not run |
| 5 | SQL login and user mapping | script (service role), or the queries below | service | OFFLINE-TESTED (script text only) | not run |
| 6 | Nine-table read-only | script (SELECT=1; INSERT, UPDATE, DELETE=0; db_owner/db_datareader/db_datawriter=0) | service | OFFLINE-TESTED (grant generator) | not run |
| 7 | Simulation isolation | `HAS_DBACCESS` is 0 for `dataops_sim`, `dataops_sim_test`, `dataops_demo_test` | service | OFFLINE-TESTED (guard) | not run |
| 8 | Service health | start with `Start-EcommerceService.ps1 -Run` (owner), then the API's client calls `/healthz` over mTLS | owner | OFFLINE-TESTED (stand-in) | OWNER-BLOCKED (service not started) |
| 9 | Mutual TLS | TLS 1.3 minimum, client certificate mandatory for every path including `/healthz`, loopback only, pinned client certificate | owner | OFFLINE-TESTED | OWNER-BLOCKED |
| 10 | Invocation Authorisation issuance and validation | signed, 30 s lifetime, bound to decision id, capability, tool, arguments and registry digest | owner | OFFLINE-TESTED | OWNER-BLOCKED (production registry has no Ecommerce capability) |
| 11 | Replay rejection | a second use of the same authorisation is refused (`ia_replayed`) | owner | OFFLINE-TESTED | OWNER-BLOCKED |
| 12 | The eight tools | each runs once, read-only, counts-only, result validated | owner | OFFLINE-TESTED (stand-in) | OWNER-BLOCKED |
| 13 | Governance admission and audit evidence | admit, dispatch, complete events in the ledger | owner | OFFLINE-TESTED (fixture registry) | OWNER-BLOCKED (digest, EV-A01..EV-A06 unratified) |
| 14 | End-to-end assistant/runner workflow | `POST /ecommerce/investigations` (LangGraph, ten deterministic stages) | owner | OFFLINE-TESTED through the real API route | OWNER-BLOCKED |
| 15 | Cancellation and failure handling | cancel before dispatch, cancel requested while running, wait elapsed, service down, invalid reply, time budget | owner | OFFLINE-TESTED (`tests/test_p99_route.py`) | OWNER-BLOCKED |

Item 14 is **integrated** (9.9): the ten stages are a LangGraph graph in `app/agent/investigation_workflow.py`; the only ports to the world are in
`app/services/governed_investigations.py` (registry check, `AssistantGovernance.admit`, `EcommerceDiagnostics.start/execute`); the route adds nothing else.
Not integrated, by design: the older LLM-planner agent (`app/agent`, `ECOMMERCE_PROFILE`) still drives the direct stdio MCP path and is a separate,
unchanged path; it does not use the isolated service. There is no autonomous remediation anywhere in either path.

## Release ACL: allow-only (corrected)
The release folder's DACL is protected and holds exactly three entries: SYSTEM full control, `BUILTIN\Administrators` full control and the service account **read and execute**. It has **no deny entry**. The earlier script added `/deny <service account>:(OI)(CI)(W,D,DC)`. That deny is the access mask `0x110156`, which includes SYNCHRONIZE (`0x100000`), and read-and-execute (`0x1200A9`) overlaps it on exactly that bit. Windows needs SYNCHRONIZE to open or list anything, and a deny wins over an allow, so the service account could not open or list the release even though it held a read-and-execute allow. Administrators were unaffected, which is why the elevated check passed. Not holding any write permission is the least-privilege design: the service account has no write, append, modify, delete, delete-child, write-DAC or write-owner right, and nothing is inherited from the parent folder.
`Set-EcommerceServiceAcls.ps1 -ReleaseOnly` applies (or prints) only this section; the checkout deny and every PKI file ACL, including the private keys, are skipped, not read and not reset. `/reset` on the release folder also removes the old deny. After `-Apply` the script reads the descriptor back and stops if the release has a deny entry, an entry for any other principal, a write-like allow for the service account, no read-and-execute allow, or a file that does not simply inherit. `-Role Service` of `Test-EcommerceReleaseIntegrity.ps1` / `Test-Phase9Acceptance.ps1` repeats those descriptor checks and then enumerates the folder, reads the manifest and hashes the wheel. It is read-only and does not attempt a write; the live write attempt is `tests/test_p93_windows_acl.py` (owner-run as the service account). **Applied with `-ReleaseOnly` and verified as the service account on Windows (see docs/phase9-windows-acceptance-results.md).**

## SQL queries (read-only; run as `<MACHINE>\dq_reader`, `sqlcmd -E -S localhost\YOUR_INSTANCE -d dataops_ecommerce_demo`)
```sql
SELECT SUSER_SNAME(), USER_NAME(), IS_MEMBER('db_owner'), IS_MEMBER('db_datareader'), IS_MEMBER('db_datawriter');
SELECT HAS_PERMS_BY_NAME('dbo.ecom_orders','OBJECT','SELECT'), HAS_PERMS_BY_NAME('dbo.ecom_orders','OBJECT','INSERT'),
       HAS_PERMS_BY_NAME('dbo.ecom_orders','OBJECT','UPDATE'), HAS_PERMS_BY_NAME('dbo.ecom_orders','OBJECT','DELETE');   -- repeat for the nine tables
SELECT HAS_DBACCESS('dataops_sim'), HAS_DBACCESS('dataops_sim_test'), HAS_DBACCESS('dataops_demo_test');                 -- all 0
```
Expected: your reader account, 0/0/0, `1,0,0,0` on each of the nine `ecom_*` tables, `0,0,0`.

## Constraint found while consolidating: the checkout deny and the older live scripts
`Set-EcommerceServiceAcls.ps1` denies `dq_reader` the **whole checkout**. `Test-EcommerceLiveReadiness.ps1` runs `scripts.*` modules from the checkout, so it
cannot run as `dq_reader` once that deny is applied. Do not remove the deny to make it work. Live tool evidence comes from the service itself (items 8-15, run
by the API account through the route), which performs the identity verification and the read-only queries as `dq_reader` and reports `identity_mismatch`
or `service_unavailable` otherwise. The script remains valid only from a copy of the validators placed outside the checkout, which is an owner choice.

## Owner-only actions still open
1. Run `Set-EcommerceServiceAcls.ps1` dry run, review, then `-Apply` elevated (items 1, 4); the engineering work never ran it.
2. Install the service environment and config (see docs/ecommerce-service.md "Windows installation"); start the service as `dq_reader` (items 8-9).
3. Decide on the Phase 9.6 registry proposal and its digest; ratify EV-A01..EV-A06; set `ASSISTANT_EVENT_CODES_RATIFIED=1` in the API process; set `ECOMMERCE_SERVICE_ENABLED=1` and the client settings (items 10-15). Until then every admission is refused and the route answers `not_available`.
4. Run both account-level ACL acceptance passes and the SQL queries (items 1-7).
5. Optionally apply indexes after reading `scripts/sql/ecommerce_index_recommendations.sql` (a DBA decision).

## Phase 9.12: commands added

Run from a non-elevated Windows PowerShell 5.1 console, from the checkout as the API account unless stated. Nothing below changes an ACL, a certificate, SQL Server or governance.

* Status logic on the real PowerShell, no service needed: `.\scripts\windows\Get-EcommerceServiceStatus.ps1 -SelfTest`.
* Live listener: `.\scripts\windows\Get-EcommerceServiceStatus.ps1 -ServicePython '<venv>\Scripts\python.exe' -ServiceAccount '<MACHINE>\dq_reader'` (owner and command line are `(not readable without elevation)` for another account's process, reported as INFO, never as PASS).
* Why the deployed wheel hash differs: copy the deployed `MANIFEST.sha256` out as the service account (or elevated), then `python -I scripts\compare_release_manifest.py --deployed <copy> --deployed-wheel-sha256 <hash>`.
* One acceptance command: `.\scripts\windows\Invoke-Phase9Acceptance.ps1 -Mode Test -Role Api ...` (writes `phase9-acceptance.json` and `.md` to `-OutDir`); `-Mode Plan` prints what would run, `-Mode Report -FromJson <file>` renders a saved result.

## Phase 9.13: Ecommerce guard connection (run as the service account, from the staged copy, Python 3.10)

Set the same `DB_*` variables as for the identity check, then, in this order, stopping at the first failure:
1. `python -m scripts.check_database_identity`
2. `python -m scripts.ecommerce_connection_diagnose` (settings only), and, if step 3 fails, `python -m scripts.ecommerce_connection_diagnose --connect`
3. `python -m scripts.ecommerce_check --verify`
4. `python -m scripts.ecommerce_live_validate --confirm-live-read-only` only after step 3 reports `status: ok`.


## Phase 9.14: rule file on the staged copy

The staged project must contain `config\data_quality_rules.yaml` (unchanged, SHA-256 `988bc51abae58a81d7d6c4ecf44f2652c194d3b8fe05912b5bf55eaa4bbc4186`). Order, stopping at the first failure:
1. `python -m scripts.ecommerce_config_check --expect-sha256 988bc51abae58a81d7d6c4ecf44f2652c194d3b8fe05912b5bf55eaa4bbc4186` (no database connection)
2. `python -m scripts.ecommerce_check --verify`
3. `python -m scripts.ecommerce_live_validate --confirm-live-read-only` only after step 2 reports `status: ok`.

## Phase 9.16: the remaining live checks, one runner command

Evidence of the 15 Dec runs is archived under `C:\Temp\phase9-live-acceptance\evidence` (hashes in docs/phase9-final-acceptance-reconciliation.md). The 15 Dec runner FAIL (`no listener on port 8765`) was the status script's intended result while the service was stopped. After the owner started the service, the 16 Dec run (`evidence\run-after-start`: PASS 32, FAIL 0, BLOCKED 7, NOT RUN 6) passed listener identity, the five mutual-TLS probe checks, `/healthz` 200 and the pin. The command used, as the API account and not elevated:

```powershell
$PSVersionTable.PSVersion
.\scripts\windows\Invoke-Phase9Acceptance.ps1 -Mode Test -Role Api -CheckoutRoot '<repo>' -PkiDir '<live PKI folder>' -ReleaseDir '<release folder>' -ServiceAccount '<MACHINE>\dq_reader' -ApiAccount '<MACHINE>\<API account>' -ServicePython '<service python.exe>' -ServerCert '<live PKI folder>\service-cert.pem' -ClientCert '<live PKI folder>\api-client-cert.pem' -ClientKey '<live PKI folder>\api-client-key.pem' -ExpectedClientPin <the pin in the service config> -OutDir '<evidence folder>'
```

`-ExpectedClientPin` makes the runner record the pin comparison itself. Which PKI folder is live is owner decision 9.
