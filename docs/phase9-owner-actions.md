# Phase 9: owner action checklist

Everything below needs a decision or privileges that the automated work does not have and must not take. Do the steps in order and stop at
the first one that does not verify. Nothing here has been run by the assistant. Run commands from the repository root unless stated.

Fixed facts: your local SQL Server Express instance (written `localhost\YOUR_INSTANCE` below); the only business-data database is `dataops_ecommerce_demo`; ODBC Driver 18;
the reader is the Windows account `<MACHINE>\dq_reader` (Windows authentication, no password anywhere in this project).

## A. Offline verification (any machine, no SQL Server)
1. `python -m pytest -q` on Python 3.10 and again on 3.12 (see docs/testing-and-verification.md). Skipped tests are opt-in suites; they are not passes.
2. Guard files unchanged (compare with the values in the Phase 9 report): `app/ecommerce/guard.py`, `app/ecommerce/target.py`, `app/db/readonly_preflight.py`.
3. `python -m app.assistant_gov.registry_proposal` prints the proposal; compare its production digest with `APPROVED_REGISTRY_DIGEST`.

## B. Database permissions (administrator; PRIVILEGED; nothing applied so far)
1. Create the Windows account `<MACHINE>\dq_reader` (a normal, non-admin local user).
2. Generate and READ the T-SQL: `python -m scripts.db_grants --machine <MACHINE> > dq_reader.sql` (prints text, connects to nothing).
   It creates the login and a user in `dataops_ecommerce_demo` only and grants SELECT on the nine `ecom_*` tables. Check that it contains no
   `dataops_sim`, no `db_owner`, no INSERT/UPDATE/DELETE/EXECUTE/ALTER.
3. Apply it as an administrator in SSMS or `sqlcmd -S localhost\YOUR_INSTANCE -E -i dq_reader.sql`.
4. Optional, after reading `scripts/sql/ecommerce_index_recommendations.sql` (every line is a comment): the DBA applies chosen indexes. Measure
   one at a time; no SQL Server plan or timing exists yet.

## C. Service deployment (administrator for ACLs; PRIVILEGED steps marked)
1. `python scripts/build_ecommerce_service_release.py --out <NEW folder outside the checkout>`.
2. Create a dedicated Python environment for the service outside the checkout; install the wheel and `requirements-service.txt`.
3. `python scripts/ecommerce_service_pki.py --out-dir <NEW folder>`; keep the printed pins.
4. PRIVILEGED, dry run first: `.\scripts\windows\Set-EcommerceServiceAcls.ps1 -PkiDir ... -ReleaseDir ... -ServiceAccount '<MACHINE>\dq_reader' -ApiAccount '<MACHINE>\<you>' -CheckoutRoot <checkout> [-ServicePythonDir <env>]`; review the `DRY :` lines (they are exactly the commands `-Apply` runs); repeat with `-Apply` elevated. The script denies `dq_reader` the WHOLE checkout, gives every key file its own protected ACL, and makes the release read/execute only (no deny entry: a write-deny includes SYNCHRONIZE and blocks reading; see docs/phase9-acceptance.md "Release ACL: allow-only"). To correct only the release on a machine where the other ACLs are already right, use `-ReleaseOnly` (dry run first). It refuses a checkout path that is not the real checkout, a PKI/release/Python folder inside the checkout, and stops after applying if any checkout descendant has inheritance off or its own explicit allow entry.
5. Pins: `python scripts/ecommerce_cert_pin.py <PKI>\api-client-cert.pem` prints the SHA-256 of the certificate's DER (the same algorithm the service uses); put it in `client_cert_pin`. The API trusts the service certificate by file (it is the only trust anchor), so there is no service-certificate pin to configure. Copy `config/ecommerce_service.conf.example` next to the service (outside the checkout, readable by `dq_reader`), point every `*_file` key at the rotated PKI folder, set `registry_digest_pin` to the approved production digest, set `db_server=localhost\YOUR_INSTANCE`. After a rotation, re-pin and restart; stale pins make the service refuse to start.
6. Start as the reader: `.\scripts\windows\Start-EcommerceService.ps1 -ServiceAccount '<MACHINE>\dq_reader' -ServicePython ... -ConfigFile ...` (prints; add `-Run`; `runas` asks for the password in its own prompt).
7. Windows ACL acceptance, run once as each account from a non-elevated console: as `dq_reader` set `P93_WINDOWS_ACL_ACCEPTANCE=1`, `P93_ACL_ROLE=service`, `P93_CHECKOUT_ROOT`, `P93_API_PKI_DIR`, `P93_RELEASE_DIR`, then `python -m pytest tests/test_p93_windows_acl.py -q`; as the API account the same with `P93_ACL_ROLE=api`.

## D. Live read-only verification (from a console running AS dq_reader, not elevated)
See docs/phase9-acceptance.md first: after the whole-checkout deny, `Test-EcommerceLiveReadiness.ps1` cannot run as `dq_reader` from the checkout. The consolidated, read-only checker is `scripts\windows\Test-Phase9Acceptance.ps1`.
1. `.\scripts\windows\Test-EcommerceLiveReadiness.ps1 -CheckoutRoot <checkout> -Python <python.exe>` (prints the three steps), then again with `-Run`.
   Expected: identity verified as `<MACHINE>\dq_reader`, no impersonation, `writable_table_count` 0, `dataops_sim_accessible` 0, and the
   eight tools complete. Any other outcome is NOT verified; do not retry as another account.
2. Keep `ecommerce_live_validation.json`; it holds counts, rule ids and durations only.
3. Failure meanings are in `app/services/ecommerce_messages.py` (the same text the API shows): certificate mismatch, identity refusal,
   database unavailable, guard refusal, timeout, busy, invalid reply.

## E. Governance decisions (OWNER ONLY; see docs/phase9-registry-proposal.md)
1. Approve and apply the registry change and re-pin the digest in the API and in the service config.
2. Decide on `REVIEWED_EXCEPTIONS`.
3. Ratify EV-A01..EV-A06 and set `ASSISTANT_EVENT_CODES_RATIFIED=1` in the API process only.
4. Set `ECOMMERCE_SERVICE_ENABLED=1` and the API's client certificate settings; without them the routes answer 503.

## F. Consolidated acceptance
Follow docs/phase9-acceptance.md (fifteen items, five distinct statuses). Nothing may be called ready for production until every item is verified live.

## G. Not requested and not done
No OpenAI key, no `.env` change, no Azure resource, no change to `dataops_sim*`, no synthetic data in `dataops_ecommerce_demo`, no Class B/D
enablement, no Phase 10.
