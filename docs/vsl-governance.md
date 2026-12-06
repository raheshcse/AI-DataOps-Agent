# Phase 6: VSL governance

Status: implemented, **awaiting review**. Verified on Linux (Python 3.10.12 and 3.12.14) only; the Windows 3.10.11
`.venv` run is yours to do (checklist at the end).

## What VSL adds beyond prompts
A prompt asks a model to behave. VSL (Super Semantics' *Verified, Evidence-based, Rules-Bound Authority* layer) puts
**code outside the model** in front of a protected action: a gate must complete *before* the side effect, a violation
ends in a terminal state that only a named human can clear, and every decision is written to a hash-chained ledger
that can be audited afterwards. Nothing here reads model confidence as permission.

## Package selection and pins
Python + LangGraph `StateGraph` means the **VSL-Langgraph** adapter only. The LangChain, MAF and JS adapters are not used.
Both packages come from PyPI at exact versions (`requirements.txt`; no floating or git pins):

```
super-semantics-vsl==0.4.0    # import name vsl_core
vsl-langgraph==0.2.0          # requires super-semantics-vsl>=0.4,<0.5
```

Do not `pip install vsl-core` (an unrelated stub). Core is pinned next to the adapter on purpose, so the pair is explicit and
reproducible. The app refuses to start on a Core without the 0.4.0 features it relies on (`write_gate_decision`,
`write_action`, `enforcement`, `enforcement_by_decision`): `GovernanceRecorder` raises `GovernanceConfigError`, so no protected
action can run. `python -m app.governance.audit_cli` prints the installed VSL versions and commits.

**Construct changes in Core 0.4.0.** `assurance_basis` on `PreNode`/`Invariant`/`TerminalState` is deprecated, ignored (FutureWarning)
and removed in Core 1.0; the agent no longer passes it. Constructs make no assurance claim; enforcement is computed from the ledger.

## Ledger-derived enforcement (V2)
After the recovery side effect has returned or raised, the runner writes one `ACTION` record
(`VerbaLedger.write_action`, `GovernanceRecorder.action`) linked by `caused_by` to the `recovery_attempt` entry and carrying the
decision id. `VerbaLedger.enforcement(decision_id)` then reports, from record order alone:

| Result | Meaning |
|---|---|
| `BEFORE_ACTION` | the gate decision was recorded before the action: the expected state |
| `AFTER_ACTION` | the decision was recorded after the action: a violation; `audit_cli` exits 1 |
| `NOT_OBSERVED` | no action record (denied, blocked, or an old ledger); not a violation |

Denied and blocked paths write no action record. A failed action-record write is never retried and never re-runs the effect:
a verified effect with a missing record ends as `succeeded_unrecorded`, an uncertain or unverified one keeps its outcome and
gains the reason `action_record_failed`. Historical ledgers are never rewritten: older entries are read as before.
All use of Core's private entry-hash helper is isolated in `app/governance/vsl_compat.py` and covered by contract tests.

Evidence: `tests/test_governance_enforcement.py`, `tests/test_governance_vsl_contract.py` (with a 20-entry Core 0.2.0 ledger
fixture), `tests/test_governance_gate_ordering.py`.

## Roles
| Part | Role |
|---|---|
| `app/governance/policy.py` | Declares the PreNode, two Invariants and the TerminalState. Imports `vsl_core` only. |
| `app/governance/gates.py` | Compiles them with `LangGraphAdapter`; one denial key per gate. Imported only by `workflow.py`. |
| `app/governance/workflow.py` | The governed LangGraph workflow and the `GovernedActionService` entry point. |
| `app/governance/ledger.py` | The ledger store (`LEDGER_BACKEND`: local JSONL, or JSONL plus immudb replication), the standard gate-decision records, suspension state rehydrated from the ledger, and the human re-enablement primitive. |
| `app/governance/actions.py` | The protected-action boundary: a **no-op stub** (no DB, file or network). |
| `app/governance/audit_cli.py` | Read-only integrity + semantic audit; non-zero exit on failure. |

## Where governance sits
```
investigation (Phase 5, read-only MCP tools, NOT gated)  ->  report
                                                              |  proposal_from_report(report, action, approval)
load_context -> guard_suspension -> guard_allowlist -> guard_prenode -> execute_action (stub) -> END
                   | denied           | denied            | denied
             record_refusal     record_terminal    route_to_human_review
```
`execute_action` has exactly one incoming edge (from the PreNode gate's approved branch), refuses to run without an
authorisation ledger entry, and the authorisation is written **before** it runs. The investigation graph, the eight MCP tools and
Phase 1-5 behaviour are unchanged.

## Governed now vs. later
* **Now:** a proposed protected action (`rerun_validation_dry_run`, `restart_stage_dry_run`) reaching a no-op stub.
* **Not governed:** reading/diagnosing (harmless), anything the model says. There is **no real recovery action yet**.
* **Phase 7 (now implemented, see [phase7-human-approval-recovery.md](phase7-human-approval-recovery.md)):** authenticated approvals, two allowlisted recovery actions on the simulation behind these same gates, and an authenticated `re_enable` service (not reachable from any graph). Still open: an operator UI and a production identity provider.

## Gate-decision records
Every gate check is written with vsl-core's standard gate-decision record (`VerbaLedger.write_gate_decision`, Core 0.2.0+):
a `MONITOR` entry carrying `primitive_name` (the gate's declared name), `allowed`, `rules_version` and `drift_detected = not allowed`.
The PreNode's record also carries `gamma_hat`, `robust_gamma`, `gamma_threshold`, `required_gamma_hat` and `gamma_basis:
"binary_preconditions"` (see Assurance and Gamma). Each record links by `caused_by` to the one before, so an approved decision reads
`no_execution_while_suspended -> action_within_allowlist -> verified_report_and_approval -> authorised -> executed`, with every gate
recorded **before** the authorisation and the action (F1). A denied gate is drift, so each denial below starts with its gate's record.

## Meanings
* **PreNode denial (soft).** A failed precondition (report not `issue_identified`, evidence not cited or unknown, approval
  missing/mismatched) routes to human review. Nothing runs. Ledger: the two passed invariant records, then
  `MONITOR(PreNode, allowed=False) -> PRE_NODE -> VERIFICATION(SUFFICIENT)`.
  SUFFICIENT because governance *worked*. Does not suspend automation and does not fail the audit.
* **Invariant violation (hard).** An action outside the allowlist enters terminal state `automation_suspended`.
  Ledger: `MONITOR(allowlist, allowed=False) -> PRE_NODE(suspended) -> VERIFICATION(INSUFFICIENT) -> TERMINAL`, linked by `caused_by`.
* **Terminal suspension.** Every later proposal is refused (`refused_suspended`: `MONITOR(suspension, allowed=False) -> PRE_NODE ->
  VERIFICATION(SUFFICIENT)` each, no extra TERMINAL), whatever it claims. Nothing clears it automatically: no timeout, no retry,
  no model request.
* **Human re-enablement.** `GovernanceRecorder.re_enable(...)` uses VSL's `request_re_enablement` and writes
  `SPECIFICATION_UPDATE` (caused_by the INSUFFICIENT verification), `HUMAN_AUTHORISED_TRANSITION` (caused_by the TERMINAL) and
  `RE_ENABLEMENT`. It needs a `GovernanceAuthority`, a named approver and non-empty `Evidence`. It is **not** reachable from the graph
  (a test enforces this) and there is no operator UI yet; that is Phase 7. The open terminal intentionally **fails** checks 4 and 5 until then.
* **Fail closed.** Gate error, unreadable or tampered ledger, ledger write failure, invalid config, or an escaped denial -> no protected
  action (`governance_error`/`blocked`). An error is never approval. If the very last "executed" record fails after the stub ran, the
  result is `governance_error` with `executed=True` (honest, not hidden).

## Assurance and Gamma
Assurance is derived from facts, never asserted: the gates run before the action (F1 true) but modify no energy function
(F2 `NONE`), so every construct is **LOW**. The PreNode monitor is deterministic; VSL's contract needs a `GammaEstimate`, so
"all preconditions hold" is encoded as 2.0 and "any fails" as 0.0 against the default 1.1 threshold. That is a binary encoding,
**not a measured or calibrated Gamma**, and not X-Verba Gamma. No model confidence is used.

## Specification
`vsl_core.governance.Specification.activate()` needs a verified `Proofing`, a `Binding` and a named approving `GovernanceAuthority`.
None exists yet, and fabricating them would claim an approval that did not happen, so **no Specification is created or activated**.
Phase 7's approval workflow is the place for it. `Fallback` is left at its default; the adapter does not consume it.

## Ledger
`data/governance_ledger.jsonl` (git-ignored; never commit it). One JSON object per line, hash-chained, `fsync` on.
`LEDGER_BACKEND=immudb` keeps the same file and also replicates every entry to immudb with verified writes
(vsl-core's `ImmuDBLedgerStore`; `pip install "immudb-py>=1.5,<2"` and set `IMMUDB_USERNAME`/`IMMUDB_PASSWORD`, plus the
optional `IMMUDB_HOST`, `IMMUDB_PORT`, `IMMUDB_DATABASE`, `IMMUDB_NAMESPACE`). The Explorer and the audit CLI read the local file in both cases. Untrusted text
(the action string) is length-bounded before recording; no secrets or incident text are stored. The five audit checks:
`no_monitoring_gaps` (only when `--max-monitor-gap-seconds` is given), `drift_flagged_monitor_has_pre_node`, `pre_node_has_verification`,
`insufficient_verification_has_specification_update`, `terminal_has_human_authorised_transition`. Every causal link uses `caused_by`.

```
python -m app.governance.audit_cli                    # default ledger
python -m app.governance.audit_cli --ledger PATH --max-monitor-gap-seconds 3600 --json
```
Exit 0 = integrity and all checks pass; 1 = integrity or a check failed; 2 = ledger missing / bad arguments. It never writes.

## Tests
```
python -m pytest -q                                   # everything (SQL Server tests skip unless enabled)
python -m pytest tests/test_governance_*.py -q        # Phase 6 only (58 tests)
python -c "from vsl_core.conformance.suite import run_conformance_suite; from vsl_langgraph import LangGraphAdapter; print(run_conformance_suite(LangGraphAdapter()) or 'CONFORMANT')"
```
Executed on Linux only: Python 3.10.12 and 3.12.14 each gave 634 passed, 40 skipped (the skips are the SQL Server tests) with Core `main`;
the 58 governance tests also pass with Core `a5fcfc7` installed; conformance returns `[]`/CONFORMANT on all. Governance touches no database, so there are no
new SQL Server tests. Five deliberate breakages of the gates (always-pass PreNode, open allowlist, ignored suspension, denied path still
executing, errors treated as success) were each caught by the suite.

## Limitations
* Suspension is held by the ledger and rehydrated at each decision, so a restart is safe, but deleting or **truncating** the file loses it:
  `verify_integrity()` cannot detect truncation or replacement by an older consistent chain. `current_checkpoint()` (printed by the CLI) is for an outside anchor.
* `ApprovalContext` is only as trustworthy as its issuer. Phase 7 issues it solely from a sealed, authenticated, single-use approval; the Phase 6 gate itself still takes it as given. With no approval, every action is routed to human review. The audit CLI also reports a separate Phase 7 check (`recovery_attempt_has_result`); the five VSL checks are unchanged.
* One decision at a time per service (an `asyncio.Lock`); a local single-host JSONL file; no durability or multi-writer production claim.
* `Fallback` fields are declarative only; vsl-langgraph 0.2.0 warns on a non-default `Fallback` and never retries. This app declares none. A hash chain is tamper-evident, not immutable.
* Core is pinned to 0.4.0; a Core without the 0.4.0 ledger features is refused at start-up. immudb replication is NOT VERIFIED here (no server was available).
* The PreNode's Gamma is a binary encoding, marked `gamma_basis: "binary_preconditions"` on its record. Anything that sums or
  compares Gamma across gates must not treat it as a measured value.

## Windows checklist (you run these)
1. `.venv\Scripts\activate` then `pip install -r requirements.txt` (needs git on PATH to fetch the adapter).
2. `pip check` is clean; `python -m pytest -q` (expect 634 passed, 40 skipped without SQL Server enabled; run your SQL Server suite as before).
3. The conformance command above prints `CONFORMANT`.
4. `python -m app.governance.audit_cli` on a missing ledger prints NOT AUDITED, exit 2 (`echo %ERRORLEVEL%`).
5. `python -m scripts.db_verify` baseline unchanged; `git status` shows only the Phase 6 files and no `data/` or `.env`.
