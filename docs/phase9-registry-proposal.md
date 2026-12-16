# Phase 9: registry proposal for the Ecommerce diagnostics (OWNER DECISION, NOT APPLIED)

Nothing in this document has been applied. The production registry, `APPROVED_REGISTRY_DIGEST`, `REVIEWED_EXCEPTIONS` and the event-code
gate are exactly as before, so **no Ecommerce diagnostic can be admitted in production today**: the governed path is closed by design.

## What is proposed
Eight capabilities, one per governed Ecommerce tool, defined in code in `app/assistant_gov/registry_proposal.py` and printed by
`python -m app.assistant_gov.registry_proposal` (read-only; importing it changes nothing).

| Field | Value for all eight |
|---|---|
| id | `ecommerce.<tool>` for `check_ecommerce_target`, `check_referential_integrity`, `check_delivery_completeness`, `check_delivery_timeline`, `check_missing_values`, `check_duplicate_keys`, `profile_ecommerce_timestamps`, `run_ecommerce_diagnostics` |
| autonomy class | A (derived by the existing `derived_class` rule, not asserted) |
| method / permission / token role | `GET` / `investigation:run` / `investigation` (**not** `database:read`) |
| side effect | `none` |
| arguments | none; the service takes no arguments |
| human approval | not required (read-only, counts-only) |

Proposed registry digest: `sha256:d1a26606d95dbc3d3dcdfd1429def5c404b31703e2b38df0d890c6de83a874f2`
Current pinned digest (unchanged): `sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822`

Not requested: `operation:propose`, `approval:decide`, `governance_authority`, any Class B or D capability, or any new role.

## Decisions only the owner can make
1. **Register the eight capabilities** by adding them to `app/assistant_gov/registry.py` and re-pinning `APPROVED_REGISTRY_DIGEST` to the
   proposed digest above (recompute it with the CLI after any edit; it must match exactly).
2. **`REVIEWED_EXCEPTIONS`:** not required while `side_effect` is `none`. Decide whether the stored run record counts as a state effect;
   if it does, the capabilities need the same reviewed exception that `investigation.start` has.
3. **Ratify the assistant event codes EV-A01..EV-A06** (the `ASSISTANT_EVENT_CODES_RATIFIED` gate). Until ratified the gate refuses every
   admission. Set it only in the process that serves the API, only after the vocabulary has been reviewed; never in tests or CI.
4. Update the service's `registry_digest_pin` (see `config/ecommerce_service.conf.example`) to the same digest, and restart both.

## Proposed profiling tools (a separate, later decision)
Six further read-only tools (`check_product_categories`, `check_order_payment_consistency`, `check_entity_completeness`,
`check_geolocation_consistency`, `check_timestamp_anomalies`, `summarize_data_quality`) exist in `app/ecommerce/profiling.py`, with an isolated MCP
proposal server (`app/mcp_server/ecommerce/proposal.py`). They are NOT in the governed set, the agent profile, the route or the release wheel.
Making them routable needs: new capabilities (a second registry digest change), a table-rebuild migration for the `diagnostic_runs` tool
CHECK, the service allow-list, the result contract and the release module list. Treat it as a separate phase; the workflow in
`app/agent/investigation_workflow.py` already refuses to select them unless they are explicitly approved.

## How it was tested (offline, isolated fixture)
`tests/test_p96_registry_proposal.py` serves the proposed capabilities through a monkeypatched `registry.get` for one test at a time. It
proves, for each of the eight tools: admission -> invocation authorisation -> service call -> result validation -> completion; a decision for
one tool cannot run another; no admission means no service call; viewer/reader/operator/investigator are refused; arguments must be empty;
a replayed decision is refused; and the production registry, digest, exceptions and event gate are untouched. Nothing here has run against
SQL Server.
