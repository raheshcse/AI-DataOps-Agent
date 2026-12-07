# V2 implementation report

## Environment and commands
Python 3.10 (clean venv), super-semantics-vsl 0.4.0, vsl-langgraph 0.2.0, pytest-xdist for speed. Work was done on a scratch copy
synchronised from the project; the original was backed up first (`BACKUP_original_v0.2.0_20261206/`, SHA-256 verified).
Full run: `APP_ENV=test python -m pytest -q -p no:cacheprovider -n 8 -rs -W error::FutureWarning` ->
**1 failed, 2307 passed, 53 skipped, 9 warnings**. Not run on Windows or Python 3.12 here; run both before relying on this.

## Governance architecture
load_context -> guard_suspension -> guard_allowlist -> guard_prenode -> execute_action, each denial on its own key and routed by
`route_on_denial`. Every gate writes a standard gate-decision record; the effect runs only after all allow; one `ACTION` record
follows it; `enforcement()` then proves, from record order, that the decision preceded the action.

## Ledger enforcement evidence
`test_governance_enforcement.py` (13) and `test_governance_gate_ordering.py` (7): `BEFORE_ACTION` on success; no action record on
any denial or block; duplicate resume, uncertain and verification-failed handled; failed action-record write not retried;
`AFTER_ACTION` detected and failing `audit_cli`; old ledgers give `NOT_OBSERVED`. A mutation test confirmed a missing action
record is caught.

## Safety controls preserved
All listed in CHANGELOG_V2.md. `dq_reader` was not given any new permission; no recovery ran against any real database.

## Change-area decisions
- Specification / rules versioning (CH-06): not adopted; the app already versions its risk and evidence policies.
- Lifecycle (CH-07): vocabulary unchanged; new test proves each outcome stays distinguishable and only a verified execution is `Succeeded`.
- Identity / cluster (CH-08): unchanged in Core since 0.2.0; not used here.
- Fallback (CH-03/04): adapter never retries; app declares no Fallback; tested.

## Not verified / remaining
- immudb: NOT VERIFIED (no server). Only construction and credential handling are tested.
- SQL Server integration and Docker build: not run.
- X-verba-CLI: not run.
- The simulation-catalogue snapshot test remains a known baseline failure.
- A hash chain is tamper-evident, not immutable; truncation or replacement with an older consistent chain is undetected.
- Not production-ready.

## Migration notes
`pip install -r requirements.txt` in a fresh venv. Existing ledgers keep working unchanged; new entries gain `ACTION` records.
Older Core versions are refused at startup.
