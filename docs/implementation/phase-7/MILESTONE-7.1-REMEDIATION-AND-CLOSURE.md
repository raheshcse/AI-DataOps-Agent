# Milestone 7.1 — Remediation and closure report

**Project:** VSL-Governed DataOps Platform · **Phase:** 7 · **Milestone:** 7.1 · **Date:** 2026-12-06, updated 2026-12-07 (CF7-04 option A implemented, §13)

**Recommendation: NOT READY TO CLOSE.** Everything that can be done and proven from the Linux test environment is done
and proven, including CF7-04 option A (approved by the owner and implemented on 2026-12-07, §13). Two items remain open,
both on Windows: the SQLite recovery (Workstream A steps 7 and 8) and the Windows test runs (Workstream D). Ready-to-run
scripts are provided. Milestone 7.2 has not started.

## 1. Executive summary

| Workstream | Status |
|---|---|
| A. Protect and recover the real SQLite database | Inspected, backed up, backup verified, recovery proven on a copy. **Windows recovery not yet run** (needs the owner, §2.5) |
| B. Isolate the problematic test | **Done.** Test fixed with the existing project convention, regression test added, real `data/` proven untouched by the whole suite |
| C. CF7-04 deletion triggers | **Option A approved by the owner and implemented** (migration 3 and the narrowed static test, §13) |
| D. Windows tests | **Not run.** The test environment is a Linux VM, which cannot run the Windows interpreter. Script provided (§5) |
| E. Final code and migration review | Done. No v2 adoption by recovery, no route, permission, allow-list, write or configuration change |

## 2. SQLite backup and recovery evidence

### 2.1 State before any action (read-only inspection)

| File | Size | Modified (UTC) | SHA-256 |
|---|---|---|---|
| `data/operations.sqlite3` | 126976 | 2026-12-06 08:49:27 | `5b5a46c6b13fa1bbcc60650ef95e0534f4c515eecd52bc8ec951611391931f8d` |
| `data/operations.sqlite3-journal` | 16928 | 2026-12-06 08:43:36 | `7fba53cf81bc29e77745bc72600ac024f59e09f9ac9b19b09fa83fab23c789d2` |
| `data/approvals.sqlite3` | 36864 | 2026-12-06 01:12:38 | unchanged by Milestone 7.1 work |
| `data/governance_ledger.jsonl` | 0 | 2026-12-05 23:03:58 | empty file |

The rollback journal still exists. The MD5 values equal those recorded in the Milestone 7.1 report, so nothing changed in
between.

### 2.2 Backup

Location (outside the repository, in the outer project folder):
`_milestone71_backups/data-backup-2026-12-06-before-sqlite-recovery/` with `SHA256SUMS.txt`. All four files copied with
their timestamps and verified by SHA-256 (`OK` for every file).

### 2.3 Recovery proven on a copy of the backup (Linux, SQLite 3.37.2)

| Check | Result |
|---|---|
| `PRAGMA integrity_check` | ok |
| Schema version | 1 (migration 2 **not** applied) |
| Tables | `incidents`, `investigations`, `recoveries`, `schema_migrations`, `sqlite_sequence`, `ticket_associations`, `ticket_events` |
| Incidents | 1 (`inc-86a18f46b90245aebaa2`, investigated) |
| Investigations | 2 (both completed) |
| Journal after recovery | cleared |
| Recovered file SHA-256 | identical to the current main file: the interrupted write never changed the main file; the journal is a leftover holding the original pages |

### 2.4 Why the real file was not recovered here

The brief requires recovery in the normal Windows SQLite environment. Writes through the Linux-to-Windows folder mount
were the cause of the incident, so the real file was not opened from here.

### 2.5 Windows recovery (owner action, ready to run)

`_milestone71_windows_checks/step1_recover_and_verify.py` (standard library only, run with the project's `.venv-v2`):
verifies the backup and that the live files still equal it (else STOP), opens the database once so SQLite performs its
own recovery, and checks integrity, schema version, tables, incident and investigation ids, a version-independent row
fingerprint (`59691d5e…ca2e2`), that migration 2 is not applied and that the journal is cleared. It does not start the
application, edit, repair or delete anything. Dry-run on a replica: `RECOVERED_AND_VERIFIED`; a second run stops, as
designed. **Status: not yet run on Windows.**

## 3. Test isolation change (Workstream B)

**Cause.** `tests/conftest.py` clears `DATABASE_URL`, `APPROVAL_STORE_PATH` and `GOVERNANCE_LEDGER_PATH`. `app.main` is a
module-global app whose `/api/v1` services are built lazily and cached; the 401 request builds them (services are resolved
before authentication), so the real defaults under `data/` were used.

**Change (minimal, existing convention).** `tests/test_phase9_deployment.py` already isolates the global app with
`reset_main_services(app)` and temporary store paths. The same convention was applied to `tests/test_phase11_openapi.py`
only, as an autouse fixture local to that module. `tests/conftest.py`, production defaults and the original assertions are
unchanged.

**Regression test added.** `test_the_api_in_this_module_never_selects_the_repository_database`: builds the services the
same way, asserts the database used is the temporary one and not `DEFAULT_OPS_DB`, and that the real file's size and
modification time are unchanged.

**Result.** All 3 tests in the module pass on the mounted repository; the real files' checksums are unchanged.

## 4. CF7-04: protective deletion triggers (Workstream C)

Evidence from a temporary database:

| Attempt | Option B (current) | Option A (prototype triggers) |
|---|---|---|
| Delete an operation through the store's connection (foreign keys on) | Refused (foreign key) | Refused |
| Delete an operation through a plain SQLite connection (foreign keys off by default) | **Deleted** | Refused |
| Delete the history rows, then the operation, through the store's connection | **Deleted** | Refused |
| Delete a transition rule | **Deleted** | Refused |

Option B protects only one path. Foreign-key enforcement is a per-connection setting (`PRAGMA foreign_keys`), off by
default in SQLite. Neither option resists someone who can edit the file or drop triggers: SQLite has no access control.

**Recommendation: option A**, as Phase 6 document 4 §7 specified. It needs two changes, which require your approval:

1. **Static test, narrowed exactly:** in `tests/test_api_persistence.py::test_the_persistence_layer_cannot_reach_sql_server_or_destroy_data`,
   remove only complete protective triggers before the destructive-word search:
   `PROTECTIVE = re.compile(r"CREATE TRIGGER \w+ BEFORE DELETE ON \w+\s+BEGIN SELECT RAISE\(ABORT, '[a-z_]+'\); END;?", re.I)`
   and search `PROTECTIVE.sub("", value)` instead of `value`. Every `DELETE`, `DROP`, `ALTER` or `TRUNCATE` statement,
   and any trigger whose body does more than `RAISE(ABORT, ...)`, is still refused.
2. **Migration 3** (append-only, migration 2 is not edited): three triggers refusing deletion from `operations`,
   `operation_events` and `operation_allowed_transitions`, with new tests proving the table above.

**Owner decision status: option A approved (2026-12-07) and implemented.** See §13.

## 5. Windows test execution (Workstream D)

**Not executed.** Reasons, stated plainly:

* The test environment available to this session is a Linux VM; it cannot run the Windows interpreter.
* The project's `.venv` contains only pip and setuptools (no project dependencies). The populated Windows environment is
  `.venv-v2` (Python 3.10.11, versions equal to `requirements.txt`), which `docs/database-explorer.md` documents.

Ready-to-run: `_milestone71_windows_checks/step2_run_windows_tests.ps1`. It refuses to run unless step 1 verified the
database, uses `.venv-v2`, installs nothing, and records commands, exit codes and output for: the three `test_db_setup.py`
tree-scan tests, the three new Milestone 7.1 files, `test_phase11_openapi.py`, the approval, recovery, governance,
idempotency, expiry and persistence suites, and the full suite. It also records whether `data/` changed during the runs.

## 6. Regression results (Linux environment, after the remediation)

| Run | Result |
|---|---|
| Full suite in 6 batches (96 files, 2026-12-06) | 2,469 passed, 9 skipped, 1 failed |
| Full suite in 6 batches (97 files, 2026-12-07, after CF7-04) | **2,497 passed, 9 skipped, 1 failed** (§13.5) |
| The failure | Pre-existing: `test_simulation_catalogue_intact.py::test_the_eleven_simulation_tools_are_unchanged` (missing `tests/data/sim_mcp_catalogue.json`) |
| Not run here | The 3 `test_db_setup.py` tree-scan tests (Windows) |
| Real `data/` files | Combined SHA-256 identical before and after every batch |

## 7. Migration and compatibility verification

* Migration 1 splits exactly as before (test). Migration 2: fresh, upgrade from version 1 with data, idempotent, failed
  migration rolls back (tests). An upgrade of a copy of the real version-1 database succeeded.
* Existing recovery: the two-action catalogue, `RecoveryWorkflow`, `RecoveryRunner` and v1 approvals are unchanged. No code
  in `app/` calls `create_request_v2`, `consume_v2` or the operation store.
* Starting the application applies migration 2 to `data/operations.sqlite3` and adds the `approval_bindings_v2` table to
  the approval store. A version-2 database cannot be opened by the previous code; keep the backup.

## 8. Security review

| Area | Finding |
|---|---|
| Separation of duties | Requester, instructing person, agent and service principals refused at decision; re-checked in `check()`, so at claim and both consume paths |
| Digest v2 | Exactly the 20 Phase 6 fields; closed schema; NFC; sorted set arrays; floats refused; `sha256(b"vsl.approval.digest.v2\n" + canonical JSON)` |
| Seal | HMAC-SHA256 with the existing key; key id derived from the key; unknown key id fails closed |
| Expiry and policy set | Expiry inside the binding, compared as datetimes; active policy set version and digest required at consumption |
| Single use | One conditional update re-asserting the v2 predicates; 8-thread race test, one winner. v1 `consume()` refuses v2 approvals |
| Residual (new finding) | In a v2 decision the v2 seal is written before the status update. A process crash between the two leaves the request un-approvable (fails closed; the request expires and must be re-created). To be addressed in Milestone 7.2 |
| Residual (known) | The policy-principal path does not seal v2 approvals (fails closed); LOW autonomy is Milestone 7.4 |
| Not changed | API routes and schemas, `auth.py` and HTTP permission tables, allow-lists (`WRITE_TARGET_ALLOWLIST` is not defined anywhere; `RECOVERY_TARGET_ALLOWLIST` still commented out), `.env`, SQL Server, Windows identities, immudb, dependencies |

## 9. Exact changed files

| File | Change | Milestone |
|---|---|---|
| `app/recovery/approvals.py` | Modified | 7.1 |
| `app/persistence/database.py` | Modified | 7.1 |
| `app/recovery/approval_integrity.py`, `app/operations/__init__.py`, `app/operations/states.py`, `app/operations/model.py`, `app/persistence/operations.py` | New | 7.1 |
| `tests/test_p7_approval_separation.py`, `tests/test_p7_digest_v2.py`, `tests/test_p7_operation_record.py` | New | 7.1 |
| `tests/test_phase11_openapi.py` | Modified: isolation fixture and one regression test; original assertions unchanged | Remediation |
| `app/persistence/database.py` | Modified again: migration 3 appended; a code comment above migration 2 updated. Migration 1, migration 2 and the splitter byte-identical | CF7-04 |
| `tests/test_api_persistence.py` | Modified: the narrow protective-trigger exception inside one test function | CF7-04 |
| `tests/test_p7_operation_record.py` | Modified: three version expectations 2 to 3, one docstring | CF7-04 |
| `tests/test_p7_migration3_protective_triggers.py` | New (28 tests) | CF7-04 |
| `docs/architecture/implementation/phase-7/*.md` | New | 7.1 |
| This report | New | Remediation |
| `data/operations.sqlite3-journal` | Left by the earlier incident; untouched since | — |

Outside the repository: the `data/` backup, the original `tests/test_phase11_openapi.py`
(`_milestone71_backups/source-before-remediation/`), and the Windows scripts (`_milestone71_windows_checks/`).
Nothing was deleted, committed or pushed.

## 10. Remaining blockers and risks

1. Windows recovery of `data/operations.sqlite3` (owner, §2.5).
2. Windows test runs (owner, §5).
3. Do not start the application before step 1; afterwards it will apply migration 2 by design.
4. The `.venv` versus `.venv-v2` difference should be documented or resolved by the owner.
5. Observation (pre-existing, not changed): the persistence static test scans only strings that begin with a recognised SQL
   verb, and `TRUNCATE` is not in its verb list, so a string beginning with `TRUNCATE` is not scanned. SQLite has no
   TRUNCATE statement, so such a string would fail at run time. Adding it to the verb list is outside the CF7-04 scope
   and needs an owner decision.

## 11. Acceptance criteria

| # | Criterion | Status |
|---|---|---|
| 1 | Requester and instructing-person separation server-side | Met |
| 2 | Digest v2 matches Phase 6 | Met |
| 3 | Modified or expired operations rejected | Met |
| 4 | Replay prevented | Met |
| 5 | Existing recovery compatibility | Met |
| 6 | Operation record per the approved persistence design | **Met**: deletion triggers added by migration 3 (CF7-04 option A) |
| 7 | Migrations tested | Met |
| 8 | Focused tests pass | Met on Linux; **Windows run pending** |
| 9 | Relevant regression tests pass | **Partly Met**: all pass on Linux except the pre-existing failure; Windows runs pending |
| 10 | No tests or fixtures weakened | Met (one test file strengthened with isolation) |
| 11 | No unauthorised database, identity, permission or runtime change | **Partly Met**: the earlier incident's journal remains until the Windows recovery |
| 12 | Changed files documented | Met |
| 13 | Blockers reported | Met |

## 12. Recommendation

**NOT READY TO CLOSE.** CF7-04 is resolved. Close Milestone 7.1 after: step 1 reports `RECOVERED_AND_VERIFIED`, and
step 2's results are reviewed (expected: only the pre-existing catalogue failure).

## 13. CF7-04 option A — implementation (2026-12-07)

### 13.1 Migration 3

Appended to `MIGRATIONS` in `app/persistence/database.py` as `(3, _MIGRATION_3)`. Additive: no table, column, index,
row or earlier migration changes; migrations 1 and 2 and the splitter were proven byte-identical to before. It runs under
the existing runner: one `BEGIN IMMEDIATE` transaction, recorded in `schema_migrations`, skipped once applied, rolled back
on any error. Plain `CREATE TRIGGER` (no `IF NOT EXISTS`, which the approved static pattern does not accept): idempotence
comes from the migration version, as for every other migration.

### 13.2 Exact trigger definitions

```sql
CREATE TRIGGER trg_operations_no_delete BEFORE DELETE ON operations
BEGIN SELECT RAISE(ABORT, 'operations_are_not_deleted'); END;

CREATE TRIGGER trg_operation_events_no_delete BEFORE DELETE ON operation_events
BEGIN SELECT RAISE(ABORT, 'operation_events_are_append_only'); END;

CREATE TRIGGER trg_transitions_no_delete BEFORE DELETE ON operation_allowed_transitions
BEGIN SELECT RAISE(ABORT, 'transition_table_is_fixed'); END;
```

Protected tables: `operations`, `operation_events`, `operation_allowed_transitions`.

### 13.3 Static test adjustment

Only `tests/test_api_persistence.py::test_the_persistence_layer_cannot_reach_sql_server_or_destroy_data` changed, in
three places: the docstring, a local `PROTECTIVE` pattern (exactly as approved), and the assertion, which now scans
`PROTECTIVE.sub("", node.value)`. The `destructive` and `verb` patterns and every other assertion are unchanged. Applied
to the real `_MIGRATION_3`, the pattern removes it completely (nothing left to scan).

### 13.4 New tests (`tests/test_p7_migration3_protective_triggers.py`, 28 tests, all pass)

| Required proof | Test |
|---|---|
| Each protected table refuses deletion | `test_each_protected_table_refuses_deletion` (3 tables x 2 connection types), `test_migration_3_defines_exactly_the_three_protective_triggers` |
| Refused through the OperationsStore connection | same, `store` case; `test_store_connection_has_foreign_keys_on_and_is_still_refused` |
| Refused through a plain connection with foreign keys off | same, `plain_foreign_keys_off` case (asserts `PRAGMA foreign_keys` is 0) |
| History before parent refused | `test_deleting_history_before_its_operation_is_refused` (both connection types) |
| Transition rules refused | `test_deleting_transition_rules_is_refused_one_or_all` |
| Fresh database | `test_migration_3_applies_to_a_fresh_database` |
| Upgrade from version 2 with data | `test_migration_3_upgrades_a_version_2_database_and_keeps_its_data` |
| Re-running migrations | `test_rerunning_migrations_creates_no_duplicates_and_keeps_the_schema_intact` (schema identical, integrity ok, versions 1, 2, 3) |
| Failure rolls back | `test_a_failing_migration_3_rolls_back_completely` (a name clash on the third trigger; version stays 2, the first two triggers do not remain) |
| Static test still rejects destructive SQL | `test_the_static_test_still_rejects_destructive_sql` (12 cases: DELETE, DROP, ALTER, mixed statements, triggers with other bodies, a protective trigger followed by a DELETE, `RAISE(IGNORE)`, TRUNCATE inside SQL) |
| Complete protective trigger accepted | `test_the_static_test_accepts_the_real_package_and_the_complete_protective_trigger` |

The static-test cases run the real test function against a temporary `app/persistence` package (its `ROOT` is
monkeypatched), so the logic tested is the logic in the repository, not a copy.

### 13.5 Commands and results (Linux, Python 3.10.12, `PYTHONDONTWRITEBYTECODE=1`)

| Command | Result |
|---|---|
| `python -m pytest -q -p no:cacheprovider -rfEs tests/test_p7_migration3_protective_triggers.py tests/test_p7_operation_record.py tests/test_api_persistence.py tests/test_db_layer.py` | 143 passed |
| Full suite, 6 batches of `tests/test_*.py` (97 files) excluding `tests/test_db_setup.py`, same flags | 781 + 679 (1 skipped) + 449 + 193 + 212 + 156 passed, 8 + 1 skipped, 1 failed |
| `python -m pytest -q -p no:cacheprovider tests/test_db_setup.py -k "not personal_names and not machine_or_user and not gitignore"` | 27 passed, 3 deselected (Windows) |
| **Total** | **2,497 passed, 9 skipped, 1 failed, 3 not run** |

Failure: pre-existing `test_simulation_catalogue_intact.py::test_the_eleven_simulation_tools_are_unchanged` (missing
snapshot file). Skips: 8 need a Git work tree; 1 needs owner approval for a real OpenAI call. During development one new
test case (a bare `TRUNCATE`-led string) failed; investigation against the untouched original test showed the original
never scanned such strings (§10 item 5). The case was corrected to the form the static test covers; the static test was
not widened beyond the approved scope.

### 13.6 Files changed in this step

`app/persistence/database.py`, `tests/test_api_persistence.py`, `tests/test_p7_operation_record.py` (modified);
`tests/test_p7_migration3_protective_triggers.py` (new); this report (updated). Backups of the three modified files and
this report before the change: `_milestone71_backups/source-before-cf7-04/` (outer project folder, with SHA256SUMS.txt).
Outside the repository, the Windows test script now also runs the new test file.

### 13.7 Real application databases

Not opened and not modified. Every test used temporary databases. The combined SHA-256 of all files in `data/` was
identical before and after every test batch, and `data/operations.sqlite3` and its journal keep their 2026-12-06
timestamps and checksums (`5b5a46c6…`, `7fba53cf…`). When the application next starts it will apply migrations 2 and 3
together, after the Windows recovery.

### 13.8 Remaining Windows requirements

1. Step 1: `_milestone71_windows_checks/step1_recover_and_verify.py` must report `RECOVERED_AND_VERIFIED`.
2. Step 2: `_milestone71_windows_checks/step2_run_windows_tests.ps1` results reviewed: the three `test_db_setup.py`
   tree scans, the four Milestone 7.1 test files, the isolated openapi test, the regression suites and the full suite.

### 13.9 Updated acceptance status

Criteria 1 to 7, 10, 12 and 13: Met. Criterion 6 moved from Partly Met to Met. Criterion 8: Met on Linux, Windows run
pending. Criterion 9: Partly Met (Windows runs pending). Criterion 11: Partly Met (the earlier incident's journal remains
until the Windows recovery).

### 13.10 Closure

**NOT READY TO CLOSE** until the two Windows steps are completed and reviewed.

