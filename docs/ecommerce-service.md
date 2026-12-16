# Ecommerce Diagnostics Service (Phase 9.3)

Status: implemented and tested OFFLINE. Not live. No SQL Server connection, Windows identity, certificate, ACL or grant has been
created or verified by this phase, and nothing here enables assistant execution.

## What it is
A separate, closed REST process that runs as the dedicated read-only Windows account (`<MACHINE>\dq_reader`) and wraps the
existing in-process Ecommerce MCP server and the unchanged read-only guard. Two routes only:

* `GET /healthz` (needs a valid client certificate; no database query)
* `POST /v1/tools/{tool}` for exactly the eight existing tool names

There is no `/mcp` endpoint, no tool listing, no SQL/shell/Python execution, no write path and no cross-database interface. The
main API keeps its own identity; the service is never reachable by a person directly.

## Per-call checks (all before any database connection)
mutual TLS 1.3 (pinned client certificate) -> body schema -> Invocation Authorisation: size, key id, Ed25519 signature, audience,
issue/expiry (30 s, never above 60 s), not issued before this process booted, tool, capability-to-tool mapping, argument digest,
registry digest -> atomic one-time consumption of the invocation id and the decision id (1,024 live entries maximum; a restart
invalidates earlier authorisations; one worker only). Output must pass the counts-only contract (<= 64 KB) or the whole result is
`output_rejected`. The API independently re-verifies the reply (identity fields, digest, size, contract) before storing anything.

## Inert by design
No Ecommerce capability is registered and the audit event codes EV-A01..EV-A06 are unratified, so admission always denies and
`AssistantGovernance.authorise_dispatch` can never issue an authorisation. The API only wires a client when
`ECOMMERCE_SERVICE_ENABLED=1` and every certificate/key file exists; otherwise the routes answer 503. Registering the capabilities,
re-pinning the registry digest and ratifying the events are Phase 9.6 decisions.

## Owner steps (not done by this phase)
1. Build the release: `python scripts/build_ecommerce_service_release.py --out <new folder outside the checkout>`.
2. Create a dedicated Python environment for the service (outside the main checkout, readable by `dq_reader`), install the wheel and
   `requirements-service.txt`.
3. Generate certificates and keys into a new folder outside the checkout: `python scripts/ecommerce_service_pki.py --out-dir <folder>`.
4. Review, then apply, the ACLs: `scripts/windows/Set-EcommerceServiceAcls.ps1` (dry run unless `-Apply`).
5. Copy `config/ecommerce_service.conf.example`, fill in the pins printed in step 3, start with `scripts/windows/Start-EcommerceService.ps1`.
6. On the service account's console run `tests/test_p93_windows_acl.py` (needs `P93_WINDOWS_ACL_ACCEPTANCE=1`).
7. Separately approve: the `dq_reader` login and read-only grants (existing Phase 9 runbook), and the Phase 9.6 registry/event decisions.

Rotation: certificates last 90 days; start rotating 30 days before expiry; a second client pin may overlap at most 14 days.

## Sensitive data
Only counts, rule ids, `table:` tags and approved timestamp aggregates leave the service. The guard allows `MIN`/`MAX` only inside a
single reviewed site fed by a fixed list of timestamp columns, and the result contract rejects any other column in a min/max entry.

## Concurrency: the service runs ONE diagnostic at a time
The limit is global to the service process, not per user. There is exactly one worker and one execution slot (`asyncio.Semaphore(1)` in
`ecommerce_service/app.py`), chosen for deterministic evidence and a bounded load on the database. It is not configurable here, and it must not be
raised by adding workers (`workers` must stay 1: replay protection and the slot are in-process).

* A call that finds the slot taken waits up to 2 seconds, then the service answers **HTTP 503 `{"error": "busy"}`**.
* The service refuses `busy` BEFORE it consumes the authorisation, so on the service side nothing is spent. On the API side the
  authorisation is one-shot: the decision was marked dispatched when the authorisation was issued, the API never presents the same
  authorisation again, and there is no automatic retry. **In practice a `busy` run is a failed run and its admission is consumed; the owner
  admits a new decision to try again.** (Retrying the same authorisation would be safe at the service, but it would make the dispatch
  re-usable and is deliberately not done.)
* The API records this as a run with `status: failed`, `error_kind: busy` and an `error_message` saying exactly that. It never shows `busy` as a
  success, a queue position or a pending run.
* **The cap of two active runs per principal does not override the service limit.** It bounds how many runs one person may have recorded as
  `pending` or `running`; the service still executes one at a time, so a second concurrent run is expected to be refused as `busy` unless the first has
  finished. The cap is a ceiling on bookkeeping, not a promise of parallelism.
* Time limits, outside in: the service stops a tool after 62 s (`timeout`), the API client waits at most 70 s (+3 s to connect), and a run's deadline
  is 75 s. The client limit is below the deadline on purpose, so a live worker has always exited before its run can be expired.

## Errors a run can end with
| `error_kind` | Meaning | Authorisation |
|---|---|---|
| `busy` | the service was running another diagnostic (503) | consumed; admit again |
| `timeout` | the tool or the client wait hit its limit | consumed |
| `service_unavailable` | no TLS connection (service down, wrong certificate, handshake failure) | consumed |
| `authorisation_rejected` | the service refused the authorisation (`ia_*`, including replay) | consumed |
| `output_rejected` | the reply broke the counts-only contract at the service or at the API | consumed; nothing stored |
| `identity_mismatch`, `tool_error`, `db_error`, `guard_refused`, `result_too_large` | the reply did not match, or the tool or guard refused | consumed |
| `cancelled` | cancelled before it started, or the owner asked to cancel and the worker has since exited | consumed |
| `expired`, `interrupted` | the run passed its deadline without finishing; `interrupted` is the same found at start-up | consumed |

## Starting a run: ordering and failures
`start` checks the two caps with a read-only query first, so a refusal you could have predicted (too many active runs, a duplicate of a run still
active) NEVER spends the one-shot authorisation. The run row is created only after the authorisation is issued, and `create` repeats the caps atomically.
If it then fails anyway (a race lost to another request, or the database is unavailable) the decision is closed as failed in governance, the
authorisation is dropped unused, nothing is sent to the service, and the API answers 409 `diagnostic_run_conflict` or 503
`diagnostic_run_not_recorded` with `authorisation_consumed: true`. The same decision can never be dispatched again; a new admission is needed.

## Cancellation (and what it does not mean)
* **A pending run** is cancelled for certain, immediately (HTTP 200, `cancellation: confirmed_before_start`). Nothing was sent.
* **A running run** only has the request recorded (HTTP 202, `cancel_requested_at` set, `cancellation: requested`). The run STAYS `running` and keeps
  its slot, and its worker stays accounted for, until the worker has exited. Expiry never marks a worker that is still alive in the API process as gone.
* When the worker exits: if the result had already arrived the run is `completed` and `cancellation: not_effective`; otherwise it is
  `failed`/`cancelled` and `cancellation: worker_exited`.
* **Limitation.** The API cannot interrupt the single read-only query running at the service: the service stops it at its own 62 s limit, and the
  API waits for the worker rather than abandoning it. So a cancellation is never reported as "the database operation has stopped". The query is read-only
  (the unchanged guard allows reads only), so letting it finish cannot create side effects; it only holds the service's one slot until it ends.

## Scheduled upkeep (retention and expiry)
The application lifespan runs one `asyncio` task (no scheduling dependency):

* every 60 s: overdue `pending`/`running` runs are expired (a run whose worker is alive in this process is skipped);
* every hour: runs finished more than 30 days ago are removed, then at most 500 completed and 100 failed runs per principal are kept (newest first).

Pending and running rows are never removed. Each pass is one bounded transaction (at most 10,000 aged rows and 200 principals per pass; the rest
waits for the next pass). With several API processes the database write lock serialises the passes, so they cannot interleave destructively; a second
pass simply finds nothing left to do. Start-up marks only runs already past their deadline as `interrupted` (another process may own a run still
inside its deadline) and runs one pass. The task is cancelled and awaited on shutdown, and a pass in flight is allowed to finish. The task never
builds the service container and logs only exception types. The only DELETE statements involved are the two pinned in `app/persistence/diagnostic_runs.py`
and guarded by `tests/delete_guard.py`.

Schema: migration 6 (the `diagnostic_runs` table) is unchanged and immutable. Migration 7 adds the nullable `cancel_requested_at` column with the single
reviewed statement `ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT`. It is safe on every database: a fresh install runs 6 then 7; a
database at version 6 gains the column and keeps every row; a database that already has the column (an earlier draft of migration 6 created it) skips the
ADD COLUMN and just records version 7. Nothing is recreated or deleted. The "a cancel request exists only for a running run" rule is enforced by the store's
UPDATE (`status='running'`), not by a table CHECK, because an added column cannot carry the earlier draft's table-level CHECK.


## Windows installation (owner-run; nothing here has been executed by the engineering work)
Placeholders: `<ROOT>` a folder outside the checkout (for example under Program Files), `<MACHINE>`, `<API>`. Use an elevated console only where marked.
1. Build the release (normal console, in the checkout): `python scripts\build_ecommerce_service_release.py --out <ROOT>\Release-<id>`. It writes the wheel, `requirements-service.txt` and `MANIFEST.sha256`.
2. Create the dedicated environment OUTSIDE the checkout: `py -3.12 -m venv <ROOT>\venv`, then `<ROOT>\venv\Scripts\python.exe -m pip install -r <ROOT>\Release-<id>\requirements-service.txt <ROOT>\Release-<id>\*.whl`. (Network access to the package index is needed once; the environment must be readable and executable by `dq_reader` and not writable by it.)
3. Generate the PKI into a NEW folder outside the checkout: `python scripts\ecommerce_service_pki.py --out-dir <ROOT>\PKI-<id>` (certificates are valid 90 days; plan the rotation). Pin: `python scripts\ecommerce_cert_pin.py <ROOT>\PKI-<id>\api-client-cert.pem`.
4. PRIVILEGED: `Set-EcommerceServiceAcls.ps1` dry run, review the `DRY :` lines, then `-Apply` elevated (see docs/phase9-owner-actions.md C.4).
5. Config: copy `config\ecommerce_service.conf.example` to `<ROOT>\ecommerce_service.conf` (readable by `dq_reader`, not writable), set the four `*_file` keys to `<ROOT>\PKI-<id>`, `client_cert_pin` to the pin, `db_server=localhost\YOUR_INSTANCE`; leave `host`, `port`, `workers`, `db_encrypt`, `db_trust_server_certificate`, `registry_digest_pin` as shipped. The service loads nothing from the checkout and the file has no field for a secret.
6. API process environment (never in `.env` committed to the repository): `ECOMMERCE_SERVICE_ENABLED=1`, `ECOMMERCE_SERVICE_SERVER_CERT=<PKI>\service-cert.pem`, `ECOMMERCE_SERVICE_CLIENT_CERT=<PKI>\api-client-cert.pem`, `ECOMMERCE_SERVICE_CLIENT_KEY=<PKI>\api-client-key.pem`, `ECOMMERCE_IA_SIGNING_KEY=<PKI>\ia-signing-private.pem`, optional `ECOMMERCE_SERVICE_PORT` (default 8765). The API account reads these files; `dq_reader` cannot.
7. Start as the reader, never elevated: `Start-EcommerceService.ps1 -ServiceAccount '<MACHINE>\dq_reader' -ServicePython <ROOT>\venv\Scripts\python.exe -ConfigFile <ROOT>\ecommerce_service.conf -Run` (the account's secret is typed into the `runas` prompt only).

### Rotation and failure recovery
* Rotate by generating a new PKI folder, re-running the ACL script for it, setting `client_cert_pin_next` plus the overlap dates (at most 14 days) while both API certificates are valid, then switching the API variables and removing the old pin. A service that is started with a pin that does not match its configured client certificate, a registry digest other than the approved one, or a certificate that is expired or not yet valid refuses to start (read the message; do not weaken a check).
* A rejected, replayed or expired authorisation is a failed run, never retried automatically; the one-shot decision is consumed.
* A wait that elapses, or a cancel requested while a run executes, is reported as UNCERTAIN: the worker may still be running. Check `GET /ecommerce/diagnostics/runs/{id}` before repeating anything.
* Restarting the service invalidates every earlier authorisation; runs that were in flight become `interrupted`/`expired` on the API side.

## Investigation workflow (Phase 9.9)
`POST /ecommerce/investigations` (`investigation:run`, exactly the `investigation_runner` role) runs a deterministic LangGraph state machine:
question, classification, required context, selection, VSL checks, admission, execution, evidence validation, interpretation, response. It contains no
language model. Each selected tool is admitted by `AssistantGovernance.admit` immediately before it runs and executed through `EcommerceDiagnostics`
(signed one-shot authorisation, mTLS, result contract). A refused admission, failed run, cancel, elapsed wait or exhausted time budget is reported in
`limitations` and `status` (`cancelled`, `uncertain`, `inconclusive`, `not_available`), never as a clean result. It proposes and executes no remediation.
With the production registry (no Ecommerce capability registered) it answers `not_available` and admits nothing.
