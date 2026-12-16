# Phase 9.11: mutual-TLS investigation, service control scripts and the acceptance runner

Status words used here: OFFLINE-TESTED (repository tests, real sockets, no Windows), WINDOWS-VERIFIED (a check really ran on the owner's machine), LIVE-SQL-VERIFIED, OWNER-BLOCKED, NOT-INTEGRATED.
Results are PASS / FAIL / BLOCKED / NOT RUN. A check that was not executed is never PASS.

## 1. The mutual-TLS discrepancy

Reported: a Python TLS 1.3 client with no client certificate "connected" to 127.0.0.1:8765, and a probe printed "TLS handshake succeeded without a client certificate".

Finding (OFFLINE-TESTED, OpenSSL 3.0 and 3.5, uvicorn 0.54.0): the service source is correct. In TLS 1.3 the client finishes its own handshake BEFORE the server checks the client certificate,
so `wrap_socket()` returns normally on the client and the refusal appears only on the first read (an empty read or a reset). A probe that only checks "did the handshake complete" therefore
reports a false alarm. The correct test is "was an HTTP response ever served?". `tests/test_p911_mtls_network.py` runs tests A to H against the real built server on real sockets:
A no certificate (never served), B/E pinned certificate (TLS 1.3, `/healthz` 200), C rogue and look-alike certificates (never served), D TLS 1.2 (refused), F wrong server pin (client rejects),
G loopback-only binding, H every route requires the certificate. The same 11 tests pass with uvicorn 0.30.0, 0.40.0, 0.54.0 and 0.56.0 (the requirements allow `uvicorn>=0.30`; a clean install today resolves 0.56.0). A control server deliberately built with `CERT_NONE` IS served, and the probe reports FAIL for it, so the tests can fail.

`scripts/ecommerce_mtls_probe.py` is the same logic as a stdlib-only, loopback-only, read-only tool: `python -I scripts\ecommerce_mtls_probe.py --server-cert <service-cert.pem> [--client-cert <api-client-cert.pem> --client-key <api-client-key.pem>]`.
The authenticated checks (presented certificate equals the pinned one, `/healthz` 200 over TLS 1.3) need the API account's key and are NOT RUN without it; the key is never printed.

Open (needs the owner): the deployed wheel (`7da782...f696`) is not byte-identical to a wheel built from the current source (`171bf0c2...`), so the running service may be older code.
To compare, from an elevated console: `Select-String 'ecommerce_service/(runtime|tls|__main__|app|config)\.py' '<Release>\MANIFEST.sha256'`, and compare with the manifest of a fresh build.
No release was rebuilt or replaced: no service source changed.

## 2. Service control (`scripts/windows`)

* `Start-EcommerceService.ps1`: dry run by default, `-Run` starts. Builds ONE quoted argument string (`-I -m ecommerce_service --config "<path>"`), so a path with spaces is not cut at the first space
  (the cause of `'C:\Program' is not recognized`: an unquoted path handed to `cmd`/`runas`). The password is typed at the Windows credential prompt only; it is never an argument, never stored.
  Refuses to run elevated, refuses to start a second listener on the port, and reports PID, owner, path and listener address.
* `Get-EcommerceServiceStatus.ps1`: read-only. Re-discovers the listener each time; fields that Windows hides from a non-administrator say "not readable without elevation" and are never guessed.
* `Stop-EcommerceService.ps1`: dry run by default. Refuses unless exactly one loopback listener whose executable and owner are readable AND equal the expected ones. `taskkill /PID` without `/F`
  first; `-Force` re-identifies and then stops that one PID by id. No kill by name or image.

Static tests only (`tests/test_p911_service_scripts.py`): no PowerShell exists in the test environment. Their Windows behaviour is WINDOWS-VERIFIED only after the owner runs them.

## 3. The acceptance runner

`scripts\windows\Invoke-Phase9Acceptance.ps1 -Mode Plan|Test|Live|Report`. Plan prints what would run. Test runs the read-only checks as the current non-elevated account and writes `phase9-acceptance.json`
and `.md` to `-OutDir`. Live adds the SQL readiness script as the service account. Report renders an existing JSON. Owner decisions are always listed BLOCKED and the script has no way to change them.

## 4. "Could not find platform independent libraries <prefix>"

Not reproduced in the cloud; this is a diagnosis, not a finding. It is printed by CPython when its standard library is not found next to the interpreter, which fits a NuGet Python layout
(`tools\python.exe`) used through a virtual environment whose `pyvenv.cfg` `home` is wrong or unreadable by `dq_reader`. The service itself runs with `-I`, which ignores `PYTHONHOME`/`PYTHONPATH`.
Read-only check as `dq_reader`: `& '<venv>\Scripts\python.exe' -I -c "import sys; print(sys.prefix, sys.base_prefix)"` and read `<venv>\pyvenv.cfg`. Status: NOT RUN.

## 5. Owner decisions (none made here)

Approve or reject the proposed registry digest; ratify EV-A01..EV-A06; set `ECOMMERCE_SERVICE_ENABLED`; reviewed exceptions; Class B/D, `operation:propose`, `approval:decide`; choose the Phase 10 scope
(the repository's Phase 10 document and the owner's 10.1/10.2/10.3 plan differ); confirm which PKI folder is live (two names appear in the owner's messages: read the service config).

## 6. Phase 9.12 additions

**PowerShell 5.1 array defect (FIXED, regression-tested offline, NOT yet run on Windows).** `Get-EcommerceServiceStatus.ps1` failed on Windows with
"The property 'Count' cannot be found on this object". Root cause: a PowerShell function that returns one object returns that object, not a one-element array (the `@(...)` inside the
function is unwrapped on return), so `$listeners = Get-Listeners $Port; $listeners.Count` fails under `Set-StrictMode -Version Latest` exactly when ONE listener exists, which is the normal
case. The same pattern existed in `Start-EcommerceService.ps1` (the duplicate-listener check and the wait loop) and `Stop-EcommerceService.ps1`. Every call site is now `@(Get-Listeners $Port)`.
`tests/test_p912_ps51_semantics.py` lints every script in `scripts/windows` for the whole bug class (a variable used with `.Count` or an index must be assigned as an array), is mutation-tested
(the original line makes it fail), and keeps the three copies of the shared identity helpers identical. The lint is static: it is not Windows verification.

**Run the real logic on Windows with one command.** `.\Get-EcommerceServiceStatus.ps1 -SelfTest` runs the decision logic on mock listeners (zero, one, many, non-loopback, expected and unexpected
executable, matching and different account, unreadable details, a base interpreter started by the venv launcher). Single-listener cases are returned through a scriptblock, which reproduces the 5.1
unwrapping. It does not look at the real service. The acceptance runner executes it first (item A0). Until you run it, it is NOT RUN.

**Why the listener reports the base `python.exe` (EXPECTED BEHAVIOUR, not yet confirmed on this machine).** On Windows a virtual environment's `python.exe` is a small launcher that starts the
base interpreter named by `home =` in `pyvenv.cfg` as a child process and waits for it. The process that owns the listening socket is therefore the child, whose executable is the BASE
`python.exe` (here the shared NuGet `tools\python.exe`) and whose parent is `<venv>\Scripts\python.exe`. Windows reports exactly that. It would indicate a wrong launch only if the parent were not the venv launcher.
The scripts now accept the base path ONLY when the parent process is the venv `python.exe`; otherwise it is a MISMATCH. Confirm with the status script (it prints the parent path), as the service account or elevated.

**Release hash difference.** The device source of the service package and of the builder is byte-identical to the source I built from, with no CRLF conversion; two builds under different zlib versions gave
the same wheel hash. So the current source produces `171bf0c2...`, and the deployed `7da782...` was built from different content or a different container. Which, only the deployed manifest can say:
copy `MANIFEST.sha256` out of the release (as the service account or elevated; it is not secret) and run
`python -I scripts\compare_release_manifest.py --deployed <copy> --deployed-wheel-sha256 7da782b2d44b4c898386b486a76dfafb6be5d0638e7457dde37c76da1f7af696` from the checkout.
It prints IDENTICAL-ENTRIES (then nothing needs rebuilding) or lists each CHANGED/ADDED/REMOVED entry with its repository file. It never replaces a release. Until then the cause is NOT DETERMINED.

## 7. Phase 9.13: why `ecommerce_check --verify` reported `connection_failed` while the identity check connected

Symptom (owner run as the service account on Windows): `scripts.check_database_identity` connected to the named instance; `scripts.ecommerce_check --verify` returned the guard refusal `connection_failed` ("details withheld").

Root cause (reproduced offline with real subprocesses and the real settings; not yet re-run on Windows): `--verify` does not connect in its own process. It starts the Ecommerce MCP server as a child process, and the MCP SDK passes a child only a short allow-list of variables
(`PATH`, `SYSTEMROOT`, `TEMP`, `USERNAME`, ...). `DB_SERVER`, `DB_DRIVER` and the other `DB_*` variables of the session were not inherited, and the service account has no `.env` (it cannot read the API's), so the child resolved the built-in default `DB_SERVER=localhost`: the DEFAULT instance, which SQL Server Express does not have.
That value still passes the guard's own checks (Windows authentication, local server), so the failure surfaced only at login, and the guard withholds the driver error by design. The connection string, `admin=False`, Windows integrated authentication, the fixed Ecommerce database, the encryption options and the timeouts are identical on both paths; the TLS certificate was never involved.

Fix, in the component that launches the child (the guard is untouched): `app/db/child_env.py` forwards ONLY the seven non-secret connection-target settings (`DB_SERVER`, `DB_NAME`, `DB_AUTH_MODE`, `DB_DRIVER`, `DB_ENCRYPT`, `DB_TRUST_SERVER_CERTIFICATE`, `DB_LOGIN_TIMEOUT_SECONDS`) when they are set; `default_server_params(module, env=...)` accepts them;
`scripts/ecommerce_check.py` and `scripts/ecommerce_live_validate.py` pass them. `DB_USER`, `DB_PASSWORD`, API keys and every other variable are not forwarded; `TrustServerCertificate` is whatever the session already set (the owner's is false); nothing grants, creates or changes anything. `app/agent` still does not read the environment (an existing test enforces it).

Diagnostic: `python -m scripts.ecommerce_connection_diagnose` compares the target each launch resolves (session, child as launched before the fix, child as launched now) without connecting; `--connect` also opens and closes one connection per scenario, runs no SQL, and reports the ORIGINAL error class, SQLSTATE, native ODBC code and a redacted first line. If a login is ever refused for a real permission reason, this is where it shows.

Follow-up, not changed here: the older simulation investigation path (`app/services/investigations.py`, default target) launches its child with the same default and only works when its database settings are in `.env`. The Ecommerce path does not use it.


## 8. Phase 9.14: `ECOM-RULE-CONFIG` on the staged acceptance copy

After the 9.13 fix `ecommerce_check --verify` connected but then reported `ECOM-RULE-CONFIG` ("the configuration failed validation").

- **Root cause (reproduced):** the staged project held only `app/` and `scripts/`. The rule file path is derived from the package location (`<project root>/config/data_quality_rules.yaml`), so on the staged copy it did not exist. `_read_config` raised `DataQualityConfigError("Configuration file could not be read (missing or not accessible).")` and `open_context` deliberately reports every rule-file problem as the generic code. The rule file is valid: the real reader accepts the repository copy, and OLIST-008 stays `business_signal`, OLIST-009 stays disabled and the execution mode stays `read_only`.
- **Fix:** copy the existing `config/data_quality_rules.yaml` into the staged project unchanged. No source, rule or guard change. SHA-256 of the file: `988bc51abae58a81d7d6c4ecf44f2652c194d3b8fe05912b5bf55eaa4bbc4186`.
- **Tool added:** `python -m scripts.ecommerce_config_check [--expect-sha256 <hex>]` runs the same validation, prints the safe error message, whether the file exists and is readable by the current account, its SHA-256 and the three invariants. It makes no database connection and runs no SQL.
- **Staging rule:** a staged copy for live acceptance needs `app/`, `scripts/` and `config/data_quality_rules.yaml`. `reports/` is created on demand by `ecommerce_live_validate` and needs write access for the account that runs it.
