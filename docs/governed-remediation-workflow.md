# VSL-governed database remediation workflow

Status: implemented and offline-tested. **The real SQL Server write is NOT ENABLED** (no approved scratch database, writer identity, verifier identity or grants exist). Production readiness: NOT READY. This document does not change the Phase 9 scorecard, any owner decision or any registry digest.

## Workflow

Detect, Explain, Propose, Govern, Approve, Execute, Verify, Audit. Every database write needs a human approval in this release; nothing is autonomous.

| Step | Component (all existing unless marked NEW) |
|---|---|
| Detect / Explain | Investigation agent and its read-only diagnostics (unchanged). It yields a structured finding. |
| Propose | NEW `app/gateway/remediation.py`: a deterministic planner. Structured finding in, typed `ProposedAction` out. No model-written SQL, database, filter or risk class; the table, key and permitted fields come from the server-side allow-list `WRITE_TARGET_ALLOWLIST`; the "from" and "to" values must satisfy a fixed per-field rule (`orders.status`: domain placed/paid/shipped/cancelled, transitions placed>paid, paid>shipped, placed>cancelled, paid>cancelled). Refusals are closed codes. |
| Govern | Governance Gateway, risk-policy-v2, environment registry, compiled VSL gates, PSET-000001 deny-overrides (unchanged). A protected or unlisted database is BLOCKED: no approval request, no grant. |
| Approve | Digest-v2 `ApprovalService`; `POST /approvals/{id}/decision` by `recovery_admin` only records the decision and never executes (unchanged). |
| Execute | The durable queue is the operation store (state APPROVED). NEW `python -m app.gateway.cli worker` loops `run_approved`; each operation is revalidated (ledger, policy digest, risk, target, busy-target barrier, writer and verifier readiness), VSL gates run again, the approval is consumed once, a single-use sealed grant is issued, and only then the writer is called. No new queue, no HTTP route executes anything. |
| Write | NEW `app/writer/sqlserver.py` `SqlServerWriteAdapter` behind the existing `WriteAdapter` contract. |
| Verify | NEW `SqlServerVerifier` (read-only, `SELECT` only) run under a different identity through `SubprocessVerifier`. |
| Audit | VerbaLedger events EV-01..EV-19 and the evidence route `GET /operations/{id}/evidence` (unchanged). |

## The writer

Everything below happens before the grant is redeemed, so a refusal has no effect: seal, plan digest, template id and expiry; target on the allow-list and not a protected database (`dataops_sim`, `dataops_ecommerce_demo`, system databases); permitted fields only; key column not writable; at most 25 keys; complete expected-before values; a connection over Windows integrated authentication (`Encrypt=yes`, `TrustServerCertificate=no`, no user name or password, local server only); then the live identity and privilege query: correct database, `ORIGINAL_LOGIN` equals `SUSER_SNAME` (no impersonation), the login equals the approved writer identity, is not on the forbidden list (dq_reader, dataops_app, sa, administrator, dbo...), is not sysadmin or db_owner, has no INSERT or DELETE on the object and no table-level UPDATE (column-level only).

Then: `SET XACT_ABORT ON`, `LOCK_TIMEOUT`, per key `SELECT ... WITH (UPDLOCK, ROWLOCK, HOLDLOCK)` and compare with the approved expected-before values, then one fixed parameterised `UPDATE ... WHERE key = ? AND field = ?` per key. Each must affect exactly one row. Any mismatch rolls back and returns `rolled_back` (FAILED, nothing written). Before COMMIT the adapter checks a cancel event and the monotonic budget; a writer that outlives the execution budget rolls back rather than committing late (late-commit fencing). A COMMIT whose answer is lost is `unknown` and the operation is UNCERTAIN. Results carry closed reason codes only: no SQL text, driver text, server name or credential.

## The verifier

It re-reads the exact rows with a login that must differ from the writer, must not hold UPDATE, INSERT or DELETE, and is not sysadmin or db_owner. It reports VERIFIED (`passed`, effect `applied`), NOT_VERIFIED (`failed`: field not updated, unexpected value, other columns changed, key missing or duplicated) or UNKNOWN (`unavailable`, with bounded retries by `VerificationService`; never turned into a pass).

Identity design: with integrated authentication a process has one SQL identity, so verifier independence needs a separate process. The worker runs as the writer identity and starts the verifier as a child process (`GATEWAY_VERIFIER_COMMAND`, a JSON list, no shell) that the owner configures to run `python -m app.writer.sqlserver verify` under the verifier account. **Known deviation from the Phase 6 design:** the worker process holds the approval key, the grant key, the ledger and the writer's token together. Owner acceptance is required (or a split into a dedicated writer process).

## UNCERTAIN handling

There is no automatic retry (INV-016) and the target stays protected by the in-flight barrier. NEW `python -m app.gateway.cli resolve-uncertain OPERATION_ID --outcome failed|succeeded` (token read with `getpass`) lets a `recovery_admin` close the operation, but only against a fresh independent verifier read: `failed` needs every row unchanged, `succeeded` needs the approved values. It never writes to the target database. The comparison of other columns is not repeated (recorded as `other_columns_check: not_repeated` in the EV-19 event).

## Permissions

`operation:propose` is held by no role and still is. `POST /operations/remediation` requires it, so it answers 403 for every existing role. Tests grant it to a test principal with a monkeypatch (the existing pattern). Granting it in production is owner decision OD6-03/OD6-04. `POST /operations/remediation/preview` needs only `operation:read` and records nothing.

## Configuration (production default is unchanged: fail closed)

> Update: the worker no longer runs `SqlServerWriteAdapter` in-process. It is run only inside the separate executor process (see "Asymmetric grant signing" below); the worker holds `ExecutorProcessAdapter`.

Without `GATEWAY_SQL_SERVER` the wiring keeps `DisabledWriteAdapter` and `UnavailableVerifier`. The real adapters report themselves not ready until the owner supplies all of: `GATEWAY_SQL_SERVER` (local server), `WRITE_TARGET_ALLOWLIST` entry (`demo-test:<db>.<schema>.<table>:<key>:<field>`), `WRITER_IDENTITY`, `WRITER_SQL_GRANTS_APPROVAL`, `WRITE_INFRASTRUCTURE_APPROVAL`, `WRITER_ACTIVATION_APPROVAL`, `VERIFIER_IDENTITY`, `VERIFIER_IDENTITY_APPROVAL`, `GATEWAY_VERIFIER_COMMAND`.

## Outstanding prerequisites for a live write (all owner/DBA-controlled, none created here)

See "Owner and DBA prerequisites" below for the exact list. Real SQL writing is NOT ENABLED.

## Running the demo

`python -m tests.demo_governed_remediation` serves the real API on `127.0.0.1:8765` and runs the detect step (findings from stored diagnostic evidence), Scenario A (protected Ecommerce database: BLOCK, no approval, no grant, no database call) and Scenario B (approved lifecycle through the separate executor protocol). Scenario B is SIMULATED: the production adapters run over an in-memory test-double database driver and a thread standing in for the executor process.

## Live inspection of the existing databases (read-only, 16 December 2026)

Inspected with read-only catalog and SELECT queries only, in SSMS under the owner's own Windows login, against the local instance. Nothing was written, created, granted or revoked.

| Finding | `dataops_demo_test` | `dataops_sim_test` |
|---|---|---|
| Exists, online | yes | yes |
| Schema | simulator schema (`orders` etc.) | same |
| `orders` rows | 176 (3 tagged `SCN-03-DUPLICATE-RECORDS`: orders 174, 175, 176, status `paid`) | 180 (4 tagged `SCN-02-DATA-QUALITY`, 3 tagged `SCN-03-DUPLICATE-RECORDS`) |
| CHECK constraints on `orders` | `ck_orders_status_valid` (`placed`, `paid`, `shipped`, `cancelled`), `ck_orders_total_nonneg` | same schema |
| Triggers | none | none |
| Database users | `dbo` only (member of `db_owner`) | `dbo` only |
| Role in the project | shared demo/recovery database; `NEVER_WIPE_BY_TESTS` | disposable; the opt-in integration suite may wipe it |

**Identities: none exist for a live write.** Server logins found: the owner's Windows account (sysadmin), `dq_reader` (CONNECT SQL only, no user in either test database), `BUILTIN\Users`, and `sa` (disabled). There is no dedicated writer and no separate verifier. Real writing stays **NOT ENABLED** and no real write was attempted.

## Verified first demonstration scenario (`dataops_sim_test`, read-only inspection)

The earlier provisional candidate (`dataops_demo_test`, order 175, `status` paid to cancelled) is **withdrawn**: no existing detector looks at order status, so it would not resolve any reported issue.

`dataops_sim_test` carries the tagged synthetic scenario **SCN-02-DATA-QUALITY** (`scenario_activations.status = active`). The data-quality diagnostic rule `order_total_matches_line_items` reports exactly three orders:

| order_id | source_event_id | total_amount (now) | items_total | correction |
|---|---|---|---|---|
| 174 | SCN2-0001 | 650.92 | 640.92 | set `total_amount` to 640.92 |
| 175 | SCN2-0002 | 464.65 | 454.65 | set `total_amount` to 454.65 |
| 176 | SCN2-0003 | 1334.29 | 1324.29 | set `total_amount` to 1324.29 |

Table `dataops_sim_test.dbo.orders`, key `order_id`, single writable column `total_amount` (NUMERIC(12,2)). The correction is deterministic (the line-item sum) and genuinely resolves the rule for that order. Order 177 (future-dated) and orders 178 to 180 (duplicates, SCN-03) are NOT remediable by this workflow. Pick **one** order (for example 174) for the first demonstration.

**Restoration.** The workflow never reverses a correction (the planner only lowers an inflated total). Restoring the scenario is the owner-run `python -m scripts.scenario restore data-quality`, which DELETES the tagged rows by `scenario_id`; it is outside any writer scope and is run by the owner, not by the agent.

## Asymmetric grant signing and the separate writer executor

* `EXECUTION_GRANT_SIGNING_KEY_FILE` (Gateway worker only) holds a base64 32-byte Ed25519 seed. The worker signs grants (`Ed25519GrantSigner`). Without it the legacy HMAC signer is used for in-process test doubles only; the real writer requires the Ed25519 arrangement and reports `grant_public_key_not_configured` otherwise.
* The executor (`python -m app.writer.executor`) is launched by the worker (`GATEWAY_WRITER_EXECUTOR_COMMAND`, a JSON list, no shell) **under the writer Windows identity**. It receives the PUBLIC key only (`WRITER_GRANT_PUBLIC_KEY`), the typed plan and the sealed grant. It verifies signature, plan digest, expiry, template, allow-listed non-protected target and the SQL identity, then asks the worker to **redeem** the single-use grant before it writes. The executor never holds the approval key, the grant signing key, the ledger or any database password (integrated authentication only).
* The environment handed to the executor is a fixed allow-list (`app.writer.executor.CHILD_ENV_NAMES`). An executor that dies, times out or returns an untrusted result after redemption leaves the operation UNCERTAIN; before redemption nothing ran.
* **Residual limits (disclosed):** the worker still holds the approval key, the grant signing key and the ledger credentials; the executor module still imports Gateway code (it holds none of the secrets); isolation between worker and executor is only as strong as the OS accounts and ACLs the owner configures.

## Assistant integration (Detect, Explain, Preview, Submit, Approve, Execute, Verify, Audit)

`GET /incidents/{incident_id}/remediation-findings` (`operation:read`, read-only) derives structured findings deterministically from the stored `diagnose_data_quality` evidence and the server-side allow-list (refusing truncated or inconsistent evidence). The assistant's draft card carries the finding the person named (or the only one) through read-only calls; **Preview** and **Submit for approval** remain the human-triggered controls that call the existing remediation routes; approval, execution (worker plus executor), verification and audit are unchanged. The assistant cannot submit.

## DBA specification for `dataops_sim_test` ONLY (text only; none of this was run)

Names below are placeholders; the owner/DBA chooses the real accounts. Do not use sysadmin, `dataops_app`, `dq_reader`, an administrator or the API account.

1. **Writer identity**: a dedicated, non-administrative Windows account `<HOST>\<writer-account>` that runs only the executor process.
   * Server: login with `CONNECT SQL` only.
   * `dataops_sim_test`: one database user; `SELECT` on `dbo.orders(order_id, total_amount)` and `UPDATE` on `dbo.orders(total_amount)` (column-level). No INSERT, DELETE, table-level UPDATE, `db_owner`, DDL, impersonation, or access to any other database.
2. **Verifier identity**: a different dedicated Windows account `<HOST>\<verifier-account>` that runs only the verifier child.
   * `dataops_sim_test`: one database user; `SELECT` on `dbo.orders` only. No write rights.
3. **Executor launcher**: `GATEWAY_WRITER_EXECUTOR_COMMAND` runs `python -m app.writer.executor` as the writer account (for example a task or service configured by the owner). The executor account needs read access to the repository, the Python environment, and nothing else (no key files).
4. **Verifier launcher**: `GATEWAY_VERIFIER_COMMAND` runs `python -m app.writer.sqlserver verify` as the verifier account.
5. **Worker**: runs as its own account and alone can read `EXECUTION_GRANT_SIGNING_KEY_FILE` (ACL restricted to the worker; the writer and verifier accounts must have no access).
6. **Configuration**: `WRITE_TARGET_ALLOWLIST=sim-test:dataops_sim_test.dbo.orders:order_id:total_amount`, `GATEWAY_SQL_SERVER` (local instance), `WRITER_IDENTITY`, `VERIFIER_IDENTITY`, the approval references, and finally `WRITER_ACTIVATION_APPROVAL` (only on explicit owner authorisation).

## Owner and DBA prerequisites (outstanding)

1. DBA: create the writer and verifier accounts and the grants above (none exist today).
2. Owner: generate the Ed25519 signing seed on the worker host, set its ACL, set `EXECUTION_GRANT_SIGNING_KEY_FILE`.
3. Owner: configure the executor and verifier launchers and the approval references (`WRITER_SQL_GRANTS_APPROVAL`, `WRITE_INFRASTRUCTURE_APPROVAL`, `VERIFIER_IDENTITY_APPROVAL`).
4. Owner: decide who may hold `operation:propose` and `approval:decide` (OD6-03/OD6-04).
5. Owner: agree the restoration step (`scripts.scenario restore data-quality`) before the demonstration.
6. Owner: give explicit written authorisation, then set `WRITER_ACTIVATION_APPROVAL`. Until then the system fails closed.

## UI submission

The assistant still cannot submit (unchanged and tested). A person can, from a draft card that carries a structured finding: **Preview the exact change** and **Submit for approval** call `POST /operations/remediation[/preview]` on the trusted backend through a separate narrow client (`dashboard/remediation_submit.py`, token `PLATFORM_REMEDIATION_TOKEN`, fails closed when unset). The backend plans, runs the Gateway and creates the pending approval, which appears in the existing Approvals section; the card shows only what the backend returns. In the shipped configuration no role holds `operation:propose`, so the backend answers 403 and the card says so. No producer of a structured finding exists for the demonstration database yet, so the buttons appear only when a draft carries one: this part is PARTIAL.
