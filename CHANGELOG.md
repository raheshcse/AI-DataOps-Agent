# Changelog

All notable changes to the VSL-Governed AI DataOps Agent. Versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased] - V2 upgrade

See [CHANGELOG_V2.md](CHANGELOG_V2.md) for the full list.

## [0.2.0] - 2026-11-04

Aligns the agent's governance records with vsl-core 0.2.0. What the agent may do is unchanged: the same gates, allow-list,
approvals, risk policy, target guard and recovery actions decide every outcome exactly as before.

Based on the original agent,
[rahesh-supersemantics/VSL-Governed-AI-DataOps-Agent](https://github.com/rahesh-supersemantics/VSL-Governed-AI-DataOps-Agent)
at [`3d073e9`](https://github.com/rahesh-supersemantics/VSL-Governed-AI-DataOps-Agent/commit/3d073e9).

### Added
- **Standard gate-decision records.** Every check of the two invariants (`no_execution_while_suspended`,
  `action_within_allowlist`) and the PreNode (`verified_report_and_approval`) is written with vsl-core's
  `VerbaLedger.write_gate_decision`. Each record carries:
  - `primitive_name`, `allowed`, `rules_version` and `drift_detected`;
  - for the PreNode only, also `gamma_hat`, `robust_gamma`, `gamma_threshold` and `required_gamma_hat`.

  Records link by `caused_by` in gate order: the caller's cause, then suspension, then allow-list, then PreNode, then
  `authorised`. New `GovernanceRecorder.gate_decision()` (`app/governance/ledger.py`).
- **`gamma_basis: "binary_preconditions"`** on the PreNode's record (`policy.GAMMA_BASIS`), so the 2.0 / 0.0 encoding is never read
  as a measured Gamma. New `policy.preconditions_estimate()`, which the PreNode's monitor and its record share.
- **`LEDGER_BACKEND`** (`jsonl` default, or `immudb`). The `immudb` option keeps the same local JSONL file and replicates each
  entry to immudb with verified writes (vsl-core's `ImmuDBLedgerStore`), configured with the `IMMUDB_*` variables.
  - New `ledger_backend()` and `local_ledger_path()` in `app/governance/ledger.py`.
  - `open_ledger()` takes an `env` mapping; the API container and `scripts/approvals.py` pass theirs.
- **vsl-core version guard.** `GovernanceRecorder` raises `GovernanceConfigError` on a vsl-core without `write_gate_decision`
  (older than 0.2.0), so no protected action can run. CI step "VSL Core 0.2.0 or later" checks the installed Core.
- `LICENSE`: MIT. The README's "Contributing and license" section now points to it.
- `tests/test_governance_ledger_backend.py`: the default store, the allowed backends, immudb store selection (no server needed)
  and the version guard.
- `CHANGELOG.md` (this file) and the "Version 0.2.0" section of the README.

### Changed
- **Denial chains** now start with the denied gate's record (drift), as vsl-core's `audit()` requires:
  - PreNode denial: `MONITOR(gate) -> PRE_NODE -> VERIFICATION(SUFFICIENT)`. Only the first record changed, which now also
    carries the gate fields.
  - Allow-list violation: `MONITOR(gate) -> PRE_NODE(suspended) -> VERIFICATION(INSUFFICIENT) -> TERMINAL`. In 0.1.0 it was
    `MONITOR -> VERIFICATION -> TERMINAL`.
  - Refusal while suspended: `MONITOR(gate) -> PRE_NODE(refused_suspended) -> VERIFICATION(SUFFICIENT)`. In 0.1.0 it was one `MONITOR`.
- **The `authorised` record** is now `caused_by` the PreNode's gate record. In 0.1.0 it was `caused_by` the approval or proposal
  record; that record is now the cause of the first gate record.
- **Ledger Explorer:** `rule_id` falls back to the record's `primitive_name`, so gate-decision records show their gate.
- **Ledger Explorer API:** returns `503 ledger_unavailable` if the store has no local file.
- **Tests:** updated for the new record shapes and counts:
  - `test_governance_workflow.py`, `test_recovery_workflow.py`, `test_recovery_e2e.py`, `test_recovery_ledger_audit.py`,
    `test_governance_demo.py`, `test_governance_ledger.py`, `test_phase10_ledger_api.py` and `test_phase10_explorer.py`.
  - The ledger-failure tests now fail each pre-execution write in turn (3 gate records, the authorisation, the attempt), not just two.
  - `tests/conftest.py` also clears `LEDGER_BACKEND` and the immudb credentials.
- **Docs:**
  - `docs/vsl-governance.md`: new "Gate-decision records" section; updated "Meanings", "Ledger", the Core-drift note and the
    limitations.
  - `.env.example` and the README configuration table list `LEDGER_BACKEND` and `IMMUDB_*`.

### Removed
- `tests/leftover_repro_tmp.txt` (an empty stray file).
- `phase3-diagnostics-review.txt` (a local diagnostics note with machine-specific connection details), and its `.dockerignore` line.

### Fixed
- The README clone URL pointed at `AI-DataOps-Agent`, a name that no longer exists. It now points at this repository,
  `supersemantics/VSL-Governed-DataOps-Agent-v0.2.0`.

### Compatibility
- Ledgers written by 0.1.0 stay valid and keep verifying; new decisions add gate-decision records, so a mixed ledger has both shapes.
- Code or tooling that counted entries per decision, or expected the 0.1.0 denial chains, must allow for the new records.
- Needs vsl-core 0.2.0 or later (last verified with `cb2f2d0`). The adapter pin, `vsl-langgraph@72379e9`, is unchanged: its source
  is the same on the adapter's current `main`.

### Verification
On Windows with Python 3.12 and vsl-core `cb2f2d0`:

| Version | Passed | Skipped | Failed |
|---|---|---|---|
| 0.2.0 | 2268 | 45 | 1 |
| 0.1.0 (`3d073e9`) | 2261 | 45 | 1 |

The one failure is the same in both: `test_the_eleven_simulation_tools_are_unchanged` reads `tests/data/sim_mcp_catalogue.json`,
which is not in the repository.

### Not changed in this version
- **The PreNode's Gamma is still a binary encoding.** A measured Gamma, built from evidence strength against what the action
  requires, is a design decision for a later version.
- **Each decision still reads and verifies the whole ledger.** That cost grows with the ledger.

## [0.1.0]

The original agent at
[`3d073e9`](https://github.com/rahesh-supersemantics/VSL-Governed-AI-DataOps-Agent/commit/3d073e9): read-only investigation,
VSL gates (two invariants, one PreNode), approvals, risk policy, target guard, idempotent execution claim, independent verification,
hash-chained JSONL ledger, and the Operations Dashboard and VerbaLedger Explorer. See that repository's history for its phases.
