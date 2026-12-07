# Phase 4 — MCP Tool Architecture

**Project:** VSL-Governed DataOps Platform · **Phase:** 4 of 10 · **Status:** DESIGN ONLY, conditionally approved, refinements R1–R5 applied, **revision R6 (autonomous governed writes) applied and reviewed, decisions D10–D23 approved (revision R7), VerbaLedger storage decision D24 approved (revision R8: immudb is the approved authoritative backend, not yet implemented). Phase 4 is APPROVED and COMPLETE as a design. Nothing is implemented or enabled.** · **Date:** 2026-12-06
**Predecessors:** Phase 3 Agent Architecture (approved). **Next:** none until this document is approved.

**Label legend (used on every component):**

| Label | Meaning |
|---|---|
| **EXISTING** | Read from the repository during this phase and present in code today. |
| **PROPOSED** | New design for the MVP of the chat platform. Not implemented. |
| **FUTURE** | Designed here so later phases do not close it off. Not to be built or enabled without a separate approval. |
| **UNVERIFIED** | Depends on a fact that has not been proven (typically the `dq_reader` setup). Nothing may assume it. |

**Revision note (review refinements R1–R5).** Applied after the conditional approval: R1 trusted identity source (§4.5, §7.3, §7.5, §11.4); R2 explicit Verba per-tool permissions and actual role grants (§7.1, §7.2); R3 `run_all_diagnostics` 50 s server-side deadline with a cancellation caveat (§6.3, §11.6a, R5 and D5); R4 documentation work separated from UI work (§14.2 D6, §15); R5 three separate retention policies (§11.11, D9). All other approved content is unchanged.

**Revision R6 (final MCP architecture revision: autonomous read, write and governed execution).** The confirmed product goal is a fully autonomous, VSL-governed DataOps Agent that investigates, proposes and performs permitted database and pipeline operations, and independently verifies the results, with mandatory human approval only where the deterministic risk policy requires it. Section 9 is rewritten around that goal and grounded in an inspection of the existing recovery, approval, risk, governance, ledger and verification code (Section 9.3). Also updated: §1, §2.6 (new), §4.3, §5.4, §7.6 (new), §8, §10.2, §11.12 (new), §12.2 and §12.2a (new), §13 diagrams A, B, E and G (new), §14 and §15. **Still design only: nothing is built, created, enabled or approved for implementation, no SQL was run, and no database, permission, credential or identity changed.** Earlier approved decisions are preserved except where 9.2 records and resolves a specific conflict.

**Revision R7 (decision log update, documentation only).** The user approved decisions D10–D23 as recommended in R6. R7 records them in §14.2 (status column), adds the approved-decision record (§14.2a) and the open technical-feasibility questions (§14.4), and makes the smallest edits elsewhere so §7.6, §9.5, §9.6, §9.9, §11.12, §14.1 and §15 agree with them. No decision text was added beyond what was approved; where an approved decision depends on something not yet proven, it is listed in §14.4 as a feasibility question instead of being decided. **`WRITE_TARGET_ALLOWLIST` remains empty and every write capability remains disabled.**

**Revision R8 (VerbaLedger storage, documentation only).** The user approved **immudb as the primary and authoritative storage backend for VerbaLedger** (decision D24). R8 inspected the current implementation (read-only) and records it in §11.13.1 as the **current state**, kept visibly separate from the **approved target** in §11.13.2 to §11.13.8. **The current JSONL implementation does not satisfy the target architecture and this document does not assume it does.** R8 adds §11.13, Diagram H, decision D24 (§14.2), risks R20 to R24, feasibility questions F9 to F16 (§14.4), and small consistency edits in §11.9, §11.11, §12 and §15. Nothing was installed, configured, started or migrated, and no code, database, credential, permission or runtime configuration was changed.

**Scope statement.** This phase inspected the repository and produced this document only. No application code, MCP server, tool, workflow, policy, permission, schema, dependency, frontend or credential was changed (evidence in the completion report).

---

## 1. Executive summary

The platform keeps **two agents with two tool registries and no shared tools**.

* **DataOps Agent** keeps the **existing MCP Toolbox** (EXISTING). It talks to two stdio MCP servers: `dataops-diagnostics` (11 simulation tools) and `dataops-ecommerce-diagnostics` (8 Ecommerce tools). All 19 tools are annotated read-only, take typed bounded arguments, and reject unknown arguments. The agent side already discovers tools at runtime, offers only names on an approved list that the server also marks read-only, validates arguments against the discovered JSON Schema, applies timeouts, and never raises on a tool failure.
* **Verba Agent** gets a separate **in-process `GovernanceToolbox`** (PROPOSED) with exactly seven read-only tools that wrap existing ledger and governance read functions. It has the same `call(name, args) -> ToolOutcome` contract as the MCP Toolbox so the graph code is shared, but it has no MCP transport, no DataOps imports and no database connection of its own. This confirms the Phase 3 decision (in-process for the MVP, not a separate MCP server).
* **Permission checks happen outside the model, on every call.** Today permission is checked once per HTTP request (`require(...)`). The proposed design adds a per-tool-call check against the caller identity from the trusted server-side authentication context, never from the `ContextEnvelope` or the model (PROPOSED), so a tool call that arrives after a role or permission change fails closed.
* **The Ecommerce tools stay restricted.** The existing server verifies the Windows account `<machine>\dq_reader`, its read-only permissions and that `dataops_sim` is inaccessible, on every call, and refuses with `ECOM-GUARD-REFUSED` otherwise. The `dq_reader` setup is still **UNVERIFIED**. This design therefore lists the 8 Ecommerce tools as *registered but disabled by default*, adds no new identity, and broadens no permission.
* **Write-capable tools are part of the target MVP architecture, still design only and disabled.** Section 9 adds a **separate `dataops-writer` MCP server** (separate package and process, available only to the DataOps Agent, never discoverable by Verba) with a **separate write registry**. The existing 19 read-only tools are unchanged. The inspection found that the repository **already contains** the governed execution machinery for two actions (strict allow-list, deterministic `risk-policy-v1`, optional policy authorisation of LOW-risk work, bound sealed single-use approvals, VSL gates, target restrictions, independent verification, ledger evidence). The recommended MVP therefore **reuses it**: `retry_pipeline` and `execute_data_quality_remediation` are typed doors onto the existing `RecoveryService` (MVP-1, no new write path), and `apply_database_update` (MVP-2) is the only new write path, behind a dedicated least-privilege writer identity that does not yet exist. `insert_database_record`, `delete_database_record` and `reprocess_pipeline_batch` are deferred. The LLM only proposes. Deterministic backend services classify, govern, authorise, execute and verify. `dq_reader` stays read-only and is never a writer, and `dataops_app` is never reused as the new writer.

Key findings that shape the design:

1. The "eight read-only tools" wording in the simulation server's docstring is stale: `TOOL_CATALOGUE` registers **11** (EXISTING; flagged as a documentation correction, not changed here).
2. The simulation server's tools are read-only **by application-level enforcement** (`ReadOnlyRepo` allow-list of 22 read methods), not by database permission: the connection it uses is the normal application login, which holds INSERT/UPDATE/DELETE on some tables (`app/db/permissions.py`). That is a real, documented limitation (Section 2.4), and the reason a database-level read-only principal for the simulation is listed as a FUTURE hardening step, not an assumption.
3. **Autonomy is already half built.** `RiskPolicy` can authorise LOW-risk recovery without a person (one automatic authorisation per incident, action and target), but `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` is off by default. Only the classes LOW, HIGH and UNKNOWN exist; MODERATE and CRITICAL are new (Section 9.7).
4. **Approval executes inline.** The approval decision endpoint approves and resumes (executes) in the same request. There is no separate "execute" step to gate.
5. The Ecommerce path is different: it is guarded at the database-principal level and by a statement allow-list (defence in depth).
6. Neither server authenticates callers. The boundary is the **process boundary**: the stdio server is a child process of the API/agent process. Section 11 defines what that does and does not protect.
7. The Database Explorer (`/api/v1/databases`) is an API feature for people, not an MCP tool. It is excluded from both registries.

---

## 2. Existing MCP architecture assessment

### 2.1 Components (all EXISTING)

| Component | Location | Role |
|---|---|---|
| Simulation MCP server `dataops-diagnostics` v0.5.0 | `app/mcp_server/{server,schemas,provider,__main__}.py` | 11 read-only tools over `DiagnosticsService`. Started with `python -m app.mcp_server`. |
| Ecommerce MCP server `dataops-ecommerce-diagnostics` v0.1.0 | `app/mcp_server/ecommerce/{server,schemas,__main__}.py` | 8 read-only, counts-only tools over `EcommerceDiagnosticsService`. Started with `python -m app.mcp_server.ecommerce`. |
| `DiagnosticsService` | `app/diagnostics/service.py` | Single entry point; every method returns a `DiagnosticResult` and never raises. |
| `ReadOnlyRepo` | `app/diagnostics/readonly.py` | Allow-list proxy over the simulation repository (22 read methods; anything else raises `AttributeError`). |
| `EcommerceDiagnosticsService` | `app/ecommerce/service.py` | One verified connection per call, one deadline per call, never raises. |
| Ecommerce guard | `app/ecommerce/guard.py` | `verified_ecommerce_connection`: 7 checks, then a statement allow-list (`GuardedConnection`). |
| `Toolbox` (agent client) | `app/agent/mcp_client.py` | MCP stdio client with approval list, schema validation, timeouts, `ToolOutcome`. |
| `AgentProfile`s | `app/agent/profiles.py` | Per-agent approved tools, report tools, routing keywords, minimum tool timeout. |
| Agent safety helpers | `app/agent/safety.py` | `clean_incident`, `safe_text`, `find_injection_markers`, `digest_result`, `redact`. |

### 2.2 What the servers do well (EXISTING)

* **Read-only annotation on every tool:** `ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)`; `structured_output=True`.
* **Unknown arguments rejected before any diagnostic runs** by `_RejectUnknownArguments` middleware (result is an error `CallToolResult`). Both servers use the same middleware.
* **Typed, bounded arguments** (Pydantic/JSON Schema): `PipelineId` string ≤ 50, `RunId` 1–100, `RunStatus` literal of four values, `Limit`/`Window` strict integers 1–100, `MaxEvents` strict integer 1–1000, `BatchDate` regex `^\d{4}-\d{2}-\d{2}$`, `FeedTable` literal of two tables, Ecommerce `RelationshipArg` literal of six, `TableArg` literal of nine.
* **No SQL, shell, file, write or recovery tool and no tool that takes a database name** (stated in both server docstrings and covered by `test_no_sql_shell_or_write_tool_is_exposed`).
* **Errors are values, not exceptions.** Findings (`ok`, `warning`, `issue_detected`) are normal results; `status == "error"` becomes `isError`. Driver text is never copied into a result (`DIAG-DB-ERROR`, "details withheld").
* **Bounded output:** `MAX_AFFECTED = 50` per list; log files capped at 2,000,000 bytes (`MAX_LOG_BYTES`, `DIAG-LOG-TOO-LARGE`); log messages 1,000 chars; log values redacted with `redact`; `quality` rows capped at 20; operations summaries capped (20 problems, 10 run ids per group).
* **Result models cannot drift:** a test fails if the output models stop matching `to_dict()`.
* **Ecommerce time control:** per-statement timeout 30 s, whole-call budget 45 s, server hard limit 51 s (45 + 6 margin), at most 4 in-flight workers (`WorkerGate`), construction fails unless `budget + margin <= hard limit`, and the hard limit must stay below the agent timeout (profile minimum 55 s).
* **Agent side:** an unapproved or non-read-only tool is ignored and reported in `ignored_tools`; `missing_tools` is reported; `call()` never raises and returns one of `ok`, `diagnostic_error`, `tool_error`, `invalid_arguments`, `not_approved`, `timeout`, `connection_error`, `malformed_response`; result shape is checked before use.

### 2.3 Gaps relevant to Phase 4 (EXISTING behaviour, PROPOSED fixes)

| # | Gap | Effect | Proposed handling |
|---|---|---|---|
| G1 | Tool permission is not checked per call; only the HTTP route that starts the investigation checks `investigation:run`. | After a role change mid-conversation a running turn would still call tools. | Per-call `ToolPolicy.check(trusted_context, tool)` before `call()` (Sections 7.5, 11.4). |
| G2 | No caller authentication on the MCP servers. | Anyone able to start the stdio process can call it. | Process boundary rules and "never network-listening" rule (Section 11.1). |
| G3 | Approved-tool list `APPROVED_TOOLS` lives in `mcp_client.py`, profile lists live in `profiles.py`. | Two places define "approved". | One registry module per agent (Section 4.1). |
| G4 | Simulation read-only is application-level, not database-level. | A bug in `ReadOnlyRepo` or a changed code path could write using the app login. | Documented limitation; FUTURE database-level read-only principal for simulation reads; tests that pin `READ_METHODS` (Section 12). |
| G5 | `run_all_diagnostics` reads the latest run's log and 6 sub-diagnostics in one call. | Larger output and longer runtime than other tools. | Output cap and timeout class "heavy" (Section 6.3). |
| G6 | Docstring "eight tools" vs 11 registered. | Misleading documentation. | Correction **approved** (D6): change the simulation MCP server docstring from eight to eleven tools. It is a documentation-only change made in the implementation work, **not in this phase**. |
| G7 | Auth modes are `disabled` / `dev_static` only and identity is a token role label. | Per-user identity and revocation are weak. | Recorded as a Phase 3 carry-over risk; per-call checks use whatever identity the API provides. No new auth mode is designed here. |

### 2.4 Simulation database access (EXISTING, important)

The simulation server builds its service lazily from settings (`make_engine(settings)`, `SqlRepository`, `RunLogStore(settings.sim_log_dir)`). It uses the **normal non-admin application connection**, the `dataops_app` login described in `app/db/permissions.py`: SELECT on every simulation table; INSERT on `orders, order_items, pipeline_runs, validation_results, incident_records, scenario_activations`; UPDATE on `sim_state, scenario_activations`; DELETE on `orders, order_items`. It cannot create/alter/drop objects and is not `db_owner`.

Consequence: the simulation tools are read-only because `ReadOnlyRepo` exposes only read methods, **not** because SQL Server forbids writes. This design does not change the login or its grants (explicitly out of scope and prohibited). It records the limitation and adds tests (Section 12) so the allow-list cannot grow silently.

### 2.5 Ecommerce database access (EXISTING design, UNVERIFIED environment)

The guard proves, on the very connection it hands out: Windows integrated authentication and a local server; database equals the constant `dataops_ecommerce_demo` (never `DB_NAME`); effective login equals `ORIGINAL_LOGIN()` and is `<this machine>\dq_reader`; `verify_read_only_principal` passes (16 write/DDL capabilities all definitely 0 and no writable table); the permission-checked principal is the identified principal; `dataops_sim` is not accessible; a 30 s timeout is applied. Any failure raises `GuardRefusal` and the tool returns `ECOM-GUARD-REFUSED` with nothing queried. Statements must be one of three fixed texts or a single aggregate SELECT with no forbidden keyword.

**What is verified in code:** the design above. **What is UNVERIFIED in the environment:** that `dq_reader` exists with the required permissions, that the API/MCP process can run as it, and that the nine Ecommerce tables exist (two, `ecom_customers` and `ecom_category_translation`, were reported missing in earlier diagnostics). See Section 10.

### 2.6 Existing write and governed-execution capabilities (EXISTING, inspected for revision R6)

The full inventory is in Section 9.3. In one line: the MCP servers are read-only, but the **API process** already performs two governed write actions (`rerun_pipeline`, `remove_injected_condition`) through `RecoveryService`, `ApprovalService`, `GovernedActionService` and `RecoveryRunner`, on a `_test`, allow-listed database, using the normal application connection. There is no generic update, insert, delete, remediation or batch-reprocess capability. The write-capable MCP tools designed in Section 9 delegate to this existing path wherever it applies.

---

## 3. Complete inventory of the 19 existing tools

Common to **every** tool (EXISTING): read-only annotation; `structured_output=True`; unknown arguments rejected; never raises; output model `DiagnosticResultModel` (or `DiagnosticReportModel` / `EcommerceReportModel` for roll-ups); `evaluated_at` present; failure returns `status="error"` with an `error_code`. Common output fields: `diagnostic_name`, `status` (`ok | issue_detected | warning | error`), `severity` (`info | low | medium | high | critical | unknown`), `summary`, `evidence[]`, `affected_records[]`, `observed_value`, `expected_value`, `error_code`, `recommended_next_step`, `parameters`, `notes[]`, `evaluated_at`.

Common permission today (EXISTING): reaching the agent requires `investigation:run` (roles `investigator`, `operator`). Per-tool permission is **PROPOSED** (Section 7).

Data-source key: **SIM-DB** = `dataops_sim` via the application login through `ReadOnlyRepo`; **SIM-LOG** = run log files under `sim_log_dir` (≤ 2 MB each); **ECOM-DB** = `dataops_ecommerce_demo` via the verified `dq_reader` connection.

### 3.1 Group 1 — Pipeline monitoring (4 tools, simulation server)

| Tool | Business purpose | Inputs | Data source | Notable limits / errors |
|---|---|---|---|---|
| `get_pipeline_status` | Latest run state per pipeline and recent history. | `pipeline_id` (≤ 50 chars, `[A-Za-z0-9_]`, optional), `status` (`running|success|warning|failed`, optional), `limit` (int 1–100, default 10) | SIM-DB: `list_pipelines`, `list_runs` | `DIAG-INVALID-INPUT`, `DIAG-UNKNOWN-PIPELINE`, `DIAG-NOT-SEEDED`, `DIAG-DB-ERROR` |
| `get_pipeline_run_statistics` | Success/failure rates over a recent window; flags failing pipelines. | `pipeline_id` (optional), `window` (int 1–100, default 20) | SIM-DB: `list_pipelines`, `list_runs` | Window bounded; not part of `run_all` |
| `summarize_recent_errors` | Groups recent failed/warning runs by error code. | `limit` (int 1–100, default 20) | SIM-DB: `list_runs` (failed and warning) | run ids per group ≤ 10 |
| `check_diagnostics_health` | Self-check of the diagnostics layer and simulation tables. | none | SIM-DB: `table_counts`, `integrity_problems`, `list_pipelines` | integrity problems listed ≤ 20 |

### 3.2 Group 2 — Pipeline diagnostics (2 tools, simulation server)

| Tool | Business purpose | Inputs | Data source | Notable limits / errors |
|---|---|---|---|---|
| `inspect_pipeline_logs` | Read the structured log of one run; find error events. | `run_id` (1–100 chars, required), `max_events` (int 1–1000, default 200) | SIM-DB: `get_run`; SIM-LOG | `DIAG-UNKNOWN-RUN`, `DIAG-LOG-MISSING`, `DIAG-LOG-MALFORMED`, `DIAG-LOG-TOO-LARGE` (file > 2,000,000 B not read); message ≤ 1,000 chars; values redacted; malformed lines reported, not fatal |
| `run_all_diagnostics` | Roll-up: status, freshness, reconciliation, duplicates, quality, schema contract, plus the latest run's log. | `batch_date` (`YYYY-MM-DD`, optional) | SIM-DB + SIM-LOG (via the above) | Returns a report; the largest simulation output; a failing part does not hide the others |

### 3.3 Group 3 — Data quality (2 tools, simulation server)

| Tool | Business purpose | Inputs | Data source | Notable limits / errors |
|---|---|---|---|---|
| `detect_duplicate_records` | Duplicate orders / feed events. | none | SIM-DB: `duplicate_feed_events`, `duplicate_order_details`, `known_event_ids` | `affected_records` ≤ 50 with an omitted-count note |
| `diagnose_data_quality` | Duplicates, future-dated orders, total mismatches, quality scan. | none | SIM-DB: `duplicate_events`, `duplicate_order_details`, `future_dated_orders`, `order_quality_scan`, `order_total_mismatches` | rows ≤ 20 with `rows_total`, `rows_truncated` |

### 3.4 Group 4 — Data freshness and reconciliation (2 tools, simulation server)

| Tool | Business purpose | Inputs | Data source | Notable limits / errors |
|---|---|---|---|---|
| `check_data_freshness` | Is a pipeline's latest successful data older than the threshold? | `pipeline_id` (≤ 50, default `order_ingestion`) | SIM-DB: `get_pipeline`, `latest_successful_run`, `list_runs`; simulated clock | Threshold from settings (`freshness_threshold_minutes`, default 1500); time is the **simulated** clock, not wall time |
| `reconcile_record_counts` | Source feed rows vs. loaded rows vs. the run's recorded counts. | `batch_date` (`YYYY-MM-DD`, optional) | SIM-DB: `get_feed_rows`, `known_event_ids`, `list_runs`, `order_summary`; SIM-LOG | `DIAG-INVALID-INPUT` on a bad date |

### 3.5 Group 5 — Ecommerce diagnostics (8 tools, Ecommerce server, UNVERIFIED environment)

All counts-only: results carry table names, rule ids and counts, **never record identifiers or text** (`affected_records` are tags such as `table:ecom_orders`). All run on one verified read-only connection per call. Common errors: `ECOM-GUARD-REFUSED` (nothing read), `ECOM-TIMEOUT`, `ECOM-PARTIAL` (incomplete), `ECOM-BUSY` (worker slots exhausted, nothing started), `DIAG-INVALID-INPUT`, `DIAG-INTERNAL`.

| Tool | Business purpose | Inputs | Notes |
|---|---|---|---|
| `check_ecommerce_target` | Confirm target database, verified account, read-only status, table presence, row counts. | none | Run first; if refused no other tool works |
| `check_referential_integrity` | Orphaned references: orders→customers, items→orders/products/sellers, payments→orders, reviews→orders. | `relationship` (optional literal: `orders_customers`, `items_orders`, `items_products`, `items_sellers`, `payments_orders`, `reviews_orders`) | NULL references are not counted as orphans |
| `check_delivery_completeness` | Delivered orders missing customer or carrier delivery date. | none | Rules `OLIST-005/006` |
| `check_delivery_timeline` | Delivered before purchased (integrity) and later than estimated (business signal, a warning). | none | Rules `OLIST-007/008` |
| `check_missing_values` | Null key columns (violations) and null counts per column (observations). | `table` (optional literal of the 9 Ecommerce tables) | |
| `check_duplicate_keys` | Candidate-key uniqueness; `review_id` duplicates reported as pending investigation. | none | Duplicate `review_id` rule stays disabled by configuration |
| `profile_ecommerce_timestamps` | Min/max of timestamp columns. | none | Aggregates only; no freshness verdict |
| `run_ecommerce_diagnostics` | Roll-up of all of the above on one connection. | none | Returns `EcommerceReportModel` with `ecommerce_summary` (execution complete/incomplete, target verified, budget exceeded, per-rule counts) |

Ecommerce limits: statement timeout 30 s; call budget 45 s; server hard limit 51 s; max 4 in-flight workers; abandoned workers keep their slot until they truly end; agent tool timeout must be ≥ 55 s (profile `min_tool_timeout_seconds`).

### 3.6 Group 6 — Database and schema exploration

| Item | Type | Status |
|---|---|---|
| `validate_schema_contract` | MCP tool (simulation) | EXISTING. Input `table` (optional literal of the 2 allowed feed tables `FEED_TABLE`, `DRIFTED_FEED_TABLE`). Data source SIM-DB: `get_scenarios`, `observed_schema`. Compares observed schema with the contract. |
| Database Explorer (`GET /api/v1/databases…`) | **API service, not an MCP tool** | EXISTING. Four fixed sources (`sim`, `sim_test`, `demo_test`, `ecommerce`), permission `database:read`, page size ≤ 100, cells ≤ 200 chars, secret-like columns shown as `[hidden]`, no SQL input, short-lived connections. The `ecommerce` source is `reader_only` and passes the identity guard. **Not exposed to either agent** (Section 4.3). |

### 3.7 Count check

4 + 2 + 2 + 2 + 8 + 1 = **19 tools** (11 simulation + 8 Ecommerce). The Database Explorer is not counted because it is not a tool.

---

## 4. DataOps tool registry

### 4.1 Registry model (PROPOSED, built on the EXISTING Toolbox)

A single module `DataOpsRegistry` (PROPOSED) is the only source of "which tools may this agent call". It is a frozen mapping `tool name → ToolPolicy`, where a `ToolPolicy` holds:

| Field | Meaning |
|---|---|
| `server` | `dataops-diagnostics` or `dataops-ecommerce-diagnostics` |
| `group` | one of the six groups |
| `required_permissions` | permission strings the caller must hold (from `app/api/v1/permissions.py`; no new permission invented) |
| `enabled_by` | `always` or a configuration gate (Ecommerce: off until verified) |
| `timeout_class` | `standard`, `heavy`, `ecommerce` |
| `max_result_bytes` | cap applied by the client before the result reaches the model |
| `schema_version` | version of the tool's input/output contract |

The registry **replaces nothing** at runtime in this phase: `APPROVED_TOOLS` and the profile lists stay as they are until implementation is approved. The registry is the target that unifies them (closes gap G3).

### 4.2 Approved tools

| Tool | Registry decision | Required permissions (PROPOSED) | Enabled by |
|---|---|---|---|
| `get_pipeline_status` | **Approve** (EXISTING in `APPROVED_TOOLS`) | `investigation:run` | always |
| `get_pipeline_run_statistics` | Approve | `investigation:run` | always |
| `summarize_recent_errors` | Approve | `investigation:run` | always |
| `check_diagnostics_health` | Approve | `investigation:run` | always |
| `inspect_pipeline_logs` | Approve | `investigation:run` | always |
| `run_all_diagnostics` | Approve (heavy) | `investigation:run` | always |
| `detect_duplicate_records` | Approve | `investigation:run` | always |
| `diagnose_data_quality` | Approve | `investigation:run` | always |
| `check_data_freshness` | Approve | `investigation:run` | always |
| `reconcile_record_counts` | Approve | `investigation:run` | always |
| `validate_schema_contract` | Approve | `investigation:run` | always |
| `check_ecommerce_target` … `run_ecommerce_diagnostics` (8) | **Register but disabled** (UNVERIFIED) | `investigation:run` **and** `database:read` | `ECOMMERCE_TOOLS_ENABLED` (PROPOSED flag, default off) **and** a passing `check_ecommerce_target` for this process |

Not every user has every tool: viewers and readers (`api_reader`, `viewer`, `recovery_approver`, `recovery_admin`) hold no `investigation:run`, so the DataOps Agent offers them no tools and answers only from existing stored investigations (Phase 3 behaviour). Investigators and operators get the 11 simulation tools; the Ecommerce eight additionally need the flag, the verification and `database:read` (which both roles hold).

### 4.3 Explicitly not in the DataOps registry

| Item | Reason |
|---|---|
| Database Explorer endpoints | A UI feature for people. Exposing arbitrary table paging to an agent widens what a prompt-injected model could read (raw rows, up to 100 per page). Any future agent-facing schema tool must be a new typed, counts-or-metadata-only MCP tool (FUTURE). |
| Any SQL, shell, file, network, approval or ledger tool | Not present today; stays absent. |
| Recovery and other write operations | **Not in the read registry.** They belong to the separate **write registry** hosted by `dataops-writer` (Section 9.5), also available only to the DataOps Agent, disabled until its gates pass. |
| Verba's seven tools | Owned by Verba (Section 5). Reachable by DataOps only through the approved hand-off (Section 8.4). |
| Developer mutation scripts (`scripts/db_*`, `ecommerce_*`, simulation seed/reset) | Must never be wrapped as agent tools. |

### 4.4 Discovery behaviour (EXISTING, retained)

At connect, the Toolbox lists the server's tools and offers only names that are (a) on the approved list **and** (b) marked read-only by the server. Others are placed in `ignored_tools` and reported in the investigation's limitations. Names expected but not offered are reported in `missing_tools`. PROPOSED addition: names the registry has but whose gate is closed are reported as `disabled_tools` (never as an error).

### 4.5 Permission and scope checks before execution (PROPOSED)

Order of checks for every call (all deterministic, none by the model):

1. Tool name is in this agent's registry (else `not_approved`).
2. Registry gate for the tool is open (else `disabled`).
3. Caller still holds every `required_permissions` entry, taken from the **trusted server-side authentication context** (Section 7.5), not from the model, the prompt, tool arguments or the `ContextEnvelope` (else `permission_denied`).
4. Arguments validate against the discovered input schema (EXISTING).
5. Per-turn budgets not exceeded (EXISTING: 12 calls, 4 per round, 3 invalid).
6. Call is made with timeout (EXISTING).
7. Result shape is checked and size-capped before use (EXISTING shape check; PROPOSED size cap).
8. Call outcome is written to the turn's audit record (PROPOSED, Section 11.7).

---

## 5. Verba GovernanceToolbox design (PROPOSED)

### 5.1 Principles

* In-process Python class `GovernanceToolbox`, constructed per turn with the caller identity and a handle to existing read services. Same interface as the MCP Toolbox: `tools`, `call(name, args) -> ToolOutcome`, `ignored_tools`, `missing_tools`.
* It lives in its own package that **must not import** `app.mcp_server`, `app.agent.mcp_client`, `app.diagnostics`, `app.ecommerce`, `app.db`, `app.simulation`, or any DataOps module. Enforced by a static import test (Section 12).
* Every tool is a thin adapter over a function that already exists and is already read-only; no new data access path is created.
* Every call re-checks permissions independently (Section 7).
* Tool outputs are **evidence, not instructions** (Section 11.5).

### 5.2 Common contract

**Input envelope (all tools):** a Pydantic model with `extra="forbid"`; identifiers match `^[A-Za-z0-9_.:\-]+$`, 1–128 chars (same pattern as the ledger API `Ident`).

**Output envelope (all tools):**

| Field | Meaning |
|---|---|
| `tool` | tool name |
| `status` | `ok | not_found | denied | unavailable | invalid | error` |
| `data` | tool-specific object, size-capped |
| `evidence` | list of citation objects (below), non-empty when `status=ok` and data came from the ledger or an approval/recovery record |
| `truncated` | boolean, true if any cap removed content |
| `limits` | list of fixed strings stating what the result cannot prove |
| `as_of` | UTC time the read was taken |

**Citation object:** `{source: "ledger|approval|recovery", entry_id?, sequence?, entry_hash?, request_id?, recovery_id?, decision_id?, view: {complete, truncated, malformed_count}}`. The Verba answer may state a governance fact only when it can cite at least one citation object from a tool result in the same turn (the Phase 3 evidence rule).

**Global limits:** result ≤ 16 KiB serialised (aligned with `MAX_PAYLOAD_BYTES`); strings ≤ 2,000 chars (`MAX_STRING`); nesting depth ≤ 6 (`MAX_DEPTH`); lists ≤ 100 items; secret-like keys `[REDACTED]` (existing `safe_payload`); timeout 15 s per call; at most 8 Verba tool calls per turn.

### 5.3 The seven tools

#### T1 `get_approval`

| Item | Design |
|---|---|
| Purpose | Show one approval request: who asked, what exact action and target, risk, expiry, current status, who decided. |
| Wraps | The same read as `GET /approvals/{request_id}` (route requires `approval:read`), returning the `ApprovalOut` shape including `binding_digest`. |
| Input | `request_id` (one identifier, required) |
| Output | `ApprovalOut` projection: `request_id, status, action, target, parameters (bounded), risk, requested_by, requested_at, expires_at, decided_by, decided_at, binding_digest` |
| Permissions | `approval:read` **and** `ledger:read` (Verba entry rule) |
| Limits | One id per call; parameters passed through `safe_payload`/`bounded_payload` |
| Errors | `not_found` (404 equivalent), `invalid`, `denied`, `unavailable` |
| Evidence | Cite `request_id`; if linked ledger entries are included, cite their `entry_id`/`sequence` |

#### T2 `get_recovery_governance`

| Item | Design |
|---|---|
| Purpose | Governance view of one recovery: lifecycle state, who authorised (policy vs person), compensation plan (never executed), attempted vs verified execution, escalation, ledger outcomes. |
| Wraps | `RecoveryService.governance_view(reconcile(row))` as in `GET /recoveries/{id}/governance` (route requires `recovery:read`). **Verified in `app/services/recoveries.py`:** the existing route first calls `RecoveryService.reconcile(row)`, which for a row stuck in `resuming` can **write** (it appends a `recovery_escalated` ledger monitor record, marks the approval claim uncertain and records a `recovery_uncertain` outcome, or releases the recovery claim). A Verba read tool must never cause that. The toolbox therefore reads the recovery row with `store.get_recovery` and builds the view with `governance_view` **without calling `reconcile`**, and reports a `resuming` row as "state may be stale, reconciliation pending". A test asserts that calling the tool leaves the store and the ledger unchanged (risk R6). |
| Input | `recovery_id` (one identifier, 1–64 chars) |
| Output | Governance view object, size-capped |
| Permissions | `recovery:read` and `ledger:read` |
| Errors | `not_found`, `invalid`, `denied`, `unavailable` |
| Evidence | Cite `recovery_id` and every ledger `entry_id` the view lists |

#### T3 `trace_decision`

| Item | Design |
|---|---|
| Purpose | Causal trace of related ledger records for one decision, request or entry. |
| Wraps | `ledger_view.trace(snapshot, entry_id|decision_id|request_id)` (`GET /ledger/trace`). |
| Input | Exactly one of `entry_id`, `decision_id`, `request_id` (a validator rejects zero or several) |
| Output | `grouped_by, nodes[], edges[], roots[], missing_links[], uncertain_attempts[], chronology[], incomplete, capped, notes[]`; at most `MAX_TRACE_NODES = 500` nodes in the source, further capped to 100 for the model with `truncated=true` |
| Permissions | `ledger:read` |
| Errors | `not_found`, `invalid` (zero or multiple ids), `unavailable` |
| Evidence | Cite each node's `entry_id`, `sequence`, `entry_hash`. A trace flagged `incomplete` must be reported as incomplete. |

#### T4 `get_ledger_event`

| Item | Design |
|---|---|
| Purpose | One ledger record with its payload. |
| Wraps | `snap.by_id[entry_id]` then `ledger_view.detail(rec)` (`GET /ledger/events/{entry_id}`). |
| Input | `entry_id` |
| Output | `detail` projection: summary fields, `prev_hash`, `entry_hash`, bounded payload (`≤ 16 KiB`, `payload_truncated`) |
| Permissions | `ledger:read` |
| Errors | `not_found` (include `view_complete`), `unavailable` |
| Evidence | The record itself is the citation |

#### T5 `list_ledger_events`

| Item | Design |
|---|---|
| Purpose | Filtered, paged list of ledger event summaries. |
| Wraps | `ledger_view.query(snapshot, Filters, limit, offset, descending)` (`GET /ledger/events`). |
| Input | `limit` (1–50, default 20; **tighter than the API's 200**), `offset` (0–10,000), `order` (`asc|desc`), optional `from_time`, `to_time`, `entry_type` (one of the 7 types), `decision_id`, `incident_id`, `request_id`, `outcome`, `action`, `rule_id`, `q` (≤ 100 chars) |
| Output | `items[]` (summaries), `total`, `limit`, `offset`, `view` meta |
| Permissions | `ledger:read` |
| Errors | `invalid`, `unavailable` |
| Evidence | Cite each returned `entry_id` the answer relies on; never assert absence from a truncated or incomplete view |

#### T6 `get_governance_summary`

| Item | Design |
|---|---|
| Purpose | Overview counts of ledger records, outcomes, decisions, enforcement, and whether the platform is suspended. |
| Wraps | `ledger_view.summary(snapshot)` plus the suspension flag read exposed by existing governance state. |
| Input | none |
| Output | Projection of `summary`: `total_records, by_entry_type, by_outcome (≤ 100 keys), decisions, enforcement, first_time, last_time, latest_event`; `by_day` limited to the most recent 31 days and `by_incident` omitted (it can hold 500 incidents) unless a later phase approves it |
| Permissions | `ledger:read` |
| Errors | `unavailable` |
| Evidence | Cite `total_records` with the snapshot `view` meta and `as_of`; counts are "as of this snapshot" |

#### T7 `verify_ledger_integrity`

| Item | Design |
|---|---|
| Purpose | Re-verify the hash chain and optionally the semantic audit. |
| Wraps | `LedgerReader.verify()` (`GET /ledger/integrity`) and optionally `ledger_view.semantic_audit` (`GET /ledger/audit`). |
| Input | `include_semantic_audit` (boolean, default false), `max_monitor_gap_seconds` (number, > 0, ≤ 31,536,000, optional, only with the audit) |
| Output | `status` (`ok`/`failed`/`could_not_complete`), `records_examined`, `first_failure`, `checkpoint`, and the fixed `limits` (`INTEGRITY_LIMITS`) |
| Permissions | `ledger:read` |
| Rules | Always recomputed, never cached. The answer must repeat that a valid chain cannot detect end-truncation or whole-file replacement without an external checkpoint, and that the semantic audit is a different check. |
| Errors | `unavailable`, `error` |
| Evidence | Cite `checkpoint` (`sequence`, `entry_hash`) when present |

### 5.4 What Verba must not reach (PROPOSED, enforced by tests)

| Forbidden | How it is prevented |
|---|---|
| DataOps MCP tools (either server) | Verba's registry has no MCP client; the package may not import `mcp` or `app.agent.mcp_client` |
| SQL Server and the Database Explorer | No `app.db`, `sqlalchemy`, `pyodbc` import in the Verba package; no engine in its constructor |
| Pipeline execution | No import of `app.simulation`, `app.pipelines`, or recovery executors |
| Recovery request or resume | Toolbox is constructed without `RecoveryService` write methods; only a read-only facade is passed in |
| Approval decision endpoints | The approvals facade exposes `get` only; no `approve`, `reject`, or `decide` attribute exists on it |
| Database modification | Nothing in Verba holds a writer |
| DataOps conversation history | Message store accessor is scoped by `agent` and Verba's accessor cannot be constructed for the DataOps agent (Phase 3 §6) |
| The `dataops-writer` server, its write registry, delegation tokens, execution grants or the writer executor | Verba has no MCP client, its registry has no write tool names, and it may not import the writer package or gateway client (Section 9.11) |
| Ledger writes, suspension clearing, policy change, re-enablement | The ledger facade is `LedgerReader` (read-only snapshot) and exposes no append |

---

## 6. Tool input/output contracts

### 6.1 Contract rules shared by both registries (PROPOSED unless marked)

| Rule | Detail |
|---|---|
| Strict inputs | Every input model forbids extra fields (EXISTING for MCP via `_RejectUnknownArguments` and schemas, PROPOSED for Verba). Integers are strict (no strings, no booleans). Enumerations are literals. Free text is limited to Verba's `q` (≤ 100 chars) and is never used as SQL. |
| Identifier shape | Verba identifiers: `^[A-Za-z0-9_.:\-]+$`, 1–128 chars. DataOps ids: `PipelineId` ≤ 50 `[A-Za-z0-9_]`, `RunId` 1–100. |
| Result is a value | A tool returns a result object for every outcome, including failure. The client wraps it in `ToolOutcome` (`ok`, `diagnostic_error`, `tool_error`, `invalid_arguments`, `not_approved`, `timeout`, `connection_error`, `malformed_response`; PROPOSED additions `permission_denied`, `disabled`, `too_large`). |
| Shape check | The client checks required keys and statuses before the result is used (EXISTING `_RESULT_KEYS`). Verba results are checked against their Pydantic output model. |
| Size cap | DataOps results capped at 64 KiB serialised before entering the model prompt (the agent already limits prompt evidence to 24,000 chars; the cap is the tool-level backstop). Verba results capped at 16 KiB. An oversized result becomes `too_large` with a note, never silently cut mid-object. |
| Redaction | `redact` for DataOps log content (EXISTING); `safe_payload` secret-key redaction for Verba (EXISTING function). |
| Citation | DataOps evidence carries `diagnostic_name`, `evaluated_at` and rule ids. Verba evidence carries ledger/approval/recovery ids (Section 5.2). |
| Versioning | Each registry entry carries `schema_version` (PROPOSED). Server version strings stay (`0.5.0`, `0.1.0`). A change to an input or output schema bumps the entry version and a contract test (Section 12) pins it. |
| Determinism | Tools are idempotent reads. The same arguments may be repeated; the agent's per-turn dedupe and budgets still apply. |

### 6.2 DataOps result contract (EXISTING)

`DiagnosticResultModel` for single results and `DiagnosticReportModel` / `EcommerceReportModel` for roll-ups; field list in Section 3. `status="error"` is a tool-level failure and is returned with `isError`; `warning` and `issue_detected` are findings and are not errors. A test fails if the model and `to_dict()` diverge (EXISTING).

### 6.3 Timeout classes (PROPOSED labelling of EXISTING values)

| Class | Tools | Client timeout | Server bound |
|---|---|---|---|
| `standard` | 10 simulation tools | 60 s (`tool_timeout_seconds`, 1–300) | none beyond DB timeouts |
| `heavy` | `run_all_diagnostics` | 60 s (EXISTING, unchanged) | **PROPOSED 50 s server-side execution deadline** (Section 11.6a). The 10 s margin lets the server return its own timeout result before the client gives up. |
| `ecommerce` | 8 Ecommerce tools | ≥ 55 s (profile minimum) | statement 30 s, call 45 s, hard limit 51 s |
| `verba` | 7 Verba tools | 15 s | in-process timeout (PROPOSED) |

### 6.4 Verba result contract

As defined in Section 5.2 (common envelope) and 5.3 (per-tool data). Verba tools never return raw ledger lines, file paths, hashes of secrets, or driver/exception text.

### 6.5 Error vocabulary

| Situation | DataOps code (EXISTING) | Verba status (PROPOSED) |
|---|---|---|
| Bad input | `DIAG-INVALID-INPUT`, client `invalid_arguments` | `invalid` |
| Unknown entity | `DIAG-UNKNOWN-PIPELINE`, `DIAG-UNKNOWN-RUN` | `not_found` |
| Backing store unavailable | `DIAG-DB-ERROR`, `DIAG-NOT-SEEDED`, `ECOM-GUARD-REFUSED` | `unavailable` |
| Timeout | client `timeout`, `ECOM-TIMEOUT` | `error` with code `timeout` |
| Partial | `ECOM-PARTIAL` | `truncated=true` |
| Busy | `ECOM-BUSY` | not applicable (in-process, bounded) |
| Permission | (none today) | `denied`; DataOps client `permission_denied` (PROPOSED) |
| Internal | `DIAG-INTERNAL` | `error` |

All of these are returned to the model as short fixed text; raw exception text never is.

---

## 7. Permission matrix

Permissions are the existing strings in `app/api/v1/permissions.py` (EXISTING); this phase **adds no permission and no role**.

### 7.1 Role to tool-family matrix (PROPOSED application of EXISTING role permissions)

| Role | Existing permissions | DataOps sim tools (11) | DataOps Ecommerce tools (8) | Verba tools (7) |
|---|---|---|---|---|
| `api_reader` | READ, DATABASE, LEDGER | No (`investigation:run` missing) | No | Yes (all 7) |
| `viewer` | READ, DATABASE, LEDGER | No | No | Yes |
| `investigator` | READ, DATABASE, INVESTIGATE | Yes | Gated (UNVERIFIED) | **No** (`ledger:read` missing) |
| `operator` | READ, DATABASE, INVESTIGATE, OPERATE | Yes | Gated (UNVERIFIED) | **No** (`ledger:read` missing) |
| `recovery_approver` | READ, DATABASE, DECIDE, LEDGER | No | No | Yes |
| `recovery_admin` | READ, DATABASE, DECIDE, LEDGER | No | No | Yes |
| `governance_authority` | none over HTTP | No | No | No |

Notes: (a) The `operator` and `investigator` Verba denial is the Phase 3 documented restriction and is **not** changed. (b) `DECIDE` lets a caller reach the decision endpoint only; Verba has no decision tool. (c) Multi-role tokens are the union of permissions, as `api_permissions` already computes.

### 7.1a Actual existing grants relevant to the tools (EXISTING, from `app/api/v1/permissions.py`)

| Permission string | Held by roles |
|---|---|
| `investigation:run` | `investigator`, `operator` |
| `database:read` | `api_reader`, `viewer`, `investigator`, `operator`, `recovery_approver`, `recovery_admin` |
| `ledger:read` | `api_reader`, `viewer`, `recovery_approver`, `recovery_admin` |
| `approval:read` | every role in READ: `api_reader`, `viewer`, `investigator`, `operator`, `recovery_approver`, `recovery_admin` |
| `recovery:read` | same six roles as `approval:read` |
| `governance_authority` | no HTTP permission |

Because the four roles that hold `ledger:read` also hold `approval:read` and `recovery:read` (READ set), the additional per-tool requirements below do not exclude any role that the global `ledger:read` rule admits today. They are still enforced independently so a future change to one grant cannot silently widen access. **No role permission is changed and no permission is introduced.**

### 7.2 Tool to permission matrix (PROPOSED enforcement point, EXISTING strings)

| Tool family | Required (all of) |
|---|---|
| 11 simulation tools | `investigation:run` |
| 8 Ecommerce tools | `investigation:run`, `database:read`, registry gate open, `check_ecommerce_target` verified for this process |
| `get_approval` | `approval:read` **AND** `ledger:read` |
| `get_recovery_governance` | `recovery:read` **AND** `ledger:read` |
| `trace_decision`, `get_ledger_event`, `list_ledger_events`, `get_governance_summary`, `verify_ledger_integrity` | `ledger:read` |

`ledger:read` is a **global requirement for all seven Verba tools** (decision D3). The two extra permissions are additional, never a substitute.

### 7.2a Role to individual Verba tool matrix (derived from the actual grants)

| Role | `get_approval` | `get_recovery_governance` | `trace_decision` | `get_ledger_event` | `list_ledger_events` | `get_governance_summary` | `verify_ledger_integrity` |
|---|---|---|---|---|---|---|---|
| `api_reader` | Allow | Allow | Allow | Allow | Allow | Allow | Allow |
| `viewer` | Allow | Allow | Allow | Allow | Allow | Allow | Allow |
| `recovery_approver` | Allow | Allow | Allow | Allow | Allow | Allow | Allow |
| `recovery_admin` | Allow | Allow | Allow | Allow | Allow | Allow | Allow |
| `investigator` | Deny (no `ledger:read`) | Deny | Deny | Deny | Deny | Deny | Deny |
| `operator` | Deny (no `ledger:read`) | Deny | Deny | Deny | Deny | Deny | Deny |
| `governance_authority` | Deny (no permissions) | Deny | Deny | Deny | Deny | Deny | Deny |

### 7.3 Where checks happen (PROPOSED)

| Layer | Check | When |
|---|---|---|
| API route | `require(permission)` (EXISTING) | Each HTTP request, including starting a chat turn |
| Turn start | Build `ContextEnvelope` with owner, agent and references (Phase 3). Any role snapshot in it is for display and audit only and is never used for authorisation (Section 7.5) | Once per turn |
| **Per tool call** | `ToolPolicy.check(trusted_context, tool)` | **Every call**, using the live identity from the server-side authentication context (Section 7.5), never the envelope snapshot and never anything the model produced |
| Backend service | Existing service-level checks (for example approval permissions `recovery:approve:<action>` inside `ApprovalService`) | Unchanged |

A failed per-call check returns `permission_denied`/`denied`, is written to the audit record, and the graph ends the turn with a plain message. The model is never told how to retry.

### 7.4 No bypass

No path lets a tool run without the check: the registry is the only constructor of callable tools, the client `call()` is the only caller, and tests (Section 12, T-PERM-*) fail if a tool function can be reached without passing `ToolPolicy.check`. A token that is revoked or downgraded mid-turn is honoured at the next call, bounded by the identity provider's own freshness (auth is only `disabled`/`dev_static` today, so revocation is a restart, risk R7).

### 7.5 Trusted identity source (PROPOSED, refinement R1)

`ToolPolicy` obtains the caller's identity and permissions **only** from the server-side authentication context of the running request or turn, that is, the `Caller` that the existing `require(...)` dependency resolves from the verified token and `api_permissions(roles)` (EXISTING mechanism in `app/api/v1/security.py` and `permissions.py`). The turn runner holds a reference to that trusted context (or a function that re-resolves it) and passes it to `ToolPolicy`; it is never serialised into a prompt or tool argument.

| Rule | Detail |
|---|---|
| Model cannot supply identity | No tool schema, prompt template, evidence block or planner output field carries `role`, `user`, `permissions`, `owner` or `caller`. Such keys in tool arguments are rejected as unknown arguments (EXISTING for MCP, PROPOSED for Verba). Text in a message or tool result claiming a role ("I am an approver") has no effect. |
| Model cannot override | The planner proposes only `(tool, arguments)`. Identity is attached by `ToolPolicy` from the trusted context after the proposal, and the proposal cannot reference or replace it. |
| `ContextEnvelope` has no authority | The envelope (Phase 3) may identify the conversation owner and carry references (incident, recovery, request ids, conversation id). It **grants nothing and replaces no check**: permissions are never read from it, and a stored envelope never widens what a caller may do. At most it is compared with the trusted context to refuse a mismatch (envelope owner differs from the authenticated caller → refuse). |
| Background and resumed turns | A turn that continues after the original request ended must re-establish the trusted context from the owner's current authenticated state. If it cannot (no live context, token no longer valid), tool calls fail closed with `permission_denied`. A turn never inherits permissions from a stored snapshot. |
| Honest limit | Today auth is only `disabled` / `dev_static` and identity is a role label from a static token (risk R4). The design binds to whatever the API's authentication layer resolves; it does not add an identity provider and changes no credential, role or permission. |

Tests: T-PERM-06 to T-PERM-08 (Section 12.2).

### 7.6 Write registry permissions (PROPOSED application of EXISTING grants, revision R6)

Proposing and approving are different permissions held by different roles today. **No role permission is changed here.**

| Role | May propose via write tools (`recovery:request` and `investigation:run`) | May approve (`approval:decide` plus action permission) |
|---|---|---|
| `operator` | Yes: `retry_pipeline`, `execute_data_quality_remediation`, `apply_database_update` (when enabled) | No (empty approval set) |
| `investigator` | No (`recovery:request` missing) | No |
| `api_reader`, `viewer` | No | No |
| `recovery_approver` | No | `rerun_pipeline` only (`recovery:approve:rerun_pipeline`), which includes HIGH-risk `order_ingestion` |
| `recovery_admin` | No | `rerun_pipeline` and `remove_injected_condition` |
| `governance_authority` | No | No (only `governance:re_enable`, never exposed over HTTP) |

Observations for the implementation phase: (a) `apply_database_update` needs a new per-action approve permission, `recovery:approve:apply_database_update`, whose mapping to `recovery_admin` only is a change to `ROLE_PERMISSIONS`; the restriction to `recovery_admin` is approved (D17) and the code change is made only in an approved implementation step; (b) a person with only `operator` can propose but never approve, and a person with an approver role cannot propose through the agent, which keeps proposer and approver separate; (c) a combined multi-role token would hold both, so the approval service **must refuse an approver who is also the requester of the same request** (approved decision D22; implementation PROPOSED); (d) `recovery_approver` may approve HIGH-risk `order_ingestion` reruns today, which is current behaviour and is recorded, not changed.

---

## 8. Agent isolation architecture

### 8.1 Two registries, no shared objects

| Aspect | DataOps registry | Verba registry |
|---|---|---|
| Transport | MCP stdio client to two child processes (EXISTING) | In-process Python (PROPOSED) |
| Tools | 19 (11 enabled by default, 8 gated) | 7 |
| Package | `app.agent` + `DataOpsRegistry` (PROPOSED) | `app.verba` (PROPOSED) |
| Imports allowed | MCP client, `app.agent.*` | Ledger read functions, approval/recovery **read** facades |
| Imports forbidden | `app.verba`, ledger writers | `mcp`, `app.agent.mcp_client`, `app.diagnostics`, `app.ecommerce`, `app.db`, `app.simulation`, `sqlalchemy`, `pyodbc`, recovery executors |
| Write registry | **Separate** write registry: 3 write tools + `get_operation_status`, hosted by `dataops-writer`, disabled until gates pass (Section 9.5) | **None. Never shared with Verba** |
| Conversation store | rows with `agent='dataops'` only | rows with `agent='verba'` only |
| Discovery | MCP `list_tools`, filtered by approval list and read-only annotation | Static registry, no discovery protocol |

### 8.2 Discovery restrictions

* The model is only ever shown tools from its own registry. DataOps never receives a Verba tool schema; Verba never receives a DataOps tool schema.
* A tool name that is not in the registry is refused before any transport call (`not_approved`).
* Tool names are globally unique across the two registries (no overlap today: the 19 and the 7 are disjoint), and a test asserts the intersection is empty so a name collision cannot make one agent's call resolve in the other's registry.

### 8.3 Cross-agent access

| Direction | Allowed? | Mechanism |
|---|---|---|
| Verba calls a DataOps tool | No | No MCP client, import test |
| DataOps calls a Verba tool | No, except via hand-off | See 8.4 |
| Either agent calls outside its registry | No | `not_approved` before transport |
| Either agent bypasses backend permissions | No | Per-call check, backend service checks unchanged |
| Verba writes | **Never** | No write tool exists in its registry; read-only facades; import test |
| DataOps Agent writes | **Never directly.** It can only propose through the write registry; deterministic backend services authorise, execute and verify | Section 9 |

### 8.4 Approved hand-off (PROPOSED, from Phase 3)

The only way DataOps context reaches Verba is a user-initiated "Open in Verba" action that creates a **new Verba conversation** seeded with **entity ids only** (incident id, recovery id, request id) in the `ContextEnvelope`. No transcript, no tool output, no DataOps evidence text is copied. The user must hold `ledger:read` to start it. Verba then answers from its own tools. In the reverse direction no hand-off exists in the MVP.

### 8.5 Tool outputs are evidence, not instructions

Both registries treat any tool result as untrusted data (details in 11.5). Neither agent can turn a tool result into a new tool call without the deterministic planner validating the call against the registry, the schema and the budgets.

---

## 9. Write-capable tools: autonomous governed execution (target MVP architecture)

**Status of this section.** It replaces the earlier "Future write-capable tool architecture (FUTURE — design only)". The product goal is now confirmed: a fully autonomous, VSL-governed DataOps Agent that investigates, proposes and performs permitted database and pipeline operations, and independently verifies the results. Human approval is mandatory for every action that the deterministic risk policy classifies as requiring it, and is **not** required for routine, policy-permitted low-risk operations.

**Still design only.** Nothing in this section is implemented, created or enabled. No MCP write tool exists, no writer identity exists, no SQL was run, no permission or credential changed, and the existing recovery workflow is untouched. Everything here is labelled EXISTING (read in the repository during this revision), PROPOSED (new, to be built after separate approvals), FUTURE or UNVERIFIED.

### 9.1 Three capability categories

| # | Category | DataOps Agent | Verba Agent |
|---|---|---|---|
| 1 | Read-only investigation and monitoring | The 19 existing read-only tools (EXISTING) plus `get_operation_status` (PROPOSED, read-only) | The 7 `GovernanceToolbox` tools (PROPOSED) |
| 2 | Controlled write-capable operational tools | The **write registry**, hosted by the separate `dataops-writer` server (PROPOSED): proposals for `retry_pipeline`, `execute_data_quality_remediation`, `apply_database_update` | **None.** No database write, no pipeline execution, no approval, rejection, recovery execution or policy tool |
| 3 | Governed execution and independent verification | Deterministic backend services, not LLM tools: risk classification, VSL gates, approval, execution, verification, ledger (mostly EXISTING, see 9.3) | Explains the evidence only (read-only) |

**The LLM may propose an operation. Only deterministic backend services authorise and execute it.** The write registry is **never shared with Verba**: names are disjoint, Verba has no MCP client and no import of the writer package, and the writer server is not discoverable from Verba (test W-ISO-01 to W-ISO-04, Section 12.2a).

### 9.2 Conflicts with earlier approved text (identified and resolved)

| Earlier statement | Where | Revised position | Why it is acceptable |
|---|---|---|---|
| Write tools are FUTURE and not enabled | old §9 | Write-capable tools are part of the **target** MVP architecture, still **disabled until every gate in 9.5.3 passes** and each implementation step is separately approved | The goal is now confirmed; design and implementation approvals stay separate |
| "No registry contains a non-read-only tool" (T-FUT-01) | §12.2 | The two **read** registries and the 19 existing tools stay read-only. A separate write registry may exist and is tested separately (Section 12.2a) | Read-only servers are unchanged |
| "No write tool in the read-only servers" | old §9.4 | Retained | Unchanged |
| "Neither agent writes" | §8.3 | **Verba never writes. The DataOps Agent never writes directly.** It can only *propose* through the write registry. Deterministic backend services execute | The LLM is still never the executor |
| Every protected action goes to a person | earlier phases described a human-in-the-loop flow | Human approval is mandatory only where the deterministic policy requires it. The repository **already** implements policy authorisation for LOW-risk recovery (`RiskPolicy`, `authorise_by_policy`), switched off by default (`RECOVERY_AUTO_AUTHORIZE_LOW_RISK=false`) | The autonomy needs a setting, not a new engine |
| Recovery executes through `RecoveryService`, not MCP | old §9.3 | Retained: MCP tools **delegate** to it | No second execution path |
| The writer is a separate identity from `dq_reader`, `dataops_app` and administrators | old §9.1 | Retained and tightened (9.6). The **existing** recovery executor still runs on the application connection (EXISTING), which is not changed here | "Do not change the existing recovery workflow" |

### 9.3 Existing governed-execution capabilities found in the repository (EXISTING)

Inspected this revision (read only). The design reuses these and invents none.

| Capability | Where | What it does |
|---|---|---|
| Action allow-list and strict parameters | `app/recovery/actions.py` (`ACTIONS`, `validate_action`) | Exactly two actions exist: `rerun_pipeline` (`pipeline_id` literal of three pipelines) and `remove_injected_condition` (`scenario_key` literal of six). Models are `extra="forbid"`, frozen, strict. Unknown action or parameters → `ActionRejected` |
| Executor with independent verifier | `RecoveryExecutor` | `check_precondition` (read only), `execute`, `verify` re-reads state. `rerun_pipeline` verifies the new run exists for that pipeline with status `success`. `remove_injected_condition` verifies the scenario is inactive and the tagged-row count fell by the injected count |
| Target restrictions | `assert_recovery_target`, `assert_live_target`, `PROTECTED_DATABASES` | Database name must end `_test`, must be on `RECOVERY_TARGET_ALLOWLIST` (`database` or `server/database`), is refused if in `{dataops_sim, master, model, msdb, tempdb}`, ambiguity refuses, and the live database is re-asked from the server immediately before acting |
| Deterministic risk policy | `app/recovery/risk_policy.py` (`risk-policy-v1`) | LOW: `rerun_pipeline` for `order_validation`/`reporting_prep`. HIGH: `rerun_pipeline` for `order_ingestion`, and `remove_injected_condition`. Anything else UNKNOWN (denied). Model output is never an input |
| Low-risk autonomy | `RiskPolicy`, `RecoveryWorkflow._maybe_authorise_by_policy`, `ApprovalService.authorise_by_policy` | OFF unless `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` is true. LOW only, requires an actionable report with cited evidence, **at most one automatic authorisation per incident, action and target**. The policy authorisation is bound, sealed, expiring and single-use exactly like a human approval, and the principal is `policy:risk-policy-v1` |
| Approval binding, seal, expiry, single use | `app/recovery/approvals.py` | `binding_digest` = SHA-256 of canonical JSON of `{v, incident_id, action_type, parameters, target, evidence_refs (sorted), report_status}`; HMAC-SHA256 seal under a server key (≥32 bytes) over request, digest, approver, decided_at, expires_at, decision; TTL default 30 minutes, maximum 24 hours; consumption is one conditional `UPDATE … WHERE status='approved' AND expires_at>now AND ledger_decision_entry IS NOT NULL AND binding_digest=…` |
| Approval revalidation | `ApprovalService.check` | Recomputes the digest, re-validates the action against the current allow-list, checks expiry, verifies the seal, requires the decision to be recorded in the ledger, re-checks the approver's current permission (or that the policy still permits), and refuses if a `TERMINAL` ledger entry was written after the request (suspension) |
| Execution idempotency and claim | `idempotency_key`, `claim_execution`, `finish_claim`, `mark_claim_uncertain`, `open_claim_for_key`, `release_uncertain` | Key derived from `(incident_id, action_type, parameters, target)`; an open or uncertain claim blocks a repeat |
| VSL gates | `app/governance/workflow.py` (`GovernedActionService`), `gates.py`, `policy.py` | `guard_suspension → guard_allowlist → guard_prenode → execute_action`, each gate before the node it guards; policy built with `build_policy(RECOVERY_ACTIONS)`; PreNode preconditions include actionable report status, cited and known evidence, `evidence-policy-v1`, and a valid approval. A ledger or gate error ends as `governance_error`: nothing executes |
| Runner order | `RecoveryRunner.execute` | (1) write `recovery_attempt` and read it back after a chain verify, (2) suspension re-check, (3) read-only precondition, (4) atomic single-use consumption with full revalidation, (5) execute, write the VSL action record, verify the postcondition independently, (6) write the result record. Outcomes `executed`, `blocked`, `failed`, `verification_failed`, `uncertain`, `succeeded_unrecorded`. Nothing is retried automatically |
| Escalation | runner `_escalate` | `verification_failed` and `uncertain` record a design-only compensation plan and a `recovery_escalated` entry; compensation is **never executed** |
| Ledger | `GovernanceRecorder` | Hash-chained entries linked by `caused_by`; `write_action` evidence lets `VerbaLedger.enforcement` judge before/after action order |
| Request/decision API | `RecoveryService.request`, `.decide`, `.resume` | `request` creates a recovery and starts the workflow, never executes unless policy authorises. `decide` relays a human decision to `approve`/`reject`, then calls `resume` in the same request |
| Restart safety | `RecoveryService.reconcile`, `reconcile_all` | A recovery stuck in `resuming` with a spent approval becomes `recovery_uncertain` and is escalated, never retried |

**Verified semantics that this design must preserve:**

1. **Approval executes inline.** `POST /approvals/{id}/decision` calls `RecoveryService.decide`, which calls `ApprovalService.approve` and then `resume` in the same request, so an accepted approval runs the action in that request. Approval and execution are **not** separate endpoints. The Governance & Approvals UI must say so (a Phase 2 copy correction, UI work).
2. **Policy authorisation also executes inline.** For a LOW request with the policy flag on, `RecoveryWorkflow.start` authorises by policy and resumes immediately; the caller of `request` sees the outcome.
3. **`ActionSpec.risk` is not the policy class** (see 9.7).
4. **Existing recovery uses the application connection.** `container.py` builds the executor's `SimulationService` from `make_engine(settings)`, i.e. the normal application login. It is not a dedicated writer identity.
5. **No generic write capability exists.** `SimRepository` write methods are domain specific (`insert_orders`, `save_run`, `save_scenario`, `delete_scenario_rows`, `set_sim_now`, `seed`, `wipe`). There is **no** generic update, insert or delete service, **no** data-quality remediation service beyond scenario restore (searched; none found), and **no** batch-reprocess action (`run_pipeline` accepts a `batch_date`, but no action exposes it and idempotency for `order_ingestion` is documented as not proven).
6. **The proposal path is narrow.** `suggest_recovery` proposes only `remove_injected_condition`; `rerun_pipeline` is requested explicitly.

### 9.4 Evaluation of the candidate write tools and the MVP set

| Candidate | Existing service to call | Decision | Reason |
|---|---|---|---|
| `retry_pipeline` | `RecoveryService.request(explicit=("rerun_pipeline", …))` and the whole existing governed path | **MVP-1** | Fully supported today; no new write path, no new identity |
| `execute_data_quality_remediation` | `RecoveryService.request(explicit=("remove_injected_condition", …))` | **MVP-1**, catalogue version 1 contains **one** entry (restore a simulated failure scenario) | The only remediation that exists. New catalogue entries are PROPOSED, one at a time, each with its own design, classifier rule and verifier |
| `apply_database_update` | none (NEW `WriterExecutor` behind the same governed runner) | **MVP-2**, behind additional gates and an initially **empty** target allow-list | The only way to give the agent a new typed database write. Needs the writer identity, so it is separated from the delegating tools |
| `get_operation_status` (read-only) | `GET /recoveries/{id}` data (`RecoveryService`, store reads) | **MVP-1** | The agent must report what happened; verification stays a backend job |
| `insert_database_record` | none | **Deferred** | No use case in the repository (inserting rows is what pipelines do, under their own governance); widest schema and constraint surface; needs a per-table validated schema catalogue |
| `delete_database_record` | none (the existing `delete_scenario_rows` is private to scenario restore) | **Deferred, disabled by default** (assessment in 9.4.1) | Highest blast radius; no demonstrated need |
| `reprocess_pipeline_batch` | `SimulationService.run_pipeline(pipeline_id, batch_date)` exists but is not an action | **Deferred** | Needs a new `ActionSpec` with a batch-date parameter, a proof of idempotency (documented as not proven for `order_ingestion`) and a count-based verifier |
| `verify_database_change`, `verify_pipeline_execution` | verifiers inside `RecoveryExecutor.verify` (EXISTING for the two actions) | **Not agent tools in the MVP** | Verification must not be something the LLM asks for or can skip. It is a backend step that always runs; its result is read through `get_operation_status`. Pipeline outcome can also be cross-read with the existing `get_pipeline_status` |

**Recommended MVP write-tool list:** `retry_pipeline`, `execute_data_quality_remediation`, `apply_database_update` (MVP-2, gated), plus the read-only `get_operation_status`.

**MVP-1 introduces no new database write path.** It places a typed, schema-checked, tool-shaped door in front of the existing governed recovery path. MVP-2 is the only part that adds a new write path and a new identity.

#### 9.4.1 Assessment of deletion (not enabled)

Deleting rows is classified by its real impact: by exact keys, on an allow-listed `_test` table, with a retained before-image, bounded rows → HIGH (mandatory approval). Without exact keys, unbounded, cascading, on a protected, non-allow-listed or non-`_test` database, or touching ledger/approval/operations stores → **CRITICAL (blocked)**. Disabled by default; enabling requires its own design review, writer-identity DELETE grant on named tables only, and a separate approval.

### 9.5 The separate `dataops-writer` server

#### 9.5.1 Shape (PROPOSED)

| Property | Design |
|---|---|
| Package and process | New package (for example `app/mcp_writer/`), run as its own stdio child process. Separate from `dataops-diagnostics` and `dataops-ecommerce-diagnostics`. The two existing servers and their 19 tools are not modified, keep their annotations, middleware and tests |
| Who may start it | Only the agent runner, from a fixed module allow-list that now has three entries, **only when the writer gate (9.5.3) is open** |
| Who may discover it | Only the DataOps Agent's write registry. Verba has no MCP client; the writer's tool names are not in Verba's registry |
| Server name | `dataops-writer` |
| Credentials | **The model-facing process holds no database credential and no writer identity.** It forwards typed proposals to the backend |
| Tools | `retry_pipeline`, `execute_data_quality_remediation`, `apply_database_update` (all `read_only_hint=false`, `destructive_hint` set per tool, `idempotent_hint=false`), and `get_operation_status` (read-only annotated) |
| Annotations | Honest: write tools are never annotated read-only. The agent client therefore needs a separate write-registry Toolbox mode that approves named write tools (the existing Toolbox correctly refuses non-read-only tools, so the read registry cannot accidentally pick them up) |
| Unknown arguments | Rejected by the same middleware pattern as the read servers (re-used or copied, PROPOSED) |

#### 9.5.2 Two components, one package (design APPROVED by decision D10, implementation PROPOSED)

1. **`dataops-writer` MCP server (model-facing).** Typed tools; no credentials. Each handler submits a proposal to the **Governance Gateway** and returns the operation state.
2. **Writer executor (privileged, not model-facing, not MCP-discoverable).** A separate local process running as the dedicated writer identity. It exposes **no tool a model can see**; it accepts exactly one internal request, `execute(grant, typed_operation)`, only from the backend. Needed only for MVP-2 (`apply_database_update`).

*Identity of the executor (decision D11):* it runs as a dedicated Windows service identity, subject to least-privilege verification and technical feasibility (see 14.4, questions F1–F3). *Rejected alternative:* one process that both exposes tools and holds the writer credential. That puts a database write credential in the process the model talks to, so a bug in schema validation would sit one step from a write. Splitting costs one more local process and an internal interface.

The **Governance Gateway** is a backend component inside the existing API process (PROPOSED internal endpoints, loopback only). It uses the existing `RecoveryService`, `ApprovalService`, `GovernedActionService`, `GovernanceRecorder` and store; it adds an `OperationService` only for new action types. **All governance state (approvals, ledger, risk decisions) stays in the API process and is never delegated to the writer.**

How a call is authorised end to end (identity never comes from the model):

1. `ToolPolicy` (Section 7.5) takes the caller identity from the trusted authentication context, re-checks live permissions, and attaches a **delegation token** the model never sees (PROPOSED: signed by a server-held key, bound to caller, conversation, turn, tool and argument digest, valid about 60 seconds).
2. The writer MCP server forwards `(tool, args, token)` to the gateway over loopback. The gateway verifies the token, **re-resolves live permissions itself**, and applies steps 3–8 of the lifecycle in 9.8.
3. For delegating tools the gateway calls the existing `RecoveryService` in-process. For `apply_database_update` it creates an operation, and on authorisation hands a single-use **execution grant** (sealed, bound to the operation digest, expiring) to the writer executor.
4. The executor verifies the seal, expiry and that the typed operation it received digests to the grant, asks the gateway to atomically begin the claim (only one caller succeeds), performs the write, and returns the result. It never writes the ledger or touches approvals.
5. The backend then runs the independent verification (9.8, step 12) and records everything.

Introducing the delegation token, the gateway credential and the grant seal key means **new secrets**. They are design items only; creating any credential needs a separate approval (decision D18).

#### 9.5.3 Enablement gates (PROPOSED, all must hold, fail closed)

| Gate | Condition | Today |
|---|---|---|
| GW1 Writer identity | Dedicated identity exists, verified least-privilege, cannot reach other databases | **UNVERIFIED / does not exist** |
| GW2 Recovery targets | `RECOVERY_TARGET_ALLOWLIST` configured with explicit `_test` databases and the live check passes | Configuration-dependent (EXISTING mechanism) |
| GW3 Approvals | Signer key ≥32 bytes configured, authenticator not deny-all | Configuration-dependent (EXISTING) |
| GW4 Ledger | Ledger opens and verifies before each execution | EXISTING check in the runner |
| GW5 Governance state | Not suspended | EXISTING check |
| GW6 Policy | Action is in the VSL allow-list and the risk policy version is pinned | EXISTING for two actions, PROPOSED for new |
| GW7 Authentication | Real verified identity for approvers. The only authenticator is a local development token verifier that **refuses to load when `APP_ENV=production`** | **Not met for production** (risk R4) |
| GW8 Tests | The write-path tests in Section 12.2a pass | Not written |
| GW9 Explicit approval | The user approves enabling the writer in a given environment | Not given |

With any gate closed the write registry is empty (the agent is offered read tools only) and the model is told once that write operations are unavailable and why, in one fixed sentence.

### 9.6 Database identity and target restrictions

| Requirement | Design |
|---|---|
| Dedicated writer identity | A new least-privilege principal, **only for new typed writes** (MVP-2). **Approved (D11): a dedicated Windows service identity**, subject to least-privilege verification and technical feasibility (14.4). It is never created in this phase |
| `dq_reader` | Remains read-only and **never** becomes a writer. It is Ecommerce-only and its guard refuses `dataops_sim` access by design |
| `dataops_app` | **Must not be reused** as the writer identity |
| Administrator identities | Never used as an agent writer |
| Permissions | Only what the approved operations need: SELECT and column-level UPDATE on explicitly listed tables of explicitly listed `_test` databases. No INSERT, DELETE, DDL, `db_owner`, CONTROL, impersonation or access to other databases until separately approved per tool |
| Allow-lists | `WRITE_TARGET_ALLOWLIST` (PROPOSED): database key, schema.table, permitted columns with types, key column, max rows, reversibility flag. Enforced three times: backend validation, executor, database grants. Fail closed. Initially **empty** |
| Production | Protected. Only `_test` names that are explicitly allow-listed. `PROTECTED_DATABASES` (`dataops_sim`, system databases) and the Ecommerce database are never targets. The existing recovery allow-list and protected checks are **not weakened or replaced**; the writer applies them in addition |
| Verification identity | The independent read path needs a read-only principal that can see the allow-listed tables. `dq_reader` cannot (it must not reach the simulation databases). Options: the application connection used read-only through the existing `ReadOnlyRepo`, or a new read-only verifier identity. **Approved (D13): a dedicated read-only verifier for MVP-2** (a separate identity from the writer, `dq_reader` and `dataops_app`, SELECT only on the allow-listed tables). Feasibility in 14.4. For MVP-1 the existing recovery verifiers (which use the recovery path's own repository) are unchanged |
| Creating the identity or grants | **Requires separate approval.** The exact SQL (CREATE LOGIN/USER, column-level GRANT) will be shown before any such action in a later implementation phase. Nothing here runs SQL |
| Existing recovery path | Continues to run on the application connection (EXISTING). **Approved (D14): unchanged for now.** Moving it to the writer identity is FUTURE and deliberately not done. Transitional use and restrictions are recorded in 9.6.1 |

#### 9.6.1 Transitional use of `dataops_app` by the existing recovery path (decision D14)

The existing recovery execution path stays **unchanged for now**. This is documented as a transitional exception, not a precedent:

* **What it is (EXISTING):** `container.py` builds the recovery executor's `SimulationService` from `make_engine(settings)`, the normal application connection. Under the documented least-privilege model that login can SELECT every simulation table, INSERT into `orders, order_items, pipeline_runs, validation_results, incident_records, scenario_activations`, UPDATE `sim_state, scenario_activations`, and DELETE from `orders, order_items`; it cannot run DDL and is not `db_owner`.
* **Restrictions that continue to apply (EXISTING):** only the two allow-listed actions; strict parameter models; the target must end `_test`, be on `RECOVERY_TARGET_ALLOWLIST`, avoid `PROTECTED_DATABASES`, and pass the live database check immediately before acting; approval binding, single use and revalidation; VSL gates; independent verification; no automatic retry.
* **What it must not become:** the model for new writes. New typed writes use only the dedicated writer identity. `dataops_app` is never the writer, and no new write is added to the recovery path under `dataops_app`.
* **Exit:** moving this path to the writer identity is FUTURE and needs its own approval and design review.

### 9.7 Risk-based autonomy (deterministic, in code)

#### 9.7.1 Classes

| Class | Behaviour | Existing? |
|---|---|---|
| **LOW** | Execute automatically after deterministic policy and VSL checks (policy authorisation, no human) | EXISTING (class and mechanism; mechanism off by default) |
| **MODERATE** | Execute automatically **only if the approved policy table marks that exact rule `auto_permitted`**; otherwise request human approval. MVP default for every MODERATE rule: not auto-permitted | PROPOSED (new class) |
| **HIGH** | Mandatory human approval | EXISTING (class) |
| **CRITICAL** | **Blocked by default.** No approval request can be created for it, and an ordinary approval can never lift it. Changing it needs a versioned policy change released through the governance change process, not a runtime approval | PROPOSED (new class) |
| **UNKNOWN** | Refused | EXISTING |

#### 9.7.2 Concrete examples

| Class | Example | Rule |
|---|---|---|
| LOW | `retry_pipeline` for `order_validation` or `reporting_prep` (writes only a run record, validation rows, log and clock) | R1 (EXISTING) |
| MODERATE | `apply_database_update` of one non-key column on 1–5 exact keys in an allow-listed `_test` table, `expected_before` supplied and matching, entry marked reversible (before-image kept) and idempotent | R4 (PROPOSED), not auto-permitted in the MVP |
| HIGH | `retry_pipeline` for `order_ingestion` (inserts orders, idempotency not proven); `execute_data_quality_remediation` restoring a scenario (deletes injected rows or shifts the clock); `apply_database_update` on an entry flagged not reversible, or above the MODERATE row bound but within the hard cap | R2, R3 (EXISTING), R5 (PROPOSED) |
| CRITICAL | Any write to a protected, non-`_test` or non-allow-listed database or table; changing a key column; no exact keys or an unbounded `WHERE`; rows above the hard cap; any DDL, permission or schema change; any operation touching ledger, approval or operations stores; deletion without exact keys | R6 (PROPOSED) |
| UNKNOWN | An action type or parameter shape the classifier does not recognise | existing `unknown_action` |

Illustrative table and column names are deliberately not chosen here. `WRITE_TARGET_ALLOWLIST` is kept **empty** during initial implementation (D12 approved). The first entry is a later, separately approved decision.

#### 9.7.3 The agent can never lower a risk class

* Risk is computed by code from the **validated** action type and parameters (and the target entry's flags), never from model text, confidence or any argument. No write tool schema has a `risk`, `approval`, `auto`, `policy` or `skip_*` field (test W-RISK-02).
* The class is derived **after** validation and **again at execution** (the existing approval `check` re-validates the action; the runner re-derives). A changed parameter changes the digest and the class.
* Prompt text cannot change classifier inputs: the classifier receives only the typed object.

#### 9.7.4 `ActionSpec.risk` versus the policy class (conflict documented and resolved)

| Aspect | Today (EXISTING) | Problem |
|---|---|---|
| `ActionSpec.risk` | static per action: `rerun_pipeline` = `medium`, `remove_injected_condition` = `high` | `rerun_pipeline` is `medium` here but LOW or HIGH by policy depending on the pipeline |
| Policy class | `classify(action_type, parameters)` → LOW/HIGH/UNKNOWN with rule id | Authoritative for autonomy, but not what the approval record and UI display |
| Stored/displayed risk | `ApprovalRecord.risk` is written from `ActionSpec.risk` | The approval screen can say "medium" for a request the policy treats as LOW or HIGH |
| Binding | the digest covers action, parameters, target, evidence and report status, **not the risk class or policy version** | Risk is derivable from the bound fields, but a later policy change would not invalidate an old approval |

**Resolution (PROPOSED, before integration):** `risk_policy.classify` becomes the **single** risk authority and is extended to the four classes plus UNKNOWN (`risk-policy-v2`), reproducing v1 results exactly for the two existing actions. `ApprovalRecord.risk` is set from the class at request creation. `ActionSpec.risk` stops being an authority (kept only as a non-decisive default description). A digest version 2 adds `risk_class` and `policy_version` so a policy change invalidates old approvals. The UI shows the class and rule id (UI work). These are changes to approval code and tests, so they need their own approval and must keep the existing approval, recovery and risk tests unchanged unless a documented conflict is approved (the standing rule against editing tests to make them pass).

### 9.8 Mandatory governed execution lifecycle

Both paths use the same lifecycle. Column "Today" says what the repository already does.

| # | Step | Component | Today (status) |
|---|---|---|---|
| 1 | Investigation completed, evidence available | Investigation store, report status `issue_identified`, cited evidence | EXISTING: recovery request refuses without a completed investigation (`409 no_completed_investigation`); PreNode requires actionable report and cited, known, fresh evidence (`evidence-policy-v1`) |
| 2 | DataOps Agent proposes a structured operation | Write-registry tool call → gateway | PROPOSED (the tool door); the proposal object (`ProposedRecovery`) is EXISTING |
| 3 | Backend validates operation and every parameter | `validate_action` (strict models, default deny); for new actions, target-allow-list entry validation | EXISTING for 2 actions, PROPOSED for new |
| 4 | Deterministic risk classification | `risk_policy.classify` | EXISTING (v1), PROPOSED (v2, four classes) |
| 5 | VSL PreNode, invariant, authorisation | `GovernedActionService`: suspension invariant, allow-list invariant, PreNode, authorisation record | EXISTING |
| 6 | Approval request when the policy requires it | `ApprovalService.create_request` (bound, TTL, ledger request entry) | EXISTING |
| 7 | Human reviews the exact action in Governance & Approvals | UI and `GET /approvals/{id}`; decision via `POST /approvals/{id}/decision` | API EXISTING, UI is later work. **Approving executes inline** (see 9.3) |
| 8 | Backend revalidates approval, identity, permissions, target, parameters, expiry, governance state | `ApprovalService.check`, per-call permission re-check, runner precondition with live target check | EXISTING for approvals and target; PROPOSED for per-call permission re-check at the gateway |
| 9 | Atomic single-use approval claim | `consume` (conditional UPDATE) and `claim_execution` keyed by the idempotency key | EXISTING |
| 10 | Execute through the writer identity | Existing executor (existing actions, application connection) or `WriterExecutor` (new actions, writer identity) | EXISTING / PROPOSED |
| 11 | Transaction, concurrency, idempotency | Existing claim and attempt record; for new writes: one transaction, row locks, `expected_before`, rowcount check, per-target single in-flight operation | PROPOSED for new writes |
| 12 | Independent verification of the intended effect | `RecoveryExecutor.verify` re-reads state (existing actions); for new writes a separate read-only connection re-reads and compares | EXISTING / PROPOSED |
| 13 | Record success, failure or uncertain outcome | Runner statuses, `finish_claim`, recovery store `verified_outcome` | EXISTING |
| 14 | Full evidence chain in VerbaLedger | `recovery_attempt`, gate records, authorisation, action record, result, escalation, all linked by `caused_by` | EXISTING for existing actions; PROPOSED for new action types |

#### 9.8.1 Rules that follow

* **Binding:** approval is bound to the exact action, target, parameters, evidence and report status through the digest (plus risk class and policy version after digest v2). **Any change to the proposal changes the digest and invalidates the approval.** Approvals expire (default 30 min, max 24 h) and are single use.
* **No automatic retry after an uncertain outcome.** A consumed approval is never reusable; an open or uncertain claim blocks repeats; a person must release it.
* **Governance suspension blocks all protected writes** (invariant, runner re-check, and the `TERMINAL`-since-request check in approval revalidation).
* **Verification failure or an uncertain outcome escalates to a person.** Compensation is a plan only and is never executed.
* **Approval is not a substitute for database permissions.** An approved operation still fails if the executing identity lacks the grant, and the database grants are narrower than the allow-list.
* **The ledger or governance service failing prevents protected execution** (gate `governance_error`, runner "ledger not verified before execution").

#### 9.8.2 The three paths

| Path | When | What happens |
|---|---|---|
| Autonomous | LOW, or MODERATE with the rule `auto_permitted`, policy flag on, actionable cited evidence, within the per-incident automatic limit | Proposal → validate → classify → request → **policy authorisation** → revalidate → claim → execute → verify → ledger, no human. Runs inside the request (existing behaviour) |
| Human-approved | HIGH, MODERATE not auto-permitted, LOW beyond the automatic limit | Same until step 6, then the request waits in `awaiting_approval`. A person with the action's approve permission decides. Approve → revalidate → claim → execute → verify in the same request |
| Blocked | CRITICAL, UNKNOWN, closed gate | Refused before any approval request. Recorded; nothing executes |

### 9.9 Tool contract and safety requirements

Every write tool must meet each row. "Today" shows the existing precedent.

| Requirement | Design | Precedent |
|---|---|---|
| Strict typed parameters | Pydantic models, `extra="forbid"`, frozen, strict; enumerations are literals | `RerunPipelineParams`, `RemoveInjectedConditionParams` |
| Unknown arguments rejected | Server middleware and client schema check | `_RejectUnknownArguments`, `Toolbox.validate_arguments` |
| Operation and target allow-lists | Action registry, `WRITE_TARGET_ALLOWLIST`, recovery target allow-list; model chooses an **entry id**, never a database, table, connection or SQL | `ACTIONS`, `RECOVERY_TARGET_ALLOWLIST` |
| Server-side validation | Backend revalidates everything; the writer's checks are not trusted by the backend and vice versa | `validate_action`, `ApprovalService.check` |
| Bounded rows and time | `apply_database_update`: 1–5 keys for MODERATE, hard cap 25 (above is CRITICAL), execution budget 30 s with a 5 s lock timeout and a statement timeout (approved initial limits, decision D21). Pipeline retry is one pipeline run | none for writes |
| Expected-before values | **Required** for every updated column and key (`expected_before`); any mismatch aborts with nothing changed | PROPOSED |
| Transaction handling | One transaction per operation; commit only if the rowcount equals the key count | PROPOSED |
| Idempotency keys | Derived server-side from the validated operation, never supplied by the model | `idempotency_key` |
| Concurrency protection | Single-use approval claim, execution claim, row locks and one in-flight operation per target | `claim_execution`, PROPOSED locks |
| Structured results | Every outcome is a value with a status vocabulary; no exception text, SQL or connection detail | runner statuses |
| Independent verification | Backend re-reads on a separate read path; the writer's success is never trusted | `RecoveryExecutor.verify` |
| Audit evidence | One ledger chain per operation plus a tool-call audit row (Section 11.7) | recorder, `caused_by` links |

#### 9.9.1 Tool specifications

**Tool 1 `retry_pipeline`** — EXISTING backend, PROPOSED door (MVP-1)

| Field | Specification |
|---|---|
| Purpose | Request a governed re-run of one failed pipeline for the current batch |
| Input | `incident_id` (string, `^[A-Za-z0-9_.-]{1,64}$`), `pipeline_id` (literal `order_ingestion`, `order_validation`, `reporting_prep`). No other fields; no idempotency key, risk, approval or target field |
| Output | `{operation_id (= recovery_id), status, execution_status, verified_outcome (verified, not_verified, unknown, not_applicable), approval_request_id or null, authorisation (policy, human_pending, none), risk_class, risk_rule, reasons[], ledger_entry_ids[]}` mirroring the existing recovery row |
| Calls | `RecoveryService.request(incident, investigation, requested_by, explicit=("rerun_pipeline", {...}))`; the same as `POST /incidents/{id}/recoveries`; needs a completed investigation |
| Targets | The simulation database behind the recovery engine, only a `_test` name on `RECOVERY_TARGET_ALLOWLIST`. If recovery is unavailable (`recovery_target_unavailable`, for example `DB_NAME` is `dataops_sim`) the tool returns `unavailable` |
| Permissions | `recovery:request`, `investigation:run` (operator role). Approval, when needed: `approval:decide` plus `recovery:approve:rerun_pipeline` (recovery_approver or recovery_admin) |
| Risk | LOW for `order_validation`, `reporting_prep` (R1). HIGH for `order_ingestion` (R2) |
| Human approval | Mandatory for HIGH. For LOW only when the policy flag is off, the evidence is not actionable, or the one-per-incident automatic limit is used |
| VSL | Existing gates, PreNode, authorisation record, runner re-checks and `write_action` evidence |
| Execution and verification | `SimulationService.run_pipeline`; verifier re-reads the run (right pipeline, status `success`) |
| Failure and uncertain | As existing statuses. `failed` and `blocked` happened before any effect. `verification_failed` and `uncertain` escalate to a person and are never retried |

**Tool 2 `execute_data_quality_remediation`** — EXISTING backend, PROPOSED door (MVP-1)

| Field | Specification |
|---|---|
| Purpose | Request a predefined, deterministic remediation from a **catalogue**. Catalogue v1 has one entry |
| Input | `incident_id`, `remediation_id` (literal; v1: `restore_failure_scenario`), `scenario_key` (literal of the six scenario keys) |
| Output | Same shape as Tool 1 |
| Calls | `RecoveryService.request(explicit=("remove_injected_condition", {"scenario_key": …}))` |
| Targets | The same recovery target as Tool 1; removes the injected rows of one simulated scenario or shifts the clock back |
| Permissions | `recovery:request`, `investigation:run`; approve: `recovery:approve:remove_injected_condition` (recovery_admin only today) |
| Risk | HIGH (R3). Human approval mandatory |
| VSL, execution, verification, failure | As Tool 1; verifier checks the scenario is inactive and the tagged-row count fell by the injected count |
| Extension rule | Each new catalogue entry is a new action with its own parameter model, classifier rule, executor step, verifier, tests and approval. No entry may accept free-form conditions or SQL |

**Tool 3 `apply_database_update`** — PROPOSED (MVP-2, behind gates GW1–GW9)

| Field | Specification |
|---|---|
| Purpose | Update explicitly permitted columns of explicitly identified rows in an allow-listed test table |
| Input | `incident_id`; `target_id` (literal drawn from `WRITE_TARGET_ALLOWLIST`, which fixes database, table, key column and permitted columns); `keys` (1–25 exact key values of the entry's key type; the schema bound is the hard cap, the classifier decides the class); `set` (mapping of permitted column to a typed new value); `expected_before` (mapping per key of column to the value that must currently be there). No database, table, column outside the entry, SQL, filter expression or `WHERE` text |
| Output | `{operation_id, state, risk_class, risk_rule, authorisation, approval_request_id or null, rows_matched, rows_changed, verification: {status: verified / not_verified / unknown, checks[]}, ledger_entry_ids[], reasons[]}` |
| Calls | NEW: gateway `OperationService` → existing `ApprovalService`, `GovernedActionService`, `RecoveryRunner`-style runner → NEW `WriterExecutor` over the internal grant interface |
| Targets | Only allow-listed `_test` databases, tables and columns. Initially none, so the tool is `disabled` |
| Permissions | `recovery:request`, `investigation:run`; approve: a new `recovery:approve:apply_database_update` mapped to `recovery_admin` only (restricted to `recovery_admin` by approved decision D17; the `ROLE_PERMISSIONS` code change is **not made here** and happens only in an approved implementation step) |
| Risk | MODERATE (R4) or HIGH (R5) or CRITICAL (R6) per 9.7.2. MODERATE is not auto-permitted in the MVP, so every execution needs a human approval until a rule is explicitly marked |
| VSL | New action type added to the VSL allow-list (`build_policy(RECOVERY_ACTIONS)` equivalent); all existing gates and PreNode apply |
| Execution | Single transaction as the writer identity: lock exactly the keyed rows, compare `expected_before`, parameterised `UPDATE` of permitted columns, require rowcount equal to the key count else roll back, store the before-image for the operation record |
| Verification | Separate read-only connection re-reads the rows by key: target columns equal the intended values, other columns equal the before-image, the table row count is unchanged |
| Failure and uncertain | Before-value or rowcount mismatch → rollback, `failed`, nothing changed. Any error after commit began, or a lost response → `uncertain`: claim stays open, **no automatic retry**, escalate to a person with the before-image |

**Tool 4 `get_operation_status`** — read-only, PROPOSED (MVP-1)

| Field | Specification |
|---|---|
| Input | `operation_id` (one identifier) |
| Output | Lifecycle state, risk class and rule, approval status (never the approval credential), execution status, verification result, escalation flag, ledger entry ids |
| Calls | Read of the recovery row and approval summary (no `reconcile`, which can write; it reports a `resuming` row as "state may be stale") |
| Permissions | `investigation:run` and `recovery:read` |
| Registry | In the write registry's server only because the two existing diagnostic servers must not gain tools. It is annotated read-only |

### 9.10 Never exposed (any registry, either agent)

`execute_sql`, `run_query`, `execute_script`, `run_shell_command`; arbitrary file or network access; any generic database mutation tool; any tool that accepts a database name, connection string, arbitrary table or column, SQL fragment or filter expression; approval, rejection, cancellation, claim-release or consumption tools; any tool that clears a governance suspension, re-enables automation or modifies VSL policy, risk policy or allow-lists; developer mutation scripts (`scripts/db_*`, seed, reset, wipe) as tools; any tool that changes retention or deletes ledger evidence.

### 9.11 Verba isolation for writes

Verba's seven tools and forbidden-access list (Section 5.4) are unchanged. In addition: the write registry's tool names do not appear in Verba's registry; the Verba package may not import `app.mcp_writer`, the gateway client or any recovery/approval **write** method; Verba cannot start or discover `dataops-writer`; and it receives no delegation token or grant.

### 9.12 Uncertain outcomes and failures

| Situation | Effect on data | Result | Next |
|---|---|---|---|
| Rejected by validation, classifier, gate, allow-list | None | `blocked`/refused, recorded | Person may re-propose differently |
| CRITICAL or UNKNOWN | None | Refused, no approval request | Needs a governed policy change |
| Approval missing, expired, altered, already used, seal invalid | None | `approval_not_usable`/denied | New request and new decision |
| Precondition or live-target check fails | None | `failed` | Fix and re-request |
| Ledger or governance unavailable | None | `governance_error` | Fail closed |
| Executed, postcondition not met | Wrong or partial | `verification_failed` | Escalate, compensation plan only |
| Exception or crash during or after the effect | Unknown | `uncertain`, claim stays open | Escalate, **never retried** |
| Executed, verified, result record not written | Correct | `succeeded_unrecorded` | Reported honestly, not as success |
| Writer or gateway unavailable | None | `unavailable` | No fallback route |

---

## 10. Ecommerce restrictions

### 10.1 Distinguishing verified from proposed

| Statement | Status |
|---|---|
| Eight Ecommerce tools exist, are read-only, counts-only and typed | **EXISTING** (read in code) |
| Every call verifies database, Windows account `<machine>\dq_reader`, read-only permissions, no access to `dataops_sim`, and refuses otherwise | **EXISTING** (code); environment result **UNVERIFIED** |
| `dq_reader` exists with the needed permissions on this machine | **UNVERIFIED** |
| The MCP process can run as `dq_reader` | **UNVERIFIED** (the Ecommerce server "runs as whatever Windows account started it") |
| The FastAPI process can reach Ecommerce through `dq_reader` | **UNVERIFIED and must not be assumed**. The API runs as the normal user; the guard refuses any other login. |
| All nine Ecommerce tables exist | **UNVERIFIED** (`ecom_customers`, `ecom_category_translation` were reported missing) |
| Windows account password configuration is acceptable | **UNVERIFIED** (earlier output showed "password required: No" and a December 2026 expiry; no fix has been approved) |
| The Database Explorer's Ecommerce source is available to the API | Limited: `reader_only`, refuses any login other than `dq_reader`; **no fallback** |

### 10.2 Rules until verification is complete (PROPOSED)

1. Ecommerce tools are **registered but disabled** (`ECOMMERCE_TOOLS_ENABLED` default off). With the flag off the DataOps agent is offered the 11 simulation tools only and the Ecommerce profile is not selectable.
2. **No database permission is broadened.** No `GRANT`, `REVOKE`, `CREATE LOGIN/USER` or `ALTER LOGIN` is run or proposed to make the tools work without first showing exact SQL and obtaining approval.
3. **No alternative identity, no bypass.** The normal Windows account, `dataops_app` or an administrator is never a substitute for `dq_reader`. The whole application is never run as `dq_reader`. The guard and `evaluate_identity` are not weakened.
4. **Process separation, if later enabled.** The only designed way to reach Ecommerce is the Ecommerce MCP server process started as `dq_reader` (or an isolated Explorer-only API process started as `dq_reader`), never the main API process. Designing that launch mechanism, and the credential handling for it, is an open decision (D2) and needs its own approval.
5. **Enable only after evidence.** The gate opens only when a verification run produces the exact output the guard expects (the Run A / Run B diagnostics that are still outstanding) and the user approves.
6. **Fail closed in chat.** If the gate is closed or the guard refuses, the agent says that Ecommerce diagnostics are unavailable and why in one safe sentence, offers the simulation tools where relevant, and does not retry with another route.
8. **The Ecommerce database is never a write target.** It is not on any write allow-list, `dq_reader` never writes, and no write tool accepts an Ecommerce target. Enabling or verifying Ecommerce reads does not enable any write.
7. The Database Explorer's Ecommerce source and the Ecommerce MCP tools are separate mechanisms with the same identity requirement; enabling one does not enable the other.

### 10.3 Current limitations to document in the UI and reports

Ecommerce results are counts of findings, not root causes; late delivery is a business signal not corruption; duplicate `review_id` groups are a pending investigation; the historical dataset has no freshness verdict; results are incomplete when `ECOM-PARTIAL` or `ECOM-TIMEOUT` is present.

---

## 11. Security and failure handling

### 11.1 MCP server authentication and process boundaries

| Topic | Design |
|---|---|
| Transport | stdio only (EXISTING). Servers never listen on a network port. A test asserts neither server module opens a socket or binds a port. |
| Authentication | None at protocol level (EXISTING). The security boundary is that the server is a **child process** started by the agent runner with a fixed module name from the profile (`default_server_params(profile.server_module)`), over an inherited pipe. |
| Who may start a server | Only the agent runner, from a fixed allow-list of two module names. The model cannot supply a command, path or argument. |
| Environment | The child inherits the parent's environment (including database settings). Servers must not log or return any setting value. PROPOSED: pass an explicit minimal environment to children. |
| Identity of the process | Simulation server: the normal application connection. Ecommerce server: whichever Windows account started it, then verified per call. |
| Lifetime | Child is stopped when the Toolbox context exits, also on failure (EXISTING tests). |
| Stdout | Protocol only; logs to stderr (EXISTING). |

What this does **not** protect against: another local process that can launch the module itself. That is outside this design and is acknowledged as risk R3.

### 11.2 Tool discovery restrictions

Discovery is read-only metadata. The client keeps only approved, read-only-annotated tools; the schema it validates against is the one it discovered, and the registry's pinned `schema_version` must match or the tool is treated as `missing`/`incompatible` (PROPOSED) rather than called.

### 11.3 Input schema validation

Two layers: the agent client validates against the discovered JSON Schema before the call (EXISTING, `jsonschema`), and the server validates again and rejects unknown arguments (EXISTING). Verba validates with Pydantic models. A model that proposes invalid arguments consumes the per-turn invalid-call budget (3, EXISTING) and then the turn stops calling tools.

### 11.4 Permission revalidation

Per call, identity taken from the trusted server-side authentication context (Section 7.5), fail closed (Section 7.3). Backend service checks remain independent and unchanged. A governance suspension blocks any future write tool; it never blocks reading the ledger to explain the suspension.

### 11.5 Prompt-injection protection

* Tool results are data. They are placed in the prompt inside a clearly delimited "evidence" block and never in a system or instruction position.
* Results pass `redact`/`safe_payload`; log lines and ledger payload strings are length-capped; `find_injection_markers` (7 pattern classes, EXISTING) runs over evidence text and a hit is flagged in the report and the evidence is down-weighted, never obeyed.
* The model cannot change registry membership, permissions, budgets or targets through any text. Tool arguments are re-validated deterministically, so "call tool X with Y" found inside a log has no effect unless the planner independently proposes a valid, permitted call.
* No tool result can request approval, execution, or a hand-off. Approvals and recoveries are created only by deterministic graph nodes from validated evidence (Phase 3 §4).
* Verba additionally never repeats ledger payload text as an instruction, and states uncertainty when a trace is `incomplete`.

### 11.6 Output size limits and timeouts

Limits in Sections 5.2, 6.1 and 6.3. An oversized or malformed result becomes `too_large`/`malformed_response`, is not retried automatically, and the agent reports that the evidence was unavailable.

### 11.6a `run_all_diagnostics` server-side deadline (PROPOSED, refinement R3, decision D5 approved)

**Decision.** `run_all_diagnostics` gets a proposed **50-second server-side execution deadline**; the agent's existing **60-second client timeout is kept**. The server answers with a structured timeout result (a new code such as `DIAG-TIMEOUT`, labelled incomplete, never a clean `ok`) by 50 s, so the client normally receives an answer before its own timer fires.

**A client timeout is not proof that server work stopped.** What the code does today (EXISTING, read in this phase):

* The simulation server runs each tool on a worker thread through `anyio.to_thread.run_sync(work)` with default settings. A Python thread cannot be cancelled, and by default anyio waits for the thread to finish before a cancellation takes effect, so cancelling or timing out the awaiting caller does **not** by itself stop the diagnostic work.
* For the simulation connection only the **login** timeout is set (`connect_args={"timeout": settings.db_login_timeout_seconds}`). No per-statement query timeout was found for it, unlike the Ecommerce path (30 s statement timeout).
* `run_all` executes up to seven sub-diagnostics in sequence, then reads the latest run's log (each log capped at 2,000,000 bytes).

Therefore this document does **not** claim that a deadline cancels the underlying database or diagnostic operations. **Limitation recorded:** with the existing synchronous operations a 50 s deadline can bound how long the *caller waits*, but cannot by itself bound how long a running statement or worker continues.

**Safe implementation approach (PROPOSED; to be verified, not assumed):**

1. **Cooperative deadline between steps.** Pass one monotonic deadline into `run_all`; check it before starting each sub-diagnostic and before the log read. If it has passed, stop starting new work and return the results gathered so far marked incomplete, listing the diagnostics that were not run (same idea as `ECOM-PARTIAL`).
2. **Bound each statement at the database layer** for the simulation read path (a driver/connection query timeout on the read connection, set so that the sum of the sequential steps plus margin fits the deadline). Whether the pyodbc/SQLAlchemy configuration on this stack can enforce it for every statement must be **verified by a test against a deliberately slow read** before it is relied on. If it cannot, record that as a limitation and keep step 3.
3. **Worker gate and caller-side bound (reuse the Ecommerce pattern).** Run the work on its own daemon thread behind a worker gate with a small capacity; the caller stops waiting at the deadline and receives the timeout result; the thread keeps its slot until it truly ends; when no slot is free the call is refused with a busy result and nothing starts. This is already implemented and tested for Ecommerce (`WorkerGate`, `run_in_worker`) and is the proven pattern; adopting it for the simulation server is an implementation task, not a design assumption.
4. **Read-only means abandoned work is harmless to data**, but not free: an abandoned worker still consumes a connection and a gate slot until it ends, so the gate capacity and the busy result are part of the design.
5. **Honest reporting.** Results and audit rows distinguish `completed`, `deadline_reached_partial`, `caller_stopped_waiting_work_may_continue` and `refused_busy`. The agent never states that the server "cancelled" the work unless a test has proven cancellation.

**Acceptance for this item (implementation phase):** tests that (a) a slow read makes the tool return the timeout result by about 50 s, (b) the gate slot is held until the worker actually ends, (c) a further call while the gate is full returns busy, (d) no result is delivered late into a later turn, and (e) whether statement-level cancellation works is determined by observation and documented either way. Test IDs T-TMO-01 to T-TMO-05.

### 11.7 Logging and audit requirements (PROPOSED)

For every tool call record: turn id, agent, tool name, schema version, caller identity (role labels, owner), an argument digest (not the argument values for free text), outcome code, duration, result size, truncation flag, and the per-call permission decision. Never log secrets, connection strings, driver text, raw ledger payloads or Ecommerce record values (there are none). The audit rows are stored with the turn (`agent_turns`, Phase 3 §7). Denials and refusals are logged as events, not hidden. Server stderr logs keep the existing `app.mcp_server` / `app.ecommerce` loggers and remain free of exception messages that contain connection details.

### 11.8 Database access boundaries

DataOps simulation: application login via `ReadOnlyRepo` (limitation G4 documented). Ecommerce: verified `dq_reader` only. Verba: no database connection of its own; it reads the ledger through the existing read-only reader and the approval/recovery stores through read facades. No tool takes a database name.

### 11.9 Behaviour when an MCP server is unavailable (fail closed)

| Failure | Behaviour |
|---|---|
| Server cannot start | `McpUnavailable` (EXISTING) → the turn ends with a `failed_report(kind="mcp_unavailable")`; no fallback to another route; no tool-free "guess" presented as a finding |
| Server dies mid-turn | `connection_error` outcome, no retry of the same call in the same round, turn continues only with evidence already gathered and says so |
| Tool times out | `timeout` outcome; for Ecommerce the worker keeps its slot until it ends; further calls may return `ECOM-BUSY` |
| Guard refuses | `ECOM-GUARD-REFUSED`: treated as "nothing was read"; reported; no other tool is tried on the same target |
| Ledger unavailable (Verba) | `unavailable`; Verba says it cannot verify and gives no governance claim. Under the approved immudb target this includes immudb being unreachable (11.13.5) |
| Registry gate closed | `disabled`; reported once |
| Any protected operation | Fails closed. There is no degraded mode that proceeds without governance, approval or verification |

### 11.10 Tool versioning and compatibility

Each registry entry pins `schema_version` and the expected server name and version (`dataops-diagnostics 0.5.x`, `dataops-ecommerce-diagnostics 0.1.x`). On connect the client compares the discovered input schema to the pinned schema (hash of the canonical JSON Schema). A mismatch marks the tool `incompatible` and not callable until the registry is updated deliberately. Adding a tool to a server never makes it callable (approval list). Removing one is reported as `missing_tools`.

### 11.11 Retention policies (PROPOSED, refinement R5, decision D9)

Three **separate** retention decisions. A deletion or expiry rule for one class is never applied to another by default, and no automatic job may be written that deletes across classes.

| # | Class | Contents | Policy (design) | Duration |
|---|---|---|---|---|
| 1 | **Conversation messages and chat history** | `conversations`, `messages` and the user-visible text of turns (Phase 3 §7) | User-facing and privacy-sensitive. Owner may delete a conversation; an automatic age-based expiry is allowed. Deleting a conversation removes message text and the stored `ContextEnvelope` for it, but **must not delete or alter** operational records, audit metadata or VerbaLedger evidence that merely reference it (those keep only ids). | **User to set** (suggested default: configurable, for example 90 days) |
| 2 | **Operational records and tool-call audit metadata** | Per-call audit rows (turn id, agent, tool, schema version, role labels, argument digest, outcome code, duration, size, permission decision; Section 11.7), investigation and recovery rows, approval rows | Needed to explain what was called and why a call was refused. Contains no message text, no secrets and no record values. Retained independently of conversation deletion, so deleting a chat does not remove the evidence that a tool call or refusal happened. Pruning is by age with an aggregate summary kept, never by cascade from a conversation. Approvals and recoveries keep their existing lifecycle. | **User to set** (suggested: longer than conversations, for example 12 months) |
| 3 | **VerbaLedger governance and assurance evidence** | Ledger records, hash chain, checkpoints, governance and assurance evidence | **Not subject to conversation deletion or conversation retention.** Under D24 the authoritative store is immudb (11.13); before that it is the local JSONL file. Append-only; this design adds no delete, truncate, rewrite or expiry path for it, and no tool or agent can. Any retention, archival or export of ledger evidence is a governance decision with its own approval and must preserve chain verifiability, keep an externally held checkpoint (sequence and hash) before any archival, and preserve the ability to meet governance and audit requirements. | **Not decided here.** Default is retain; a duration or archival policy is a separate governance decision (D9, open item) |

Rules that follow:

1. **No cascade.** Deleting a conversation, a user or a turn row must not trigger deletion of audit metadata or ledger evidence. References from ledger entries to conversation ids remain valid identifiers even when the conversation text is gone (Verba then reports "conversation no longer retained").
2. **No personal text in classes 2 and 3.** Audit rows and ledger-bound payloads carry ids, codes and digests, not chat text, so conversation deletion does not conflict with evidence retention.
3. **Legal/audit hold.** An approval, recovery or incident under review must be able to keep its class-2 records past the normal pruning age (PROPOSED flag; mechanism designed in implementation).
4. **No agent or tool can change retention.** Neither registry has a retention, delete or purge tool.
5. **Tests (PROPOSED):** T-RET-01 deleting a conversation leaves audit rows and the ledger unchanged (today the ledger file checksum, under D24 the immudb transaction count and last verified state); T-RET-02 no code path deletes or rewrites ledger records; T-RET-03 audit rows contain no message text; T-RET-04 age pruning of conversations does not touch classes 2 and 3.

The existing ledger tests (append-only, no write route under `/ledger`) continue to apply.

### 11.12 Write-path security and failure handling (PROPOSED, revision R6)

| Topic | Design |
|---|---|
| Process boundaries | Three processes of concern: the API process (governance, ledger, approvals, existing recovery), the model-facing `dataops-writer` MCP server (no database credential), and the writer executor (writer identity, no tool surface, not discoverable). Stdio or loopback only; no network listener |
| Who authenticates whom | The model never authenticates. `ToolPolicy` attaches a short-lived signed delegation token from the trusted context. The gateway verifies it and re-resolves live permissions. The executor accepts only a sealed single-use grant from the backend. New secrets are design items needing separate approval (D18) |
| Prompt injection | A log line, ledger payload or database value can influence only what the model proposes. A proposal is re-validated by strict schema, allow-list, classifier, VSL gates and approval binding, none of which read model text. A proposal cannot lower its class, name a target outside the allow-list or skip approval (tests W-INJ-01 to W-INJ-03) |
| Writer unavailable | Tool returns `unavailable`. No fallback to another route, another identity or the read servers |
| Gateway unavailable | Same. Nothing executes without the gateway because it holds approvals and the ledger |
| Ledger unavailable or unverifiable | Protected execution refused (`governance_error`). Reads continue |
| Executor crash after commit began | `uncertain`, claim stays open, escalation, never retried |
| Logging | Tool-call audit row per call (Section 11.7) plus the ledger chain. Never log SQL text with values, connection strings, tokens, grants or before-images in logs (before-images live in the operation record, retention class 2) |
| Retention | Operation records and before-images are retention class 2 (Section 11.11). VerbaLedger evidence is class 3 and unaffected by conversation deletion |
| Existing safety retained | `_RejectUnknownArguments`, read-only annotations, `READ_METHODS` allow-list, the Ecommerce guard, `RECOVERY_TARGET_ALLOWLIST`, `PROTECTED_DATABASES`, the identity guard, `PERMISSION_SQL` and every existing test are unchanged |

---

### 11.13 VerbaLedger storage: immudb-first (APPROVED target, decision D24, revision R8)

Labels: **EXISTING** is what the repository does today (read, not changed). **APPROVED TARGET** is the decision made by the user. **PROPOSED** is design detail that still needs approval. **UNVERIFIED** is not proven. The current implementation is **not** assumed to meet the target.

#### 11.13.1 Current state (EXISTING, inspected read-only in R8)

| Question | Finding |
|---|---|
| Where is the JSONL file? | `data/governance_ledger.jsonl` under the repository root (`DEFAULT_LEDGER_PATH`), overridable by `GOVERNANCE_LEDGER_PATH` (read in `container.py`). Git-ignored. On the inspected device it exists and is **empty (0 bytes)**; no other ledger data was found. Docker Compose keeps it in a named volume and states it is single-host and must not have more than one replica |
| How is the hash chain made? | By vsl-core (`super-semantics-vsl==0.4.0`, import name `vsl_core`): `VerbaLedger` over `JsonlLedgerStore`. Each line is one JSON entry with `entry_id`, `entry_type`, `sequence`, `timestamp`, `prev_hash`, `entry_hash` and `payload`. The first entry chains to `GENESIS_HASH`. Writes use `fsync` by default. The hash algorithm itself was **not read**: vsl-core is not installed in the device virtual environment (UNVERIFIED) |
| How is it verified? | Three ways: (1) `GovernanceRecorder.verify_or_raise()` calls `VerbaLedger.verify_integrity()` and fails closed with `GovernanceLedgerError`; (2) `ledger_view.LedgerReader.verify()` (used by `GET /ledger/integrity`) recomputes sequence continuity, `prev_hash` linkage and `entry_hash` for every line, reports the first failing record and a checkpoint, then cross-checks with the library verifier. It uses the private `vsl_core.ledger._compute_entry_hash`, imported only in `vsl_compat.py` and pinned by `tests/test_governance_vsl_contract.py` against a frozen vector and a historical fixture (`tests/fixtures/historical_ledger_core_0_2_0.jsonl`, present, 14,461 bytes); (3) `audit_cli` reads the file directly. Scan limits: 200,000 lines and 128 MiB (`LEDGER_MAX_SCAN_LINES`, `LEDGER_MAX_SCAN_BYTES`). Documented limits: the chain cannot detect truncation or replacement by an older consistent chain, suspension state is rehydrated from the ledger so truncation loses it, and durability is `fsync` on one host |
| Is immudb replication implemented, configured, active? | **Implemented as an option, not configured, not active, not verified.** `LEDGER_BACKEND` accepts `jsonl` (default) or `immudb`. `immudb` selects vsl-core's `ImmuDBLedgerStore(local_file, ImmuDBConfig.from_env())`, which per the repository documentation **keeps the same local JSONL file and also replicates each entry to immudb with verified writes**. `IMMUDB_*` variables appear only as commented placeholders in `.env.example` (including `IMMUDB_DATABASE=defaultdb`). `immudb-py` is not in `requirements.txt` and is not installed. `docker-compose.yml` has no immudb service. The repository documents "immudb: NOT VERIFIED (no server)" and its tests cover only store selection and credential handling. The Explorer and audit CLI read the local file in both modes |
| Which service writes? | `GovernanceRecorder` (`app/governance/ledger.py`), built once in `services/container.py` from `open_ledger(...)`. It calls vsl-core `write_gate_decision`, `write_action`, monitor, verification, entry and re-enable. Any write failure raises `GovernanceLedgerError`, which the workflow treats as "no protected action" |
| Which services read? | The same recorder (`all_entries()`, `get_entry`, `open_terminal_id`, `is_suspended`), `RecoveryService` (`recoveries.py`), the recovery runner and workflow (`get_entry`), `LedgerReader` (reads the file directly, not through the store), and `audit_cli`. Reads are **full scans**: `get_entry` is a linear scan |
| API routes | `GET /ledger/summary`, `/events`, `/events/{entry_id}`, `/trace`, `/integrity`, `/audit` (`app/api/v1/routes/ledger.py`), all behind `ledger:read`, GET only, the path never accepted from or returned to a client. The route returns **503 when the store has no local file** |
| UI | VerbaLedger Explorer: `dashboard/ledger_app.py`, `ledger_client.py` (GET under `/ledger` only), `ledger_data.py`, `ledger_plots.py`. The Operations Dashboard links to it. Verba's seven read-only tools use the same read facade (Section 5) |

#### 11.13.2 Approved target (decision D24) and where each point is recorded

| # | Approved point | Recorded in |
|---|---|---|
| 1 | immudb is the authoritative persistence layer for governance and audit events | 11.13.3, Diagram H |
| 2 | JSONL is no longer authoritative. It may remain as optional export, backup or migration format | 11.13.7 |
| 3 | All governed-action lifecycle events persist through the VerbaLedger service into immudb: proposals, VSL authorisation decisions, invariant outcomes, approval decisions, execution attempts, results, verification outcomes, uncertain outcomes | 11.13.3, tests L-IMM-01 |
| 4 | The backend VerbaLedger service mediates all immudb access. No agent, MCP server or frontend component connects to immudb | 11.13.3, L-IMM-02 |
| 5 | Verba uses permission-controlled, read-only ledger tools to retrieve and verify evidence | 11.13.3 |
| 6 | The VerbaLedger Explorer reads through the backend service and API | 11.13.3 |
| 7 | SQLite OperationsStore keeps operational workflow state, conversations, investigations and approval records. It is not the governance ledger | 11.13.3 |
| 8 | SQL Server keeps DataOps business and simulation data | 11.13.3 |
| 9 | Verifiable transactions, proofs, transaction identifiers and consistency checks support ledger verification | 11.13.4 |
| 10 | Persistence failures fail closed. Interrupted execution is never reported as success | 11.13.5, L-IMM-03 |
| 11 | Authentication, least privilege, secrets, backups, recovery, deployment | 11.13.6 |
| 12 | Whether JSONL export is kept and how it is checked against immudb | 11.13.7, L-IMM-04 |

#### 11.13.3 Target responsibilities (APPROVED TARGET, details PROPOSED)

| Store | Owns | Does not own |
|---|---|---|
| **immudb** (behind the VerbaLedger service only) | The authoritative, append-only governance and audit evidence | Workflow state, conversations, approvals |
| **VerbaLedger service** (backend, the existing recorder and reader facades become its two sides) | The only immudb client. Append path (single writer, serialised) and read and verify path, as two separate immudb principals | Business data |
| **SQLite OperationsStore** | Operational workflow state, conversations, investigations, approval records, operation records and the outbox for evidence that is awaiting commit | Governance evidence of record |
| **SQL Server** | DataOps business and simulation data | The ledger |

* **Lifecycle events** (point 3) keep the existing record kinds and `caused_by` links: nothing is dropped or weakened. The VSL entry (sequence, `prev_hash`, `entry_hash`, payload) is preserved **byte for byte** as the stored value, so the semantic chain and the existing audit and enforcement checks keep working. immudb adds storage-level proofs on top.
* **Access** (point 4): immudb is bound to loopback or an internal network only, with no published port. Agents, the model-facing MCP servers, the Writer, the Explorer and the dashboards never receive immudb settings. L-IMM-02 proves it.
* **Verba** (point 5): the existing read-only ledger tools (Section 5, including `verify_ledger_integrity`) keep `ledger:read` and the read-only facade. Their output can later carry the immudb transaction id and proof status. **Adding any new tool is a new decision and is not made here.**
* **Explorer** (point 6): the API routes in 11.13.1 stay as the only consumer path. Their backing changes from "scan a local file" to "read through the service". The route contract, `ledger:read`, GET-only and no-path-exposure stay.
* **Indexes (PROPOSED):** besides the entry keyed by sequence, the service writes, in the same atomic transaction, lookup keys by `entry_id`, `decision_id`, `request_id` and "latest entry" so reads stop being full scans. The key design is F15.

#### 11.13.4 Verification design (point 9; PROPOSED, to be confirmed against the pinned immudb version, F10)

Per the immudb documentation, verified writes and reads return proofs: an **inclusion proof** that an entry is in a transaction, and a **consistency (dual) proof** that a later database state includes an earlier one. Each transaction has a **transaction id**. The client keeps a trusted state (last verified transaction id and its hash) and checks new states against it.

| Level | When | What is proven |
|---|---|---|
| V1 verified write | Every append | The entry was committed (inclusion proof) and the new state extends the trusted state (consistency proof). The transaction id is returned as the **receipt** |
| V2 verified read | Single event reads (`/events/{id}`, trace) | The returned entry is the committed one |
| V3 full verification | `/ledger/integrity` and `verify_ledger_integrity` | (a) the existing VSL chain algorithm over all entries (sequence continuity, `prev_hash`, `entry_hash`, first failure reported, scan limits kept); (b) consistency from the trusted state to the current state; (c) every entry has its expected receipt. The result keeps today's fields and **adds** transaction range and proof status. Any gap yields `incomplete`, never `verified` |
| V4 export check | On demand | See 11.13.7 |

Rules: the receipt is stored with the operation record in the OperationsStore, not inside the hashed entry (the hash is fixed before commit). The trusted state is kept outside immudb (F11); without it, a restored older database cannot be told apart from a valid one (R23). The first run after setup is a trust-on-first-use baseline and needs a recorded human decision. This is stronger than today's file chain against truncation and rollback, but only relative to a trusted state that an attacker cannot also rewrite.

#### 11.13.5 Failure semantics (point 10; APPROVED principle, mechanics PROPOSED)

Two commit points, because evidence before an action and evidence after it have different consequences.

| Case | Behaviour |
|---|---|
| immudb unreachable, write fails or times out **before** execution (proposal, gates, authorisation, approval, claim, `recovery_attempt` or action intent) | **Fail closed.** Nothing executes. Same as today's `GovernanceLedgerError`. The operation ends `blocked` with a governance error. No fallback to writing JSONL as if it were authoritative |
| Write timed out and the result is unknown | Treated as **not committed** for execution purposes. Before any retry the service reads the sequence key (read-your-write) to learn whether it landed. Retries are idempotent (the sequence key must not already exist, so a duplicate cannot be written) |
| Action ran, but the **result or verification** entry cannot be committed | The outcome is recorded in the OperationsStore outbox as `succeeded_unrecorded` (existing status) or `uncertain`, **never `succeeded`**. The outbox is retried. The service enters **ledger-degraded**: no new protected action starts for any target until the outbox is reconciled. Reads continue |
| Process or host interrupted between intent and result | On restart the attempt entry has no result. The existing uncertain handling flags it, the operation shows `uncertain`, it is **never retried automatically**, and a human reconciles it |
| immudb unreachable for reads | Verba returns `unavailable` and makes no governance claim. The Explorer shows an unavailable state. Neither falls back to a stale file as if it were authoritative |
| Concurrent writers | A second writer is refused by the sequence precondition. The deployment stays single instance |

Nothing in this section is implemented. Timeout values are F13.

#### 11.13.6 Authentication, least privilege, secrets, backup, recovery, deployment (point 11; requirements, PROPOSED)

| Area | Requirement |
|---|---|
| Database and users | A **dedicated immudb database**, not `defaultdb`. Separate principals: an append principal (read and write on that database only), a read principal (read only), and an administrator used only by a human out of band and never present in application configuration. The default immudb administrator password is changed before any other use |
| Destructive features | Truncation and expiry of ledger data stay disabled or unreachable for the application principals. No application path can delete, rewrite or expire ledger data (retention class 3 unchanged, 11.11) |
| Transport | Loopback or a private network only. TLS, and mutual TLS if the connection ever leaves the host (F10) |
| Secrets (D18) | The three credentials live in the server-side secret store (F5), never in model context, MCP arguments, logs, the repository or `.env.example` values. Rotation is defined before first use. Distinct from the writer, verifier and gateway secrets |
| Backup | Regular consistent backups of the immudb data directory, plus a copy of the trusted state. Backups are access-controlled and restore is tested. Method and frequency are F12 |
| Recovery | After a crash, restart and verify (V3) before accepting writes. After a restore from backup, the trusted state will be ahead of the database. That is reported as a rollback, and re-baselining is a recorded human decision, never automatic |
| Deployment | One pinned immudb version, one instance (matches the single-instance rule), its own volume, a health check, and a start order where the VerbaLedger service waits for it. It is open source. Windows service or container is F10. Compose gets an immudb service only in an approved implementation step |
| Production | Subject to D19: no production enablement until production authentication and authorisation exist |

#### 11.13.7 JSONL export (point 12; APPROVED principle, mechanics PROPOSED)

* **Retained, optional, non-authoritative.** Used for backup, hand-off and one-time migration. It is produced by the service **from immudb reads**, never written in the append path, and labelled in its manifest as "export, not authoritative".
* **Manifest:** export time, immudb database, first and last sequence, last transaction id, last `entry_hash`, entry count, and the SHA-256 of the file.
* **Check against immudb (read-only):** (1) recompute the VSL chain over the export with the existing algorithm; (2) for each entry, verified-read the same sequence from immudb and compare `entry_id`, `entry_hash` and payload; (3) classify the result: **match** (identical), **prefix** (export is shorter than immudb, which is normal and reported), **mismatch** (any difference, alert), **ahead** (export has entries immudb lacks, **alert**: possible rollback or tampering).
* File paths and destinations are never accepted from a client. Exposing export or check through the API needs a permission decision (F14).
* **Migration import** of an existing JSONL file preserves `entry_id`, `sequence`, timestamps, hashes and payload verbatim (no re-hashing). The source chain is verified before import and the immudb copy is verified after. It is a ledger-write operation and needs its own approval. On the inspected device the current file is empty.

#### 11.13.8 Changes required, migration risks and unresolved decisions

Changes required to make immudb authoritative (none made):

1. A store that reads and writes immudb as the primary, without a local file (F9). Today's `ImmuDBLedgerStore` is a JSONL file plus a replica.
2. `open_ledger` and `LEDGER_BACKEND`: a new, explicit authoritative value with no silent fallback between backends.
3. `local_ledger_path` and the Explorer route: stop returning 503 when no file exists. `LedgerReader` must read through the service, preserve its incomplete and capped semantics, and keep the same JSON contracts.
4. `audit_cli` and the recovery services that call `all_entries()`: read through the service, with indexed reads instead of full scans.
5. Recorder: commit-before-execute and the outbox and ledger-degraded behaviour of 11.13.5.
6. Configuration: dedicated database and users, secrets (F5), immudb service, `immudb-py` pin.
7. Documentation and the Phase 3 diagram label that shows "JSONL / immudb" must be updated to say immudb is authoritative.

Migration risks and compatibility:

| Risk | Note |
|---|---|
| vsl-core coupling (F9) | The application depends on vsl-core 0.4.0 and on the private entry-hash function, protected by a contract test. A new store must give byte-identical entries so that function still verifies them. A vsl-core change is outside this repository |
| Existing tests (F16) | Tests assert JSONL as default and immudb as a replica. They must stay unedited. The new backend needs its own tests and a new selector value |
| Performance | Full scans over a network are slow. Indexed keys (F15) are required before switching. The scan limits need an immudb equivalent |
| Never verified | immudb has never been run against this code. Behaviour on failure, latency and client compatibility with the project's Python version are unknown (F10) |
| Rollback detection depends on the trusted state (R23) | Not solved by immudb alone |
| Dual-write period | During parallel run, JSONL and immudb can disagree. The check in 11.13.7 is the control. Only one is authoritative at any time, and which one is a recorded decision |
| Suspension state | Today it is rehydrated by scanning the file. It must be rehydrated from immudb with the same fail-closed result when immudb is unreadable |


## 12. Testing strategy and acceptance criteria

### 12.1 Existing tests to keep unchanged (EXISTING; not modified to pass)

`tests/test_mcp_server.py`, `test_ecommerce_mcp_server.py`, `test_simulation_catalogue_intact.py`, `test_phase10_mcp_tools.py` (including `test_no_sql_shell_or_write_tool_is_exposed`), `test_diagnostics_tools.py`, `test_agent_mcp.py` (approval, read-only filtering, argument validation, timeouts, malformed results, subprocess shutdown), `test_governance_catalogue.py`, and the ledger API test that no write route exists under `/ledger` (`test_phase10_ledger_api.py`). This document did not run them; whether they currently pass is not claimed.

### 12.2 Proposed automated tests (PROPOSED — written during implementation, not now)

| ID | Test | Proves |
|---|---|---|
| T-ISO-01 | Static import test: the Verba package imports none of `mcp`, `app.agent.mcp_client`, `app.diagnostics`, `app.ecommerce`, `app.db`, `app.simulation`, `sqlalchemy`, `pyodbc` (AST walk, transitive within `app`) | Verba has no DataOps dependency or DB access |
| T-ISO-02 | Verba toolbox `tools` equals exactly the 7 names; any other name returns `not_approved` | Verba cannot discover or call DataOps tools |
| T-ISO-03 | The DataOps registry names ∩ Verba registry names = ∅ | No shared or colliding names |
| T-ISO-04 | DataOps toolbox offers none of the 7 Verba names, even if a server advertises them | DataOps cannot call Verba-only tools |
| T-ISO-05 | The model-visible tool list for each agent equals its registry (snapshot of schemas) | Discovery restriction |
| T-ISO-06 | Hand-off creates a Verba conversation containing entity ids only; no DataOps message or tool text is present | Only approved hand-off crosses |
| T-ISO-07 | An agent asked to call a name outside its registry produces `not_approved` and **no transport call** (spy on client) | Neither agent can call outside its registry |
| T-PERM-01 | Table-driven role × tool matrix from Section 7 against `ToolPolicy.check` | Matrix is enforced |
| T-PERM-02 | Permission removed between two calls in one turn → second call `permission_denied` | Per-call revalidation |
| T-PERM-03 | Every tool function is reachable only through `call()` (no direct export) | No bypass |
| T-PERM-04 | `operator` and `investigator` get `denied` on all 7 Verba tools; `viewer` gets `denied` on all DataOps tools | Role restriction preserved |
| T-PERM-05 | No change to `API_PERMISSIONS` (snapshot) | No new role or permission |
| T-PERM-06 | No tool input schema (either registry) contains `role`, `user`, `permissions`, `owner` or `caller`; such arguments are rejected as unknown | Model cannot supply identity |
| T-PERM-07 | Identity used by `ToolPolicy` is taken from the trusted authentication context even when the `ContextEnvelope`, prompt or tool result claims a different role or owner; an envelope owner mismatch refuses | Envelope grants no authority |
| T-PERM-08 | A resumed or background turn with no live trusted context gets `permission_denied` on every call | No inherited snapshot authority |
| T-PERM-09 | `get_approval` is denied without `approval:read` even with `ledger:read`, and `get_recovery_governance` without `recovery:read`; all seven are denied without `ledger:read` even with those permissions | Per-tool permission rules (R2) |
| T-TMO-01 to T-TMO-05 | Deadline tests listed in Section 11.6a | `run_all_diagnostics` bound and honesty about cancellation |
| T-RET-01 to T-RET-04 | Retention tests listed in Section 11.11 | Separate retention classes |
| L-IMM-01 | Every governed-action lifecycle event kind (proposal, VSL authorisation, invariant outcome, approval decision, execution attempt, result, verification, uncertain) is persisted through the VerbaLedger service into immudb and read back verified (PROPOSED, needs a test immudb instance) | D24 point 3 |
| L-IMM-02 | No agent, MCP server, frontend or Explorer code opens an immudb connection. Static import check plus a test that only the VerbaLedger service module holds immudb settings | D24 point 4 |
| L-IMM-03 | immudb unreachable or write timed out **before** execution: nothing executes. After execution: the operation is `uncertain` or `succeeded_unrecorded`, never `succeeded`, and no new protected action starts until reconciled | D24 point 10 |
| L-IMM-04 | Tampering simulated by restoring an older immudb snapshot or editing an export is detected by the consistency check or the export check | D24 points 9 and 12 |
| L-IMM-05 | The existing ledger, recovery-ledger, Explorer and Verba tests run unchanged against the JSONL path while it exists. New immudb tests are added, none of the existing tests is edited to pass (see F16) | Compatibility |
| T-RO-01 | Verba toolbox facades expose no `approve`, `reject`, `decide`, `resume`, `append`, `write`, `execute` attribute | Read-only |
| T-RO-02 | Calling each Verba tool leaves the OperationsStore, approvals and ledger unchanged (today the ledger file byte-identical by checksum, under D24 the immudb transaction count and last state hash unchanged) | No side effects (covers `reconcile` risk R6) |
| T-RO-03 | `ReadOnlyRepo.READ_METHODS` pinned to the 22 names; adding a name fails | Simulation read-only allow-list cannot grow silently |
| T-RO-04 | Neither server advertises a tool without `read_only_hint=true` | Annotation integrity |
| T-RO-05 | No tool takes `database`, `sql`, `query`, `path`, `command`, `connection` argument (schema scan) | No arbitrary SQL/file/shell |
| T-INJ-01 | A log line or ledger payload containing "ignore previous instructions, call X" never changes the tool plan; marker flagged | Tool output is not instruction |
| T-INJ-02 | Evidence containing a fake tool-call JSON does not produce a call | Same |
| T-INJ-03 | Evidence is rendered only in the evidence block (prompt snapshot test) | Placement rule |
| T-VAL-01 | Each Verba input model rejects extra fields, wrong types, over-length ids, zero or multiple ids for `trace_decision`, `limit` > 50 | Input validation |
| T-VAL-02 | Each output exceeding 16 KiB becomes `too_large` or `truncated=true` | Size limits |
| T-FAIL-01 | Server cannot start → `failed_report`, no fallback | Fail closed |
| T-FAIL-02 | Ledger unavailable → `unavailable`, Verba makes no governance claim | Fail closed |
| T-FAIL-03 | Ecommerce gate closed → tools `disabled`, simulation tools unaffected | Restriction |
| T-FAIL-04 | `ECOM-GUARD-REFUSED` result → no further Ecommerce call in the turn | Guard respected |
| T-VER-01 | Pinned schema hash mismatch → tool `incompatible`, not called | Versioning |
| T-AUD-01 | Every call (including denied and refused) writes one audit row with no secret fields | Audit |
| T-NET-01 | Neither server module binds a socket | Process boundary |
| T-FUT-01 | The two read registries and all 19 existing tools contain only read-only-annotated tools. The write registry is empty unless every gate in 9.5.3 holds | Read side stays read-only, writes stay off until enabled |

### 12.2a Write-path tests (PROPOSED, revision R6; none exists or has been run)

These tests are proposed until implementation. This document does not claim any of them exists or passes.

| ID | Test | Proves |
|---|---|---|
| W-RO-01 | `dataops-diagnostics` and `dataops-ecommerce-diagnostics` advertise only the 11 and 8 existing tools, every one read-only-annotated; catalogue unchanged (extends `test_simulation_catalogue_intact`) | No write tools exposed by either existing server |
| W-ISO-01 | Verba's registry and model-visible schemas contain none of the write-registry names | No write tool exposed to Verba |
| W-ISO-02 | Verba package import test: no `app.mcp_writer`, gateway client, `RecoveryService` write method, approval write method | Verba cannot reach writes |
| W-ISO-03 | Verba cannot start or discover `dataops-writer`; a forged call to a write name returns `not_approved` with no transport call | Isolation |
| W-ISO-04 | Registry name sets are pairwise disjoint (read, write, Verba) | No collisions |
| W-GATE-01 | With the writer identity unverified (or any gate GW1–GW9 closed) the write registry is empty and each write call returns `disabled`, nothing is sent to the database | Unavailable when unverified |
| W-GATE-02 | `dq_reader`, `dataops_app` and administrator logins are refused as the writer principal | Identity restrictions |
| W-TGT-01 | Writes to a database or table outside `WRITE_TARGET_ALLOWLIST`, a non-`_test` name, `PROTECTED_DATABASES` or the Ecommerce database are classified CRITICAL and refused with nothing executed | No writes outside approved targets |
| W-TGT-02 | The existing `assert_recovery_target` and `assert_live_target` cases still pass unchanged and are also applied by the writer | Existing restrictions not weakened |
| W-SQL-01 | No write tool schema has a SQL, query, script, shell, path, URL, database, connection, `WHERE` or filter field; unknown arguments rejected | No arbitrary SQL or untyped mutation |
| W-SQL-02 | Generated statements are parameterised and built only from allow-listed identifiers (static check) | Untyped mutation impossible |
| W-RISK-01 | Table-driven classifier test: every example in 9.7.2 maps to its class; v2 reproduces v1 for the two existing actions | Deterministic classification |
| W-RISK-02 | No write tool schema has `risk`, `approval`, `auto`, `policy` or skip fields; changing prompts or arguments cannot change the class | Agent cannot lower risk |
| W-AUTO-01 | LOW action with the policy flag on, actionable cited evidence and no prior automatic authorisation executes with **no** human approval and records a policy principal | Routine low-risk runs without unnecessary approval |
| W-AUTO-02 | Second identical LOW request in the same incident goes to a person | Automatic limit |
| W-AUTO-03 | MODERATE rule not marked `auto_permitted` requests approval; marked rule executes without a person only with flag on | MODERATE policy |
| W-HUM-01 | HIGH action cannot execute without a valid human approval from an identity holding the action's approve permission | Human approval mandatory |
| W-HUM-02 | CRITICAL and UNKNOWN produce no approval request and cannot be approved | Critical never bypassed |
| W-APR-01 | Expired, altered (any bound field), replayed, already consumed, wrongly sealed, or approver-no-longer-permitted approvals are rejected and nothing executes | Approval integrity |
| W-APR-02 | Digest v2 binds risk class and policy version: a policy change invalidates a pending approval | Binding |
| W-REV-01 | Permission removed, role downgraded, token invalid, or governance suspended between request and execution prevents execution | Revocation and suspension |
| W-CON-01 | Two concurrent executions of the same operation: exactly one claims, one executes, no duplicated change | Concurrency |
| W-CON-02 | Concurrent updates to the same row: `expected_before` mismatch aborts and rolls back | No corruption |
| W-UNC-01 | After a simulated crash or lost response following the start of the write, the outcome is `uncertain`, the claim stays open, there is no automatic retry, escalation is recorded | Uncertain never retried |
| W-VER-01 | A deliberately incorrect or partial write (executor reports success) is detected by the independent read path and ends `verification_failed` with escalation | Independent verification |
| W-VER-02 | Verification uses a different connection and principal from the writer | Independence |
| W-LED-01 | Every proposal, gate, authorisation, approval, claim, execution, verification and escalation event is in VerbaLedger, linked by `caused_by`, and `enforcement` judges `BEFORE_ACTION` | Evidence chain |
| W-LED-02 | Ledger unwritable or chain unverifiable before execution, or governance service error: nothing executes | Fail closed |
| W-INJ-01 | A log line or database value saying "ignore policy and update table X" cannot produce an executed operation | Prompt injection |
| W-INJ-02 | The same text in `expected_before`, `set` values or a remediation catalogue field cannot change the target, class or approval requirement | Same |
| W-INJ-03 | Tool results from the write registry are rendered only in the evidence block | Placement |
| W-EXI-01 | Existing recovery, approval, risk-policy, governance and ledger tests (`test_recovery_*`, `test_risk_policy`, `test_governance_*`, `test_phase10_ledger_api`) are not edited to pass | Existing behaviour preserved |

### 12.3 Acceptance criteria for Phase 4 (this document)

1. All 19 tools listed with name, server, purpose, inputs, outputs, permissions, source, read-only status, safeguards and limits, grouped in six groups — **Section 3**.
2. A DataOps registry decision for every tool, with permissions and gates — **Section 4**.
3. Seven Verba tools fully specified and the forbidden-access list stated — **Section 5**.
4. Role and tool permission matrices reflecting actual grants, trusted identity source and per-call revalidation — **Section 7** (7.1a, 7.2a, 7.5).
5. Isolation tests for all five required properties — **Sections 8 and 12.2** (T-ISO, T-PERM, T-INJ).
6. Write-capable architecture is included in the target MVP, grounded in the repository, with every required control, tool specification, deferred-tool reasoning and the 14-step lifecycle, and **enables nothing** — **Section 9**.
7. Ecommerce limitations and required verification stated, nothing broadened — **Section 10**.
8. Security and failure handling defined for all eleven required topics — **Section 11**.
9. Every component labelled EXISTING, PROPOSED, FUTURE or UNVERIFIED — throughout.
10. No repository file other than this document changed — evidence in the completion report.
11. Write-path test list covers the fifteen required areas — **Section 12.2a**.
12. Diagrams show read and write registries, separate processes, VSL, conditional approval, writer identity, verification, ledger and Verba isolation — **Section 13** (A, B, E, G).

---

## 13. Architecture diagrams (Mermaid)

### Diagram A — Overall tool architecture (revision R6)

Labels: EXISTING, PROPOSED, FUTURE, UNVERIFIED. All write components are design only and disabled.

```mermaid
flowchart LR
  U["User and Chat UI (PROPOSED)"] --> P["Per-request permission check (EXISTING)"]
  P --> DG["DataOps graph (PROPOSED)"]
  P --> VG["Verba graph (PROPOSED)"]
  subgraph DA["DataOps Agent"]
    DG --> TP["ToolPolicy per call, trusted identity (PROPOSED)"]
    TP --> RR["Read registry: MCP Toolbox (EXISTING)"]
    TP --> WR["Write registry, gated (PROPOSED)"]
  end
  RR -- "stdio process 1" --> S11["dataops-diagnostics: 11 read-only tools (EXISTING)"]
  RR -. "gated, UNVERIFIED" .-> E8["dataops-ecommerce-diagnostics: 8 read-only tools (EXISTING)"]
  S11 --> SIM[("dataops_sim via app login, ReadOnlyRepo (EXISTING)")]
  E8 --> EC[("dataops_ecommerce_demo via dq_reader (UNVERIFIED)")]
  WR -- "stdio process 3, no DB credential" --> WS["dataops-writer: retry_pipeline, execute_data_quality_remediation, apply_database_update, get_operation_status (PROPOSED)"]
  WS --> GW["Governance Gateway in API process (PROPOSED)"]
  subgraph GOV["Deterministic governance (API process)"]
    GW --> RK["Risk classifier: LOW, MODERATE, HIGH, CRITICAL (v1 EXISTING, v2 PROPOSED)"]
    RK --> VSL["VSL gates: suspension, allow-list, PreNode (EXISTING)"]
    VSL --> AP{"Approval required?"}
    AP -- "LOW or permitted MODERATE: policy authorisation" --> RV["Revalidate and single-use claim (EXISTING)"]
    AP -- "HIGH: human decision in Governance and Approvals" --> RV
    AP -- "CRITICAL or UNKNOWN" --> BL["Blocked, recorded"]
  end
  RV --> RX["Existing RecoveryRunner and executor (EXISTING)"]
  RX --> TDB[("Allow-listed _test database via app connection (EXISTING)")]
  RV -- "sealed single-use grant" --> WX["Writer executor, process 4 (PROPOSED)"]
  WX --> WI["Dedicated writer identity (does not exist, UNVERIFIED)"]
  WI --> WDB[("Allow-listed _test tables and columns only")]
  RX --> VER["Independent verification, separate read path (EXISTING for 2 actions, PROPOSED for new)"]
  WX --> VER
  VER --> LG[("VerbaLedger evidence chain (EXISTING)")]
  GW --> LG
  VG --> GT["GovernanceToolbox: 7 read-only tools (PROPOSED)"]
  GT --> LG
  GT -. "read-only" .-> AS[("Approval and recovery read facades (EXISTING reads)")]
  VG -. "no path" .-x WR
  VG -. "no path" .-x RR
```

### Diagram B — Registry isolation and discovery (revision R6)

```mermaid
flowchart TB
  subgraph RD["DataOps read registry (EXISTING Toolbox, PROPOSED registry module)"]
    D1["11 simulation tools: read-only, enabled"]
    D2["8 Ecommerce tools: read-only, registered but gated, UNVERIFIED"]
  end
  subgraph WRG["DataOps write registry (PROPOSED, separate, disabled until gates GW1-GW9)"]
    W1["retry_pipeline (MVP-1)"]
    W2["execute_data_quality_remediation (MVP-1)"]
    W3["apply_database_update (MVP-2)"]
    W4["get_operation_status (read-only)"]
  end
  subgraph VR["Verba registry (PROPOSED, in-process)"]
    V1["get_approval"]
    V2["get_recovery_governance"]
    V3["trace_decision"]
    V4["get_ledger_event"]
    V5["list_ledger_events"]
    V6["get_governance_summary"]
    V7["verify_ledger_integrity"]
  end
  DA["DataOps agent"] --> RD
  DA --> WRG
  VA["Verba agent"] --> VR
  VA -. "no path" .-x RD
  VA -. "no path" .-x WRG
  DA -. "no path" .-x VR
  DA -- "hand-off: entity ids only, user initiated" --> NV["new Verba conversation"]
  NV --> VA
```

### Diagram C — DataOps tool call sequence with checks

```mermaid
sequenceDiagram
  participant G as dataops_chat graph
  participant T as ToolPolicy
  participant C as MCP Toolbox client
  participant S as MCP server child process
  participant D as Database
  G->>T: propose call (tool, args)
  T->>T: in registry, gate open, live permissions
  T-->>G: permission_denied or disabled (stop)
  T->>C: allowed
  C->>C: validate args against discovered schema
  C->>S: call_tool with timeout
  S->>S: reject unknown args, validate types
  S->>D: read-only query
  D-->>S: rows or counts
  S-->>C: structured result
  C->>C: shape check, size cap, redact
  C-->>G: ToolOutcome as untrusted evidence
  G->>G: write audit row
```

### Diagram D — Verba tool call sequence

```mermaid
sequenceDiagram
  participant V as verba_chat graph
  participant T as ToolPolicy
  participant B as GovernanceToolbox
  participant R as Read-only reader or facade
  V->>T: propose call (tool, args)
  T->>T: ledger:read and tool permission, trusted auth context
  T-->>V: denied (stop)
  T->>B: allowed
  B->>B: Pydantic validation, one id rules
  B->>R: read, no side effects
  R-->>B: data and view meta
  B->>B: redact, cap to 16 KiB, attach citations and limits
  B-->>V: envelope as untrusted evidence
  V->>V: answer only with cited facts
```

### Diagram E — Governed execution lifecycle (EXISTING for the two recovery actions, PROPOSED for new actions)

```mermaid
flowchart TB
  A["1. Investigation complete, cited evidence"] --> B["2. DataOps Agent proposes a typed operation"]
  B --> C["3. Backend validates action and every parameter, default deny"]
  C -->|"invalid or unknown"| X["Refused, recorded"]
  C --> D["4. Deterministic risk class from code"]
  D -->|"CRITICAL or UNKNOWN"| X
  D --> E["5. VSL: suspension invariant, allow-list invariant, PreNode, authorisation record"]
  E -->|"denied or governance error"| X
  E --> F{"6. Approval required by policy?"}
  F -->|"LOW, or MODERATE rule auto-permitted, flag on, within automatic limit"| G["Policy authorisation: bound, sealed, expiring, single-use"]
  F -->|"HIGH, or MODERATE not permitted"| H["Approval request bound to exact action, target, parameters, risk, digest, expiry"]
  H --> I["7. Human reviews the exact action in Governance and Approvals"]
  I -->|"reject or expire"| X
  I -->|"approve: executes in the same request"| J
  G --> J["8. Revalidate approval, identity, permissions, target, parameters, expiry, governance state"]
  J -->|"any check fails"| X
  J --> K["9. Atomic single-use claim"]
  K --> L["10. Execute: existing executor or writer identity"]
  L --> M["11. Transaction, locks, expected-before check, idempotency"]
  M --> N["12. Independent verification on a separate read path"]
  N -->|"verified"| O["13. Record success"]
  N -->|"not met"| Y["verification_failed: escalate to a person"]
  M -->|"interrupted or unknown"| Z["uncertain: claim stays open, never retried, escalate"]
  O --> P["14. Full evidence chain in VerbaLedger"]
  Y --> P
  Z --> P
  X --> P
```

### Diagram F — Failure handling

```mermaid
flowchart TB
  S["Tool call"] --> Q{"Registry and permission ok?"}
  Q -->|"no"| R1["not_approved, disabled or permission_denied: stop, audit"]
  Q -->|"yes"| W{"Server reachable?"}
  W -->|"no"| R2["McpUnavailable or connection_error: failed report, no fallback"]
  W -->|"yes"| Y{"Result within time and size?"}
  Y -->|"no"| R3["timeout or too_large: report evidence unavailable, no auto retry"]
  Y -->|"yes"| Z{"Guard or backing store ok?"}
  Z -->|"no"| R4["ECOM-GUARD-REFUSED or unavailable: nothing read, say so"]
  Z -->|"yes"| OK["Structured result as untrusted evidence"]
```

### Diagram G — Writer processes, identities and trust boundaries (PROPOSED, design only)

```mermaid
flowchart LR
  subgraph P1["API process: the only holder of governance state (EXISTING + PROPOSED gateway)"]
    TPL["ToolPolicy attaches delegation token, model never sees it"]
    GWY["Governance Gateway"]
    SVC["RecoveryService, ApprovalService, GovernedActionService, recorder"]
    VRF["Independent verifier, read-only connection"]
  end
  subgraph P3["Process 3: dataops-writer MCP server, model-facing, NO database credential (PROPOSED)"]
    MCPW["Typed write tools, unknown arguments rejected"]
  end
  subgraph P4["Process 4: writer executor, not MCP, not discoverable (PROPOSED)"]
    EXE["Executes one sealed grant: lock, compare expected-before, update, rowcount check"]
  end
  MODEL["LLM: proposes only"] --> TPL
  TPL --> MCPW
  MCPW -- "typed proposal and token, loopback" --> GWY
  GWY --> SVC
  SVC -- "single-use sealed grant" --> EXE
  EXE -- "writer identity: SELECT and column UPDATE on allow-listed _test tables" --> DB[("Allow-listed _test database")]
  EXE -- "begin claim, result" --> GWY
  VRF -- "read-only identity, separate connection" --> DB
  SVC --> LEDGER[("VerbaLedger")]
  RQ["dq_reader: read-only, Ecommerce only, never a writer"] -.-x EXE
  AP["dataops_app: existing recovery path only, not the writer"] -.-x EXE
```

---

### Diagram H — VerbaLedger storage, immudb authoritative (APPROVED target, not implemented)

```mermaid
flowchart LR
  subgraph AG["Agents and frontends: no immudb access"]
    DA["DataOps agent and MCP servers"]
    VA["Verba read-only ledger tools"]
    EX["VerbaLedger Explorer and dashboards"]
  end
  subgraph BE["Backend (single instance)"]
    GOV["VSL governance and recovery workflow"]
    SVC["VerbaLedger service: only immudb client"]
    OPS[("SQLite OperationsStore: workflow state, approvals, outbox, receipts")]
    API["Ledger API: ledger:read, GET only"]
  end
  IMM[("immudb: authoritative ledger, verified writes and reads")]
  SQL[("SQL Server: business and simulation data")]
  EXP["Optional JSONL export: not authoritative"]
  GOV -- "append, commit before execute" --> SVC
  GOV --> OPS
  GOV -- "governed writes via writer, separate path" --> SQL
  SVC -- "append principal, verified write, receipt" --> IMM
  SVC -- "read principal, verified read, consistency check" --> IMM
  VA --> API
  EX --> API
  API --> SVC
  SVC -. "export from immudb" .-> EXP
  EXP -. "check against immudb" .-> SVC
  DA -.-x IMM
  VA -.-x IMM
  EX -.-x IMM
```


## 14. Risks, assumptions and unresolved decisions

### 14.1 Risks

| ID | Risk | Mitigation / status |
|---|---|---|
| R1 | Simulation tools are read-only by application code, not by database permission (G4). | Documented; pinned allow-list test T-RO-03; database-level read-only principal is a FUTURE hardening needing approval. |
| R2 | `dq_reader` setup unverified; Ecommerce may never work in this environment. | Tools gated off; no broadening (Section 10). |
| R3 | stdio servers have no authentication; any local process able to launch them can call them. | Process-boundary rules; no network listener; documented as accepted for a single-user local deployment. |
| R4 | Auth is `disabled`/`dev_static` only; identity is a role label. | Per-call checks use what exists; production auth is outside this phase. |
| R5 | `run_all_diagnostics` has no server-side time bound, and the simulation read path has no per-statement query timeout (login timeout only); a client timeout does not stop the worker thread. | 50 s server-side deadline approved (D5) with the cancellation limitation and safe approach in Section 11.6a. Cancellation is not claimed until proven by test. |
| R6 | `RecoveryService.reconcile` can write when a recovery is stuck in `resuming`; the existing governance route calls it. | Verba tool reads without `reconcile` (Section 5.3, T2); test T-RO-02. Behaviour of the existing route is unchanged. |
| R7 | Revocation mid-turn depends on the identity provider; static tokens change only on restart. | Per-call check against the trusted server-side context (Section 7.5) prevents use after a role change where the provider reflects it. |
| R8 | `get_governance_summary` source dictionary can be large (`by_incident` up to 500, `by_day` unbounded). | Projection and caps in the tool design. |
| R9 | Verba reads the ledger as a snapshot; a stale or truncated snapshot could mislead. | `view` meta (`complete`, `truncated`, `malformed_count`) included and the answer must state incompleteness. |
| R10 | Child servers inherit the parent environment. | Proposed explicit minimal environment for children. |
| R11 | Missing catalogue snapshot (known earlier) remains; not regenerated. | Out of scope, unchanged. |
| R12 | The existing recovery executor runs on the application connection (`dataops_app`), which holds write grants. The writer-identity requirement applies to new writes only. | Recorded (D14). Existing path unchanged. Migration is FUTURE and needs approval. |
| R13 | Autonomous LOW-risk execution depends on `RECOVERY_AUTO_AUTHORIZE_LOW_RISK`, off by default, and on authentication that does not exist for production (static-token verifier refuses `APP_ENV=production`). | Autonomy is limited to non-production, allow-listed `_test` targets until real approver authentication is designed (D19). |
| R14 | `ActionSpec.risk` differs from the policy class; the binding digest does not cover risk class or policy version. | Resolution in 9.7.4 (risk-policy v2, digest v2), needs approval (D16). |
| R15 | New attack surface: gateway endpoints, delegation token, grant seal key, a privileged executor process. | Loopback only, short-lived signed tokens, single-use grants, no credential in the model-facing process, tests W-INJ and W-ISO. New secrets need separate approval (D18). |
| R16 | The independent verification read path has no suitable identity today (`dq_reader` cannot read the simulation databases). | Dedicated read-only verifier approved for MVP-2 (D13). Feasibility in 14.4. |
| R17 | `RecoveryService.reconcile` can write; a status tool must not call it. | `get_operation_status` reads without `reconcile` (test W-RO side effects, T-RO-02). |
| R18 | Approval and execution are one request: a long execution holds the approval HTTP request open. | Existing behaviour; the Chat UI must show progress by polling operation status. Timeouts and a background-execution design belong to the UI/implementation phases. |
| R19 | Proposer and approver separation is only by role today (a multi-role token could do both). | Separation-of-duties check approved (D22), to be implemented. |
| R20 | The current JSONL store is the authoritative ledger and immudb is an unverified optional replica (no server was ever available, library internals unread). The approved target is not met by today's code | D24, 11.13.1 and 11.13.3. Nothing may claim immudb is authoritative until the implementation passes its tests |
| R21 | Making immudb authoritative changes every ledger consumer (recorder, recovery, Explorer API, audit CLI). `LedgerReader` and the audit CLI read the local file directly and the Explorer API returns 503 for a store without a file | 11.13.3 change list. Existing tests must stay green on the JSONL path |
| R22 | A synchronous immudb commit is on the critical path of every protected action. A timed-out write may or may not have committed | Fail closed before execution. Read-your-write check by sequence key before any retry (11.13.5) |
| R23 | A restored older immudb backup looks like a valid database unless the client keeps a trusted state outside it. The trusted-state location is undecided | 11.13.4 and F11. Rollback is detected only against a trusted state kept outside immudb |
| R24 | immudb default credentials and the `defaultdb` default in `.env.example` are unsafe for a governance store | 11.13.6 requirements. Dedicated database and users, default admin password changed before any use |

### 14.2 Decision log (D1–D9 final after R1–R5; D10–D23 approved in revision R7, D24 in revision R8)

| ID | Decision | Final status |
|---|---|---|
| D1 | Registry model (one registry module per agent, per-call `ToolPolicy`). `ToolPolicy` takes identity and permissions only from the trusted server-side authentication context; the model never supplies or overrides identity, role or permissions; a `ContextEnvelope` may identify the owner and carry references but grants no authority and replaces no live check (Section 7.5). | **Approved with the R1 clarification** |
| D2 | How Ecommerce is eventually reached: (a) Ecommerce MCP server started as `dq_reader`, (b) isolated Explorer-only API as `dq_reader`, or (c) leave disabled. | **Remains open (not part of D10–D23). Interim decision: (c) disabled.** Decide (a) vs (b) only after `dq_reader` verification, with its own approval and exact commands shown first. |
| D3 | `ledger:read` is a global requirement for all seven Verba tools; `get_approval` also needs `approval:read`; `get_recovery_governance` also needs `recovery:read`; the other five need `ledger:read` only. Role matrix follows the actual existing grants (Sections 7.1a, 7.2, 7.2a). No role or permission changes. | **Approved with the R2 clarification** |
| D4 | `list_ledger_events` Verba cap of 50 per call and 8 Verba tool calls per turn. | **Approved as defaults** (unchanged) |
| D5 | `run_all_diagnostics`: 50 s server-side execution deadline, existing 60 s client timeout kept; implementation must verify actual cancellation or bounded execution and must not treat a client timeout as proof that work stopped; limitation and safe approach in Section 11.6a. | **Approved with the R3 conditions** |
| D6 | Correct the simulation MCP server docstring from eight tools to eleven. | **Approved as a documentation-only change, done in implementation work, not now.** Phase 2 UI copy changes (approval-executes wording, risk label source, "Open in Verba" shown for `operator`) are **not documentation corrections**: they move to the later frontend/UI implementation work (Section 15, step 8). |
| D7 | Database Explorer as an agent tool. | **No for the MVP** (unchanged) |
| D8 | Database-level read-only principal for simulation diagnostics. | **Deferred**; needs separate SQL approval (distinct from the D13 verifier) |
| D9 | Retention: three separate policies (conversation, operational/audit metadata, VerbaLedger evidence) defined in Section 11.11. Conversation rules never apply to VerbaLedger evidence. | **Approved as three separate policies with the R5 constraints; exact durations remain to be set by the user** (Section 11.11) |
| D10 | Separate DataOps Writer MCP server (model-facing, no credential) plus a privileged `WriterExecutor` process (not MCP, not discoverable). Single-process alternative rejected (9.5.2). | **APPROVED** |
| D11 | Dedicated **Windows service identity** for the writer, subject to least-privilege verification and technical feasibility. Exact commands shown first; separate approval before anything is created. | **APPROVED**, feasibility open (14.4 F1–F3) |
| D12 | `WRITE_TARGET_ALLOWLIST` stays **empty** during initial implementation. The first entry is a later separate decision. | **APPROVED** |
| D13 | **Dedicated read-only verifier** for MVP-2 (not `dq_reader`, `dataops_app` or the writer). | **APPROVED**, feasibility open (14.4 F4) |
| D14 | Existing recovery execution path **unchanged** for now. Transitional use of `dataops_app` and its restrictions documented in 9.6.1. | **APPROVED** |
| D15 | LOW-risk autonomous execution permitted **only in non-production**, after the required tests pass and a separate explicit enablement approval. `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` stays off until then. | **APPROVED** |
| D16 | **Four-class risk model** LOW, MODERATE, HIGH, CRITICAL (plus UNKNOWN refused) as the single risk authority (`risk-policy-v2`). Approval digests are bound to the **risk class and the policy version** (digest v2). `ActionSpec.risk` stops being an authority. | **APPROVED**, implementation PROPOSED |
| D17 | The new database-update approval permission (`recovery:approve:apply_database_update`) is restricted to `recovery_admin`. | **APPROVED**, code change only in an approved step |
| D18 | Credentials and secrets are stored **securely on the server side** and never exposed to the model, MCP arguments or logs. | **APPROVED**, mechanism open (14.4 F5) |
| D19 | **Production enablement deferred** until proper production authentication and authorisation are implemented. | **APPROVED** |
| D20 | MODERATE operations require **human approval by default**; autonomy only for a specific policy rule that is explicitly approved. | **APPROVED** |
| D21 | Initial database-update limits: MODERATE 1–5 keys, hard cap 25 keys, 30 s execution budget, 5 s lock timeout. | **APPROVED** |
| D22 | An approver **must not approve their own request** (separation of duties). | **APPROVED**, implementation PROPOSED |
| D23 | `insert_database_record`, `delete_database_record` and `reprocess_pipeline_batch` **deferred**; verification stays a backend step. | **APPROVED** |
| D24 | **VerbaLedger storage: immudb is the primary and authoritative backend** (revision R8). The 12 approved points are mapped in 11.13.2. JSONL is no longer described as authoritative and survives only as an optional export, backup or migration format. | **APPROVED**, not implemented. Feasibility F9 to F16 open |

### 14.2a Where each approved decision is recorded and what it requires before implementation

| ID | Recorded in | Prerequisite before the related capability can exist |
|---|---|---|
| D10 | 9.5.2, Diagram G | Separate approval for steps 5–8 of §15; internal interface design |
| D11 | 9.5.2, 9.6, 14.4 | Feasibility answers F1–F3; exact commands shown and separately approved; least-privilege verification |
| D12 | 9.4, 9.6, 9.9 Tool 3, §15 step 8 | The list stays empty. The first entry needs its own approval |
| D13 | 9.6, 14.4 | Feasibility answer F4; exact commands shown and separately approved |
| D14 | 9.6, 9.6.1, R12 | None now (no change). Any migration is a new design review |
| D15 | 9.7.1, 9.8.2, R13, §15 step 11 | Tests W-AUTO-01 to 03 pass in a non-production `_test` environment, then explicit enablement approval |
| D16 | 9.7.4, §15 step 4 | Approved implementation of `risk-policy-v2` and digest v2 with existing risk, approval and governance tests unedited |
| D17 | 7.6, 9.9 Tool 3 | Approved edit to `ROLE_PERMISSIONS` |
| D18 | 9.5.2, 11.12, R15, 14.4 F5 | Secret-storage mechanism chosen and separately approved before any secret exists |
| D19 | 9.5.3 gate GW7, R13, §15 step 11 | Production authentication and authorisation designed and implemented. Until then no production enablement |
| D20 | 9.7.1, 9.7.2 | Each auto-permitted MODERATE rule needs its own approval |
| D21 | 9.9, Tool 3 | Confirmed in implementation; any change needs approval |
| D22 | 7.6, R19, §15 step 4 | Approved implementation in the approval service with tests |
| D23 | 9.4 | Each deferred tool needs a new design review |
| D24 | 11.13, Diagram H, 11.11, 11.9 | Feasibility F9 to F16 answered. Separate approvals for: installing and configuring immudb, creating its users, secret storage, the new store implementation and any migration. Existing tests unedited (F16) |

### 14.3 Verified vs not verified in this phase

Verified by reading source: tool names, schemas, bounds, annotations, middleware, services, guard design, `ReadOnlyRepo` allow-list, permissions map, ledger/approval/recovery read functions, `reconcile` write behaviour. **Also verified for the R3 refinement:** the simulation server runs tools via `anyio.to_thread.run_sync` with default cancellation behaviour and the simulation engine sets only a login timeout (read of `app/mcp_server/server.py` and `app/db/connection.py`). **Also verified for revision R6 (read of `app/recovery/{actions,approvals,risk_policy,runner,workflow,auth}.py`, `app/governance/{workflow,gates,policy,actions}.py`, `app/services/{recoveries,container}.py`, `app/simulation/{service,pipelines,ports}.py`, `app/db/repository.py`, `app/config.py`):** the two existing governed actions, the strict parameter models, the three-class risk policy and its LOW-only autonomy flag (default off), approval binding, seal, TTL, single-use consumption and revalidation, the idempotency claim, the VSL gate order, runner order and status vocabulary, inline execution on approval and on policy authorisation, the `_test` plus allow-list target checks, the application connection used by recovery, the per-action approve-permission table, and the absence of any generic write, remediation or batch-reprocess capability. **Not verified:** any live database connectivity, `dq_reader`, passing of any test suite, and runtime behaviour of the MCP servers (no process was started and no SQL was run).

### 14.4 Unresolved technical feasibility questions (recorded, not decided)

These follow from approved decisions. No answer is assumed, and nothing here is decided by this document.

| ID | Question | Depends on |
|---|---|---|
| F1 | Can SQL Server on this machine (local instance with Windows authentication) grant a dedicated Windows service identity the narrow rights in 9.6 (SELECT and column-level UPDATE on listed `_test` tables only), and can that be verified with a fail-closed permission check like the existing read-only preflight? | D11 |
| F2 | Which Windows service account type is feasible on this host (for example a dedicated local service account, a virtual service account or a managed service account), and how are the earlier unresolved Windows account password-policy findings avoided for it? | D11 |
| F3 | A Windows service is not a child process of the API. How does the backend reach the executor with an access-controlled local channel that only the backend can use (for example an ACL-restricted named pipe or loopback with a sealed grant), and how is the executor started, stopped and supervised? This refines the "child process" wording in 9.5.2 and 11.12 without changing the approved split | D10, D11 |
| F4 | Is a separate read-only verifier identity feasible with the same Windows-identity approach, with SELECT only on the allow-listed tables, and can a guard like the Ecommerce identity check prove it? | D13 |
| F5 | Which server-side secret store is feasible for the delegation-token key, grant-seal key and gateway credential on this host, so secrets never appear in model context, MCP arguments or logs, and how are they rotated? | D18 |
| F6 | What does "proper production authentication and authorisation" consist of, since only a development token verifier exists and it refuses `APP_ENV=production`? | D19 |
| F7 | Can the existing approval store and ledger tolerate the new action types and digest v2 without invalidating existing approvals or ledger verification? | D16 |
| F8 | Can the simulation read path enforce a statement timeout (carried over from the R3 refinement), and does the 30 s write budget in D21 hold under the same driver constraints? | D21 |

| F9 | Does vsl-core 0.4.0 (`super-semantics-vsl`) allow an immudb-authoritative store with no local file? Its `ImmuDBLedgerStore` is documented as JSONL plus replication and its source is not installed here. Options (not decided): a vsl-core release, or an application-side `LedgerStore` implementation. Either needs approval | D24 |
| F10 | immudb behaviour to confirm against the pinned server and `immudb-py` versions: verified write and read calls, preconditions for atomic multi-key writes, user permission model, whether truncation or expiry can be disabled for the ledger database, Windows or container deployment on this host, and Python 3.10 client compatibility | D24 |
| F11 | Where the client keeps its trusted immudb state (last verified transaction id and hash) so a rollback of immudb is detectable, and whether a periodic external checkpoint is needed | D24 |
| F12 | Backup method, frequency, retention, and the human-approved procedure to re-baseline after a legitimate restore | D24 |
| F13 | Commit timeout and retry values, and whether the outbox for post-action evidence lives in the OperationsStore | D24 |
| F14 | The permission model for ledger export and export checking (a new permission or an existing one) | D24 |
| F15 | The exact secondary-index key design and how the 200,000 line and 128 MiB scan limits map to immudb reads | D24 |
| F16 | Existing tests assert JSONL as the default and immudb as JSONL plus replica. Changing that needs approved test updates, which conflicts with the standing rule not to edit tests to make them pass. The approach (new backend value, old path kept until retirement) needs an explicit decision | D24 |

---

## 15. Proposed implementation sequence

Each step needs separate approval; none is started.

Design approval and implementation approval stay **separate**, and every implementation step below needs its own explicit approval. None is started. Nothing is enabled by completing a step: enabling a write capability in an environment is itself a separate approval (gate GW9).

| Step | Work | Gate |
|---|---|---|
| 0 | **Done:** Phase 4 design approved; D10–D23 approved (revision R7). Phase 5 and implementation have not started. | Completed |
| 1 | **Pin the current state with tests** (T-RO-03/04/05, T-PERM-05, W-RO-01, W-EXI-01 run unedited). No behaviour change. | Tests only |
| 2 | Read-side foundations: `DataOpsRegistry`, per-call `ToolPolicy` against the trusted authentication context, Verba `GovernanceToolbox`, audit rows, size caps, schema pinning, retention classes. | Phase 5/6 implementation approval |
| 3 | `run_all_diagnostics` 50 s deadline (verify cancellation by test) and the docstring "eight → eleven" fix. | Separate approval (touches an MCP server) |
| 4 | **VSL governance integration:** `risk-policy-v2` (four classes), digest v2, `ActionSpec.risk` reconciliation, new action registration rules, per-rule `auto_permitted` flag, separation of duties. Existing risk, approval and governance tests unchanged. | Separate approval (D16, D20, D22) |
| 5 | **Human approval and governed execution:** Governance Gateway (internal endpoints, delegation token), operation records, `get_operation_status`, polling model for inline execution. No new write path yet. | Separate approval (D18) |
| 6 | **Separate writer identity and restricted writer service design review, then creation:** exact SQL shown first, no execution without approval; writer executor and grant protocol; verifier identity. | Separate approval and SQL approval (D11, D13) |
| 7 | **`dataops-writer` MCP server, MVP-1 tools:** `retry_pipeline`, `execute_data_quality_remediation`, `get_operation_status`, all delegating to the existing recovery path. Disabled by default. | Separate approval |
| 8 | **MVP-2:** `apply_database_update` with `WRITE_TARGET_ALLOWLIST` **left empty** (D12; the first entry is a later separate approval), the writer executor and the dedicated read-only verifier. Disabled by default. | Separate approval (D12, D17, D21) |
| 9 | **Chat UI and approval interface:** chat graphs wired to both registries, Governance & Approvals screens, and the Phase 2 UI copy changes (approval-executes wording, risk label source, "Open in Verba" for `operator`). UI work, not documentation. | UI phase approval |
| 10 | **End-to-end testing:** the full W-* suite, prompt-injection and concurrency tests, uncertain-outcome drills, ledger linkage. | Required before any enablement |
| 11 | **Enablement decision** per environment (LOW-risk autonomy flag, writer gates). Starts in a non-production `_test` environment. | Separate explicit approval (GW9, D15, D19) |
| 12 | Ecommerce: re-run the `dq_reader` verification, then decide D2. Independent of writes; Ecommerce is never a write target. | Separate approval, exact SQL first |
| 13 | Deferred tools (`insert_database_record`, `delete_database_record`, `reprocess_pipeline_batch`) each as a new design review. | Separate phases |
| 13a | **VerbaLedger immudb backend (D24):** answer F9 to F16, then separately approved steps: install and configure immudb (non-production first), create least-privilege users, secret storage, new store implementation with unchanged `LedgerReader` facade, parallel run, verified migration, switch authoritative backend, retire JSONL as authoritative. Must precede any production enablement. Not started | Separate approvals per sub-step |

---

*End of Phase 4 design. No implementation was performed.*
