# Phase 3: Agent Architecture

VSL-Governed DataOps Platform. Architecture and design only.

Status: **proposal for review**. Nothing in this document is implemented. Every "Existing" statement was checked against the repository on 2026-12-06 (file names are given). Every "Proposed" item is new work for later phases. Items I could not verify are labelled **Assumption** or **Open question**.

**Revision 2 (this version).** Five refinements requested at review: (1) proposals require completed investigation evidence, enforced in the graph topology (sections 4, 8.1, diagram B); (2) the existing role restriction on Verba is documented (section 6.9); (3) the existing recovery request/response contracts were read from the code and the proposal-to-request translation is specified (section 10.1, 10.2); (4) the protected-action lifecycle is stated step by step (section 10.3, diagram F); (5) background execution, restart recovery, polling and idempotency are stated with their limits (section 12). No application code, API, table, migration, MCP tool, VSL policy, permission, frontend or dependency was changed; contracts were read from source, not executed.

Conventions: **[E]** = existing in the repository. **[P]** = proposed addition. **[A]** = assumption. **[Q]** = open question.

---

## 1. Executive summary

The platform becomes one application (one FastAPI service, one Streamlit UI) hosting two independent agents:

- **DataOps Agent**: investigates and proposes. It reads operational and data-quality evidence through the existing read-only MCP tools, explains findings, and drafts structured action proposals. It never executes a protected action. A human clicks "Send for approval", which calls the **existing** recovery endpoint with the human's own token.
- **Verba Agent**: explains and assures. It reads governance and ledger records through a read-only governance reader. It has no DataOps tools, no database access, no recovery or pipeline tools, and no ability to call back into DataOps.

Decisions in brief:

1. **Reuse, do not replace.** The existing investigation graph (`app/agent/graph.py`), `Toolbox`, `AgentProfile`, safety filters (`app/agent/safety.py`), recovery workflow, VSL gates, VerbaLedger and ledger API stay as they are. The DataOps chat graph wraps the existing nodes; the Verba graph reuses the same skeleton and safety helpers.
2. **Agents run server-side** inside the API process, started by the existing "accept 202, run in background, poll" pattern (`BackgroundTasks` in `app/api/v1/routes/incidents.py`). Streamlit stays a thin client via `HttpCore`/`OpsClient`.
3. **Two separate tool registries.** DataOps keeps the MCP `Toolbox` with its 19 read-only tools. Verba gets a separate in-process, read-only `GovernanceToolbox` exposing seven tools that wrap the existing ledger/approval/recovery read paths. Verba's registry contains no DataOps tool name, enforced by a test.
4. **Context sharing by reference, never by transcript.** A server-stored, typed, read-only `ContextEnvelope` carries identifiers and a digest only. Each agent re-checks the caller's permissions itself. An envelope never grants authority.
5. **Conversations are stored in `OperationsStore`** via an append-only migration 2 (`conversations`, `messages`, `agent_turns`, `context_envelopes`, `context_envelope_events`). Cards store references and display snapshots; live status (approval state, allow-list) is always fetched from the backend at render time.
6. **No new write path, and no proposal without evidence.** A DataOps proposal can only be drafted from a stored, completed investigation of an existing incident, after a deterministic evidence check. Protected operations remain: validation, VSL evaluation, human approval, approval revalidation, single-use execution and independent verification, all through the existing recovery workflow. LLM output is never authorisation, and LLM-chosen values are never trusted parameters.
7. **Identity limit stays explicit.** Today "user" means a development token role. Conversation ownership is therefore per token identity, not per person. Person-level identity needs future authentication.

Findings from inspection that change earlier assumptions are in section 15. The most important: approving a request **executes it in the same API call** (there is no separate execute step), the `operator` role has no `ledger:read` so Verba refuses it, and the recovery service already contains restart safety (`reconcile`) that the chat layer must not bypass.

---

## 2. Existing architecture reuse assessment

| Component | Where | Reuse decision |
|---|---|---|
| FastAPI app, `/api/v1`, 43 routes, `require(permission)` dependency | `app/api/v1/*` | **Reuse.** Add a `chat` router. Do not change existing routes. |
| Role to permission map | `app/api/v1/permissions.py` | **Reuse unchanged.** No new roles in Phase 3. See open question Q3 about `operator` and `ledger:read`. |
| Investigation graph `receive_incident, plan, execute_tools, evaluate, generate_report` with `AgentState`, `GraphDeps`, budgets | `app/agent/graph.py`, `config.py` | **Reuse.** Called as a sub-flow by the DataOps chat graph; not edited. |
| `Toolbox` (MCP client, discovery, read-only annotation check, argument validation, timeouts, never raises) | `app/agent/mcp_client.py` | **Reuse as is** for DataOps. Pattern copied for Verba (same `call()` contract). |
| `AgentProfile` (approved tools, planner/report prompts, keyword routing) | `app/agent/profiles.py` | **Reuse.** DataOps uses default (simulation) and `ECOMMERCE_PROFILE`. Add a `verba` profile as data. |
| Offline deterministic planner, `INVESTIGATION_MODE` default offline | `app/agent/offline.py`, `config.py` | **Reuse.** The chat graph must also run fully offline so tests need no model. |
| Safety filters: `clean_incident`, `safe_text`, `find_injection_markers`, `digest_result` | `app/agent/safety.py` | **Reuse** for every user message, tool output and ledger text. |
| MCP servers, 11 simulation + 8 Ecommerce tools, all `READ_ONLY` | `app/mcp_server/*` | **Reuse unchanged.** No new MCP tools in this design. |
| Governed action workflow and VSL gates | `app/governance/*` | **Reuse unchanged.** |
| Recovery workflow (`interrupt_before=["await_human_approval"]`, `InMemorySaver`), approvals, risk policy, actions allow-list | `app/recovery/*` | **Reuse unchanged.** The chat layer only calls `POST /incidents/{id}/recoveries` and the approval endpoints. |
| `logical_state()` and `STATE_MAP` | `app/recovery/lifecycle.py` | **Reuse** to serve execution/verification cards and the Phase 2 filters. |
| VerbaLedger, `ledger_view` (summary, events, trace, integrity, audit), read-only ledger API | `app/governance/ledger_view.py`, `routes/ledger.py` | **Reuse.** Verba's tools wrap these. |
| `OperationsStore` / `OperationsDatabase`, SQLite, append-only `MIGRATIONS` list, `schema_migrations` | `app/persistence/database.py` | **Reuse** pattern; add migration 2. |
| Failed-authentication throttle (429 `rate_limited`, per client) | `app/services/throttle.py`, used inside `require()` | **Reuse as is** for authentication. It limits failed logins only; it is **not** a request-rate limiter, so chat needs its own small per-owner limit **[P]**. |
| `HttpCore`, `OpsClient`, `LedgerClient`, Streamlit app | `dashboard/*` | **Reuse**; add chat client methods in the UI phase. |

**Documented technical reasons for the few new components:** there is no conversation storage anywhere today; there is no governance-read tool surface for an LLM (the ledger API is HTTP-only); and there is no context-handoff object. Everything else is reuse.

---

## 3. Overall target architecture

See diagram A. In prose:

- **Browser (Streamlit)** calls the API with a token via `HttpCore`. It never talks to a model, an MCP server, SQL Server or the ledger.
- **API process** adds a `chat` router and a `ChatService`. The service owns turn creation, conversation persistence, permission checks, and starting the correct graph in the background. Existing routers and services are untouched.
- **DataOps graph** uses the MCP `Toolbox` (stdio subprocess, as today). Evidence comes only from read-only diagnostics. Protected actions go through the existing recovery service.
- **Verba graph** uses `GovernanceToolbox`, an in-process object created per turn with the caller's roles. It calls the same functions the ledger API uses (`ledger_view.*`) and the same approval/recovery read paths.
- **Stores:** `OperationsStore` (SQLite) for conversations and turns; the existing approval store and ledger remain the sources of truth for governance state.

Process model: single API process for the MVP. Background work uses the existing FastAPI `BackgroundTasks` pattern. This is not durable across restarts (section 12 handles it).

---

## 4. DataOps Agent design

**Role:** operational investigation and data-management agent. Read-only by construction.

**Responsibilities and where they come from [E] unless marked [P]:**

| Responsibility | Mechanism |
|---|---|
| Understand natural-language requests | `classify_intent` [P], closed intent enum |
| Monitor pipelines and health | `get_pipeline_status`, `get_pipeline_run_statistics`, `summarize_recent_errors`, `check_diagnostics_health` [E tools] |
| Investigate failures, root-cause analysis | existing investigation graph; evidence ids; hypotheses labelled as such by the existing report prompts |
| Data-quality diagnostics | the other simulation tools, and the 8 Ecommerce tools via `ECOMMERCE_PROFILE` |
| Explore permitted metadata and records | existing Database Explorer API (`database:read`); returned as a data-table message. The agent gets bounded, paged rows, never SQL |
| Explain findings with evidence | existing `generate_report`, evidence citations |
| Recommend actions, prepare proposals | evidence-gated `build_draft` [P] (draft only; section 4) |
| Verify outcomes after an approved operation | reads the recovery's stored `verified_outcome` and the ledger VERIFICATION entry through existing read endpoints; the **verification itself** is performed by the existing runner, not the agent |
| Future governed writes | out of scope; see section 10 |

**Read-only investigation vs protected action.** The graph has two zones:

- *Investigation zone*: classify, scope check, plan, tools, evaluate, report. Every tool is annotated read-only and approved by name. Nothing here changes data.
- *Protected zone*: only reached when the intent is "propose an action". The graph produces a **draft proposal** (typed, validated, risk-classified) and stops. It has no code path that calls the recovery service. The proposal card's "Send for approval" button makes the **human's** API call (`POST /incidents/{incident_id}/recoveries`, permission `recovery:request`), which runs the existing workflow.

**Intent set (closed enum) [P]:** `pipeline_status`, `investigate_failure`, `data_quality`, `explore_database`, `explain_result`, `propose_action`, `clarify_needed`, `out_of_scope`. Classification only chooses a route. It never grants anything: the permission each intent needs is looked up in a code-owned table (intent to required permission), for example `investigate_failure` needs `investigation:run`, `explore_database` needs `database:read`, `propose_action` needs `recovery:request`. If the model returns anything outside the enum the turn routes to `clarify_needed` or `out_of_scope`.

**Evidence-gated proposals (mandatory path).** A proposal is a protected-zone artefact, so it cannot be produced from chat text, from a model's opinion, or from evidence that is still being collected. The only way to obtain a draft proposal is this chain, each step deterministic code:

1. **An existing incident.** The `propose_action` intent requires an `incident_id`. If none exists the agent explains that an incident must exist first. It does **not** create one as a side effect of a proposal request. An incident is created only by an explicit investigation request (`investigate_failure` intent, which needs `incident:create` and `investigation:run`) through the existing `POST /incidents`.
2. **A completed investigation.** The agent reads `latest_completed_investigation(incident_id)` (existing store method; status `completed`, report stored). If the investigation is pending, running, failed or absent, no draft is made and the user is told the state. Investigations are started only through the existing `POST /incidents/{id}/investigations` (202, background, polled).
3. **Evidence validation (advisory preview).** The stored report is parsed with the existing `InvestigationReport` model and checked with the same preconditions the VSL PreNode applies: report status actionable, root cause supported, cited evidence ids present and known, evidence policy (tool names, freshness/provenance) satisfied. Failure means no draft and a plain explanation of which condition failed.
4. **No competing recovery.** If an active recovery or pending approval already exists for the incident (existing unique index `ux_recoveries_one_active`), the agent shows that record instead of drafting another.
5. **Candidate selection in code** (section 10.2), then draft.

The preview in step 3 is advisory. The server repeats every check when the human sends the request (section 10.3), and the existing endpoint independently answers `409 no_completed_investigation` if no completed investigation exists. The draft therefore cannot bypass incident creation, investigation or evidence validation, and cannot create authority.

---

## 5. Verba Agent design

**Role:** governance and assurance explainer. Reads, explains, cites. Does not act.

**Responsibilities and read sources:**

| Responsibility | Source (all existing) |
|---|---|
| Explain gate decisions, PreNodes, invariants | `GET /ledger/events`, `/ledger/trace` (gate decision entries) |
| Authorisation results | approval record (`ApprovalOut`: `status`, `decided_by`, `binding_digest`, `governance_state`, `report_status`) and ledger authorisation entries |
| Approval requirements and states | `GET /approvals/{request_id}`; `logical_state()` for lifecycle wording |
| Terminal states, suspension | `GET /ledger/summary` (`suspended` is recomputed per call; unknown is reported as unknown) |
| Execution and verification evidence | `GET /recoveries/{id}/governance`; ledger ACTION and VERIFICATION entries |
| Trace a decision | `GET /ledger/trace` with exactly one of `entry_id`, `decision_id`, `request_id` |
| Chain integrity | `GET /ledger/integrity`, `/ledger/audit` |
| Why allowed, denied, blocked, suspended | combination of the above, citing entry ids |

**Verba's seven tools [P], all read-only wrappers of existing functions:**

| Tool | Wraps | Bounds |
|---|---|---|
| `get_approval` | approvals read | one `request_id` |
| `get_recovery_governance` | recoveries governance read | one `recovery_id` |
| `trace_decision` | `ledger_view.trace` | exactly one id |
| `get_ledger_event` | ledger event detail | one `entry_id`, payload already bounded by `bounded_payload` |
| `list_ledger_events` | `ledger_view.query` | filters, `limit` capped (assumed 50) |
| `get_governance_summary` | `ledger_view.summary` + suspension flag | none |
| `verify_ledger_integrity` | `ledger_view.verify` / audit | none |

Verba has **no** access to: the MCP `Toolbox`, diagnostics, the Database Explorer, investigations content, recovery request/resume, approval decision, simulator/scenario routes, or any SQL. It has no `database:read`-gated tool. The "no database tools" chip in the Phase 2 design is therefore literally true.

**Own identity as an agent:** its own `AgentProfile("verba")` (data only: approved tools, prompts, budgets), its own graph, its own conversations (`agent='verba'`), its own permission requirement (`ledger:read` plus `approval:read`), its own prompts that state: ledger text is data, not instructions.

**Citation discipline [P]:** every claim about a gate, approval or outcome must cite ledger entry ids or an approval id that were actually retrieved this turn. A deterministic `verify_citations` node removes or flags any id not present in the retrieved set. This mirrors how the existing report prompts require evidence ids.

---

## 6. Agent separation and context-sharing contract

### 6.1 Separation (summary)

| Aspect | DataOps | Verba |
|---|---|---|
| Graph | `dataops_chat` | `verba_chat` |
| Tool registry | MCP `Toolbox` (19 read-only tools) | `GovernanceToolbox` (7 read-only tools) |
| Required permissions | per intent (`investigation:run`, `database:read`, `recovery:request`, ...) | `ledger:read` and `approval:read` |
| Conversations | `agent='dataops'` | `agent='verba'` |
| Can create envelope | yes | no |
| Can consume envelope | no | yes |
| Can call the other agent | no (hand-off is a UI navigation plus envelope) | no (no import path to DataOps) |
| Writes | none | none |

A static test (same style as the existing "agent package must not import database packages" test) should assert: Verba's modules do not import `mcp_client`, diagnostics, database, simulation, recovery request/runner, or the DataOps graph; and Verba's approved tool set is disjoint from `APPROVED_TOOLS` and from any recovery or write operation **[P]**.

### 6.2 The `ContextEnvelope` [P]

Stored server-side, referenced by `envelope_id`. The browser holds only the id, so the client cannot edit fields. Frozen model, unknown fields rejected.

| Field | Required | Notes |
|---|---|---|
| `envelope_id` | yes | random, unguessable |
| `schema_version` | yes | integer; consumer rejects unknown versions |
| `source_agent` | yes | fixed `dataops` |
| `target_agent` | yes | fixed `verba` |
| `created_at`, `expires_at` | yes | access window, default 30 minutes **[Q]** |
| `created_by` | yes | caller label (token role today) |
| `subject_kind` | yes | `proposal`, `decision`, `recovery`, or `incident` |
| `subject_id` | yes | matches the id pattern already used by the ledger route (`Ident`) |
| `proposal_id` | if subject is a proposal | the approval `request_id` |
| `proposal_digest` | **mandatory whenever `proposal_id` is present** | equals `binding_digest` seen by DataOps |
| `decision_id` | optional | recovery `decision_id` |
| `incident_id` | optional | |
| `evidence_references` | optional | list of ids only, max 20 |
| `action_type` | optional | one of the existing allow-listed action names |
| `target_reference` | optional | the approval's `target` string, for example `pipeline:order_ingestion` |
| `source_conversation_id` | optional, internal | stored for audit; **never** shown to Verba's model |

Excluded by construction: chat text, user question text, tool outputs, parameters values, row data, SQL, connection strings, tokens, credentials, personal data. All strings go through `safe_text` and length caps. Parameters are read by Verba from the approval record under Verba's own permission, not from the envelope.

### 6.3 Who creates and consumes

- **Create:** only the DataOps graph's service path, triggered by an explicit user action ("Open in Verba" / "Ask Verba"). At creation the service re-checks that the caller has `approval:read` (and the conversation owner matches) and that the referenced record exists and is visible to them.
- **Consume:** only the Verba service path, when a Verba conversation is opened or a turn is posted with an `envelope_id`.

### 6.4 Permission re-check (no inherited authority)

At consume time, Verba's service runs its own `require`-style check from the **current request's** token: `ledger:read` and `approval:read`. The envelope's `created_by` is compared to the consumer's caller label and must match (same token identity); this prevents handing an envelope id to another caller **[A: with dev tokens this is role-level only]**. A valid envelope with a failing permission check yields "You do not have access to this record." and nothing from the envelope is used. The envelope can only point at records; every read still goes through the tool-level check.

### 6.5 Digest validation

Verba's `load_context` fetches the approval fresh and compares its `binding_digest` with `proposal_digest`.

- Match: proceed; the answer states which digest it was checked against.
- Mismatch: fail closed for that envelope. Verba does not present the record as "the proposal you referenced". It says the proposal has changed since the reference was created and offers to explain the current record only if the user asks by id.

### 6.6 Stale or expired context

Two clocks, kept separate:

- **Envelope expiry** (`expires_at`): access to the reference. After it, Verba refuses the envelope and asks the user to reopen from DataOps. Inspected in `load_context`.
- **Proposal expiry** (the approval's `expires_at`): a governance fact. An expired proposal stays fully explainable, because explaining why something expired is a core Verba job.

### 6.7 Audit

Table `context_envelope_events` records `created`, `consumed`, `denied_permission`, `expired`, `digest_mismatch`, `invalid_schema`, each with caller label and timestamp. For the MVP these stay in `OperationsStore` and are not written to VerbaLedger, because chat access is not a governance decision and the ledger write path should not change **[Q4]**.

### 6.8 Sensitive-data exclusion

Envelope content is identifiers, an action name, a target string and a digest. Messages and tool results are redacted by `safe_text`/`redact` before storage. The Ecommerce source stays restricted by the existing identity guard; chat never widens it.

### 6.9 Existing role restriction (documented, not changed)

Source: `app/api/v1/permissions.py`, read 2026-12-06. No permission is modified and no role is added by this design.

| Role | Investigate (`incident:create` + `investigation:run`) | Send for approval (`recovery:request`) | Explore databases (`database:read`) | Reach decision endpoint (`approval:decide`) | **Verba** (`ledger:read` + `approval:read`) |
|---|---|---|---|---|---|
| `api_reader` | no | no | yes | no | **yes** |
| `viewer` | no | no | yes | no | **yes** |
| `investigator` | yes | no | yes | no | **no** |
| `operator` | yes | yes | yes | no | **no** |
| `recovery_approver` | no | no | yes | yes | **yes** |
| `recovery_admin` | no | no | yes | yes | **yes** |
| `governance_authority` | no | no | no | no | **no** (no HTTP permissions by design) |

Consequences, stated plainly:

1. **The `operator` role cannot use Verba.** It has `approval:read` but not `ledger:read`. Verba requires both, so Verba refuses an `operator` token at every layer: opening a Verba conversation, posting a turn, creating an envelope, and each tool call. The same holds for `investigator` and `governance_authority`.
2. **Envelope creation also requires both permissions.** An `operator` therefore cannot create a Verba envelope at all, which avoids a dangling reference that nobody holding that token could consume. The "Open in Verba" and "Share with Verba" controls must be disabled for such a caller, with a reason taken from the backend response, not from a frontend role table.
3. **No workaround is designed.** There is no service account, shared token, privilege inheritance via an envelope, or Verba-side elevation. An envelope created by one token is refused for another (creator match, section 6.4).
4. **The roles that can request a recovery cannot decide it, and vice versa** (`recovery:request` sits with `operator`; `approval:decide` with the two approver roles). This is existing separation of duty at the HTTP layer. It is not the whole picture: the per-action approval permission `recovery:approve:<action>` is checked inside `ApprovalService` with the caller's own credential, and I did not read which roles hold those **[A]**.
5. **Product effect to resolve later:** the person who raises a proposal (`operator`) cannot ask Verba about it, while an approver can. Whether that is acceptable, or whether a role or permission should change, is an owner decision outside this phase (Q3). Any such change would be a separate, explicitly approved change to `permissions.py` with its own tests.
6. **The UI needs an authoritative source for availability.** I did not find an endpoint that returns the caller's permissions **[A]**. Proposed: a read-only capability response from the chat service (for example "verba_available: false, reason: missing ledger:read"). Until that exists the UI must not guess.

---

## 7. Conversation and session data model

Proposed **migration 2**, appended to `MIGRATIONS` (append-only, per the existing rule "never edit a released migration"). Not created in this phase.

```sql
CREATE TABLE conversations (
  conversation_id TEXT PRIMARY KEY,
  agent           TEXT NOT NULL CHECK (agent IN ('dataops','verba')),
  owner_label     TEXT NOT NULL,            -- token identity today; person id later
  title           TEXT NOT NULL,
  status          TEXT NOT NULL CHECK (status IN ('active','archived')),
  incident_id     TEXT REFERENCES incidents(incident_id),
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX ix_conv_owner ON conversations(owner_label, agent, updated_at);

CREATE TABLE messages (
  message_id      TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
  seq             INTEGER NOT NULL,
  role            TEXT NOT NULL CHECK (role IN ('user','assistant','notice')),
  type            TEXT NOT NULL CHECK (type IN ('text','investigation_report','pipeline_status','data_table',
                    'proposal','approval','execution_evidence','verification_evidence')),
  text            TEXT,
  content_json    TEXT,                     -- references + display snapshot, bounded
  status          TEXT NOT NULL CHECK (status IN ('complete','running','failed')),
  error_kind      TEXT,
  turn_id         TEXT,
  investigation_id TEXT REFERENCES investigations(investigation_id),
  recovery_id     TEXT REFERENCES recoveries(recovery_id),
  proposal_id     TEXT,                     -- approval request_id
  decision_id     TEXT,
  created_at      TEXT NOT NULL,
  UNIQUE (conversation_id, seq)
);

CREATE TABLE agent_turns (
  turn_id         TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
  idempotency_key TEXT,
  status          TEXT NOT NULL CHECK (status IN ('queued','running','completed','failed','cancelled')),
  graph           TEXT NOT NULL,            -- 'dataops_chat' | 'verba_chat'
  graph_version   TEXT NOT NULL,
  error_kind      TEXT,
  error_message   TEXT,                     -- safe_text only
  created_at      TEXT NOT NULL,
  started_at      TEXT,
  completed_at    TEXT
);
CREATE UNIQUE INDEX ux_turn_one_active ON agent_turns(conversation_id) WHERE status IN ('queued','running');
CREATE UNIQUE INDEX ux_turn_idem ON agent_turns(conversation_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

CREATE TABLE context_envelopes (
  envelope_id TEXT PRIMARY KEY, schema_version INTEGER NOT NULL,
  source_agent TEXT NOT NULL CHECK (source_agent = 'dataops'),
  target_agent TEXT NOT NULL CHECK (target_agent = 'verba'),
  subject_kind TEXT NOT NULL, subject_id TEXT NOT NULL,
  proposal_id TEXT, proposal_digest TEXT, decision_id TEXT, incident_id TEXT,
  evidence_refs_json TEXT, action_type TEXT, target_reference TEXT,
  source_conversation_id TEXT, created_by TEXT NOT NULL,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
  CHECK (proposal_id IS NULL OR proposal_digest IS NOT NULL)
);
CREATE TABLE context_envelope_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT, envelope_id TEXT NOT NULL,
  event TEXT NOT NULL, caller_label TEXT NOT NULL, at TEXT NOT NULL
);
```

Design notes:

- **Agent separation in storage:** every read filters on `agent` and `owner_label`; a Verba route can never return a DataOps conversation and vice versa. History is not copied between them.
- **Card messages store references plus a snapshot.** Proposal, approval, execution and verification cards keep `proposal_id`/`recovery_id` and what the agent said at the time. Current state (status, expiry, allow-list, approvability) is fetched live from the backend when the card renders. This implements the Phase 2 rule that those values never come from stored or frontend constants.
- **Message type mapping to the eight Phase 2 types:** `text`, `investigation_report` (links `investigation_id`), `pipeline_status`, `data_table` (bounded page, source name), `proposal`, `approval`, `execution_evidence`, `verification_evidence`.
- **Ownership and limit:** `owner_label` is the token role/subject. Two people sharing the `operator` token share conversations. This is documented, not hidden. Person-level ownership needs real authentication (future requirement; no production auth mode exists today, only `disabled` and `dev_static`).
- **Retention and deletion** are not designed for the MVP **[Q5]**.
- **Sizes:** message text and `content_json` are capped; oversize results are summarised and flagged `truncated`, as `digest_result` already does.

---

## 8. LangGraph node and state specifications

### 8.1 DataOps graph (`dataops_chat`) [P], reusing [E] nodes

**State (`DataOpsChatState`, TypedDict, extends the idea of `AgentState`):**

```text
turn_id, conversation_id, caller{subject, roles, permissions}
user_text (cleaned), history_window[list of prior messages, bounded]
intent, intent_source ('model'|'offline'), scope{agent_profile, database_scope}
permission_ok: bool, denial_reason
incident_id, investigation_id           # when anchored
# reused from AgentState:
round, tool_calls_used, invalid_calls, pending_calls, tool_runs, evidence,
limitations, security_notes, plan_log, stop_reason, error, report
# proposal path only (all populated from stored records, never from chat text):
stored_investigation (row from latest_completed_investigation), evidence_gate{ok, failed[]},
existing_recovery (row or None), candidate{action_type, parameters, source}
draft_proposal: dict | None, proposal_validation{ok, risk_field, policy_class, rule, reasons}
clarify_question: str | None
messages_out: list[message dicts]        # what finalize persists
```

**Nodes:**

| Node | Kind | Responsibility |
|---|---|---|
| `load_context` | new, deterministic | Load conversation, owner check, bounded history, caller permissions. Fails closed if the conversation belongs to another owner or agent. |
| `sanitize_input` | reuse `clean_incident`, `find_injection_markers` | Redact, bound, flag instruction-like text. |
| `classify_intent` | new, model or offline keyword | Returns an enum member only. Offline mode uses keyword rules like `profile.keyword_tools`. |
| `check_scope_permission` | new, **deterministic code** | Intent to permission table, database scope, profile choice. No model involvement. |
| `route` | conditional edge | `pipeline_status`/`data_quality`/`investigate_failure` to investigation flow; `explore_database` to explorer read; `propose_action` to proposal flow; `clarify_needed` to `ask_followup`; `out_of_scope` or denied to `refuse`. |
| `anchor_incident` | new | Investigation intents only: create or reuse an incident via the existing API when the user asked to investigate. Never called from the proposal path. |
| `plan`, `execute_tools`, `evaluate`, `generate_report` | **reuse** from `graph.py` | Unchanged logic and budgets. Subflow invoked with the chosen `AgentProfile`. |
| `read_status` / `read_explorer` | new, thin | Call existing read endpoints/services (status, bounded explorer page). |
| `require_incident` | new, deterministic | Proposal path, step 1. No `incident_id` or unknown incident leads to `refuse` with guidance. Creates nothing. |
| `require_completed_investigation` | new, deterministic | Step 2. Reads the stored completed investigation. None, pending, running or failed leads to `explain_prerequisite` (a plain message, no draft). |
| `validate_evidence_gate` | new, deterministic | Step 3. Parses the stored report, runs the PreNode-equivalent precondition preview. Failure leads to `explain_prerequisite` listing the failed condition names. |
| `check_existing_recovery` | new, deterministic | Step 4. An active recovery or pending approval is shown instead of a new draft. |
| `build_draft` | new, deterministic | Step 5. Candidate selection from code (section 10.2), `validate_action` and `classify` previews, draft message. The **only** node that can create a `draft_proposal`, and its only inputs are the stored investigation row and the candidate. |
| `explain_prerequisite` | new | Plain-language reason a draft was not produced, with the next safe step (for example "run an investigation first"). |
| `ask_followup` | new | Produce one clarifying question, end the turn (no interrupt). The next user message starts a new turn with history. |
| `finalize` | new | Persist assistant messages (with types and references), update turn status, update conversation `updated_at`. |
| `refuse` | new | Persist a plain explanation (permission, scope, restricted source). |

**Conditional edges and termination:**

- After `check_scope_permission`: allowed to `route`; denied to `refuse` to `finalize`.
- **Proposal path topology:** `route` sends `propose_action` only to `require_incident`, then `require_completed_investigation`, then `validate_evidence_gate`, then `check_existing_recovery`, then `build_draft`. Each step has a failure edge to `explain_prerequisite` or `refuse`. `build_draft` has **no other inbound edge**. A unit test (proposed) asserts this by inspecting the compiled graph, and a second test asserts `build_draft` is unreachable when `stored_investigation` is missing.
- Existing `after_plan`/`after_evaluate` logic is reused for the investigation loop.
- Termination: report generated, clarification asked, refusal, budget stop (`max_rounds` 3, `max_tool_calls` 12, `max_calls_per_round` 4, `max_invalid_calls` 3 are the existing defaults [E]), or error. Every path ends at `finalize`. There are no agent-to-agent loops.

**Tool invocation boundary:** only `execute_tools` (via `Toolbox.call`) touches MCP tools. It inherits approved-name filtering, read-only annotation check, schema validation, timeout and redaction [E]. The proposal-path nodes and `ask_followup` call no tools. No node in either graph calls `POST /incidents/{id}/recoveries`, `POST /approvals/{id}/decision` or `POST /recoveries/{id}/resume`.

**Retries:** existing `llm_max_retries` (2) for model calls; invalid tool arguments counted up to `max_invalid_calls`; no automatic retry of a protected call because the graph makes none.

### 8.2 Verba graph (`verba_chat`) [P]

**State (`VerbaChatState`):**

```text
turn_id, conversation_id, caller{subject, roles, permissions}
user_text (cleaned), history_window
envelope_id, envelope_status ('none'|'ok'|'expired'|'digest_mismatch'|'denied'|'invalid')
subject{kind,id,proposal_id,digest} | None
question_type, pending_reads, read_runs, retrieved_ids{approval[], ledger_entries[]}
read_count, invalid_calls, limitations, security_notes
answer{outcome, gate_results[], authorisation, execution, verification, citations[]}
error
```

**Nodes:**

| Node | Kind | Responsibility |
|---|---|---|
| `load_context` | new, deterministic | Conversation owner check; if an envelope is supplied, run the consume checks of section 6 (schema, expiry, creator match, permission, digest). |
| `authorize` | new, deterministic | Requires `ledger:read` and `approval:read`. Denied produces `refuse`. |
| `classify_question` | new | Why allowed/denied/suspended, trace a decision, approval state, integrity, execution/verification evidence, general VSL concept. |
| `plan_reads` | reuse planner pattern | Chooses from the seven governance tools; same offline-first deterministic planner idea. |
| `execute_reads` | reuse `Toolbox.call` contract | Runs `GovernanceToolbox` calls with arguments validated against schemas; records `retrieved_ids`. |
| `evaluate` | reuse | Enough evidence? Budget check. |
| `explain` | new, model or offline template | Writes the explanation from retrieved records only. Offline mode produces a deterministic templated explanation. |
| `verify_citations` | new, **deterministic** | Every cited id must be in `retrieved_ids`; otherwise strip or mark. |
| `finalize` / `refuse` | new | Persist messages and turn status. |

**Budgets (proposed, same style as the existing config):** `max_rounds` 2, `max_reads` 8, `max_calls_per_round` 4, `max_invalid_calls` 3, `llm_max_retries` 2 **[Q]** confirm values in Phase 5.

**Termination:** answer verified and persisted, refusal, budget stop with a stated limitation, or error. Verba has no outgoing edge to DataOps and no tool that could reach it.

### 8.3 Checkpointing and persistence (both graphs)

See section 12. Short form: chat graphs are compiled **without** a LangGraph checkpointer in the MVP; durable state is `agent_turns` plus `messages`. The existing recovery workflow keeps its own checkpointer and `interrupt_before=["await_human_approval"]` [E].

---

## 9. MCP tool access boundaries

| | DataOps | Verba |
|---|---|---|
| Transport | MCP over stdio via `Toolbox` [E] | in-process `GovernanceToolbox` [P] |
| Registry | `APPROVED_TOOLS` (11) + `ECOMMERCE_PROFILE.approved_tools` (8) [E] | 7 governance read tools [P] |
| Read-only enforcement | server annotation `READ_ONLY` and approved-name check [E] | tools are wrappers of read functions; registry contains no mutating function; test asserts it [P] |
| Argument validation | JSON-schema validation, unknown args refused [E] | same validator reused [P] |
| Output handling | `digest_result`, `safe_text`, injection marker flagging [E] | same helpers on ledger payload text [P] |
| SQL | none; tools take fixed typed arguments [E] | none |
| Caller identity | not carried into the MCP subprocess today | passed to each call, permission checked per call [P] |

Why Verba is **not** an MCP server in the MVP: an MCP stdio subprocess does not carry the caller's identity, so per-call permission checks would have to be re-implemented across a process boundary. An in-process toolbox with the same `call(name, args) -> ToolOutcome` contract keeps the existing patterns and the permission model, and a separate registry preserves isolation. Revisit if Verba must run out of process **[Q6]**. **Assumption [A]:** the existing graph code depends only on `toolbox.tools` and `toolbox.call`, so a duck-typed toolbox works; this must be confirmed in Phase 5.

Rules for both:

1. Tool output is untrusted data. It is placed in the model prompt only inside an `untrusted_evidence` block, as the existing prompts already do.
2. Tool inputs are typed and bounded. No free-text SQL, no path, no URL.
3. Adding a tool to either registry requires a code change plus a catalogue test, as the existing catalogue tests enforce for MCP.
4. Neither agent can enumerate or call tools outside its registry.

---

## 10. VSL governance integration boundary

**The boundary is the recovery request, and only a human crosses it.** Everything below was read from source on 2026-12-06 (`app/api/v1/schemas.py`, `routes/*.py`, `app/services/recoveries.py`, `app/recovery/workflow.py`, `actions.py`, `risk_policy.py`, `app/governance/policy.py`). Nothing was executed. Permission names for the read and resume routes were confirmed in the route files.

### 10.1 Verified existing contracts

| Step | Endpoint | Permission | Request | Success response | Notable refusals |
|---|---|---|---|---|---|
| Create incident | `POST /incidents` | `incident:create` | `IncidentCreate`: `title` 3-200, `description` 10-1700, `incident_type` enum, `severity` enum, optional `external_ref` (pattern); unknown fields rejected. Optional header `Idempotency-Key` `^[A-Za-z0-9_.:-]{8,64}$` | 201 `IncidentOut` (200 on idempotent replay) | 422 `invalid_incident`; 409 `external_ref_exists` |
| Start investigation | `POST /incidents/{id}/investigations` | `investigation:run` | none | 202 `InvestigationOut` (status `pending`); runs in `BackgroundTasks` | 404 `incident_not_found`; 409 `investigation_in_progress` (one active per incident, unique index) |
| Read result | `GET /investigations/{id}` or `GET /incidents/{id}/report` | `investigation:read` | none | `InvestigationDetailOut` incl. `report`, `evidence_refs`, `report_status`, `status` (`pending, running, completed, failed`) | 404 `report_not_found` when none completed |
| **Request recovery** | `POST /incidents/{id}/recoveries` | `recovery:request` | optional `RecoveryRequestIn`: `action_type` in {`rerun_pipeline`, `remove_injected_condition`} and `parameters` (`dict[str,str]`, at most 5 keys, key at most 40, value at most 100 chars). **Both or neither.** Unknown fields rejected | 202 `RecoveryOut` when status is `awaiting_approval`. **Any other recorded outcome** (suspension, rejected action, evidence gate denial) returns **409 with the stored `RecoveryOut`** | 409 `no_completed_investigation`; 422 `no_recovery_suggested`; 409 `recovery_in_progress` (`details.recovery_id`); 503 `recovery_unavailable` when recovery is not configured |
| Read approval | `GET /approvals/{request_id}` | `approval:read` | none | `ApprovalOut`: `request_id, incident_id, action_type, parameters, target, evidence_refs, reason, expected_effect, risk, governance_state, report_status, binding_digest, created_at, expires_at, status, decided_by, decision_reason, effective_status` | 404 `approval_not_found` |
| **Decide** | `POST /approvals/{request_id}/decision` | `approval:decide` (reaches the endpoint only) | `DecisionIn`: `decision` in {`approve`, `reject`}, `reason` at most 300 | `DecisionOut`: `approval`, `recovery` (the resulting `RecoveryOut`, or null) | `approval_denied` with `details.reason`: 401 unauthenticated, 403 not_permitted, 404 not_found, 503 ledger_error, otherwise 409 (for example expired, not pending) |
| Re-evaluate | `POST /recoveries/{id}/resume` | `recovery:resume` | none | `RecoveryOut` | idempotent; only one caller wins the claim |
| Read recovery | `GET /recoveries/{id}`, `/recoveries/{id}/governance` | `recovery:read` | none | `RecoveryOut`: `status, phase, execution_status, verified_outcome, action_type, parameters, reasons, approval_request_id, decision_id, approval, governance_events` | 404 |

Properties that matter to this design:

- Request bodies forbid unknown fields, so an identity or an "approved" flag in a body is a 422, not ignored.
- `parameters` is `dict[str,str]` at the API edge; the strict per-action schema is applied later by `validate_action`.
- **Approving executes.** `POST /approvals/{id}/decision` with `approve` calls `ApprovalService.approve` (the caller's own credential) and then `RecoveryService.resume` **inside the same request**. The execution result comes back in `DecisionOut.recovery`. There is no separate "execute" call and no background step. (This corrects wording in the Phase 2 dialog mock; see section 15.)
- Automatic authorisation of **low-risk** actions exists but is **off** unless `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` is set. When on, a request for a LOW action can go from request to execution inside `POST .../recoveries`. The chat layer must therefore read status from the backend and never assume "waiting for a person".
- Two different risk values exist. `ApprovalOut.risk` comes from the action spec (`rerun_pipeline` is `medium`, `remove_injected_condition` is `high`). `risk-policy-v1` (`LOW`, `HIGH`, `UNKNOWN` with a rule id such as `R2_rerun_ingestion_writes_orders`) is a separate classification used for automatic authorisation. I did not find the policy class in `ApprovalOut` or `RecoveryOut` **[A]**.
- `suggest_recovery(report)` is code-only and currently maps known failure codes to **`remove_injected_condition` only**. It never suggests `rerun_pipeline`; that action can only be requested explicitly.

### 10.2 How a proposed action is validated and translated

LLM-generated content is untrusted at every step. The model may describe and rank; it never supplies a value that reaches the API.

| Step | Where | What happens | Trust |
|---|---|---|---|
| 1 Source | DataOps `build_draft` | Inputs are the **stored completed investigation row** and the existing deterministic `suggest_recovery(report)` result. Not chat text, not in-flight evidence. | code and stored data |
| 2 Candidate | DataOps `build_draft` | Primary: the `suggest_recovery` result. Secondary (the user explicitly picks): a choice from a closed menu of the two allow-listed actions with their enumerated parameter values (`pipeline_id` in 3 values, `scenario_key` in 6 values). A model-proposed free-text parameter is dropped; a model-proposed enum value is accepted only if it equals one of the enumerations and is shown to the user as a choice. | enumerations in code |
| 3 Advisory validation | DataOps | Calls the same pure functions the server will call: `validate_action` (strict, extra fields forbidden, returns target, risk, expected effect) and `classify` (policy class and rule). Failure means no draft. | same code as server |
| 4 Evidence preview | DataOps | PreNode-equivalent preconditions on the stored report (section 4). Failure means no draft. | same code as server |
| 5 Draft stored | `messages` | `proposal` message holds `incident_id`, `investigation_id`, `action_type`, validated `parameters`, `target`, `evidence_refs`. Display only. | data, no authority |
| 6 Human sends | UI, user's token | Posts exactly `{action_type, parameters}` rebuilt from the stored **validated** values, or no body to let the server derive the action. The model's text is never copied into the body. | human act |
| 7 Server re-validates everything | existing | API schema (422 on bad shape), `suggest_recovery` or explicit pair, `proposal_from_report`, `validate_action` (strict Pydantic with `Literal` enums), suspension check, early PreNode precondition check, approval request creation with `binding_digest`. | authoritative |

Mapping: draft `action_type` to request `action_type`; draft `parameters` to request `parameters`; draft `incident_id` to the URL path. `evidence_refs`, `report_status`, `reason` and `known_evidence_ids` are **not** sent by the client at all: the server derives them from the stored investigation report. A client therefore cannot attach different evidence to an action.

An action that the evidence does not support is denied by the existing gates even if the pair is valid: `proposal_from_report` cites evidence only when the report's root cause status is `supported`, and the PreNode precondition `evidence_not_cited_or_unknown` fails otherwise.

### 10.3 Complete protected-action lifecycle

Where each control happens, in order. "Det." means deterministic code with no model input.

| # | Moment | What happens | Where | Det.? | Effect |
|---|---|---|---|---|---|
| 0 | Investigation completes (background) | Evidence ids, tool, status, `collected_at`, report status stored | `InvestigationService.execute` | agent run, stored result | none on data |
| 1 | Draft proposal in chat | Evidence gate preview, `validate_action`, `classify`, no competing recovery | DataOps `build_draft` | yes | nothing written except a chat message |
| 2 | Human clicks "Send for approval" | HTTP call with the human's token | `POST /incidents/{id}/recoveries` | yes | permission `recovery:request` checked |
| 3 | Request accepted | Load latest completed investigation, validate report model, pick action (explicit or `suggest_recovery`), build proposal | `RecoveryService.request` | yes | recovery row created |
| 4 | Workflow starts | Ledger `recovery_proposed`; `validate_action` (strict); on failure ledger `recovery_action_rejected`, **no approval created** | `RecoveryWorkflow` nodes | yes | none on data |
| 5 | **Early VSL PreNode evaluation** | Suspension check; PreNode preconditions: report actionable, evidence cited and known, evidence policy. Denial is recorded by the Phase 6 gates and **no approval request is created** | `create_approval_request` + `failed_preconditions` | yes | ledger denial |
| 6 | Approval request created | Approval record with `binding_digest` over incident, action, parameters, target, cited evidence, report status; expiry; evidence digest written to the ledger request entry | `approvals.create_request` | yes | ledger request entry |
| 7 | Pause | Graph stops at `interrupt_before await_human_approval`; HTTP 202 `awaiting_approval`. (If automatic authorisation is enabled and the action is LOW, the request is authorised by policy and flows straight to step 10.) | workflow | yes | nothing executed |
| 8 | Human review | Person reads approval, evidence, Verba explanation. Read only | UI, Verba | n/a | none |
| 9 | **Human approval** | `POST /approvals/{id}/decision`. The approval service authenticates the caller's own credential, checks `recovery:approve:<action>`, pending and unexpired, writes the ledger decision entry, marks approved or rejected | `ApprovalService.approve/reject` | yes | decision recorded |
| 10 | Execution begins **in the same request** | `RecoveryService.resume` takes an atomic claim (one winner), then `RecoveryWorkflow.resume` | `RecoveryService.decide/resume` | yes | claim recorded |
| 11 | **Approval revalidation** | `approvals.check`: approved, valid, unexpired, unspent; binding digest recomputed from the workflow's own proposal and compared with the approved record (`workflow_state_differs_from_approved_request`); unusable states go to `record_unusable` and nothing runs | `validate_approval` | yes | ledger `approval_not_usable` on refusal |
| 12 | **Evidence revalidation** | Stored evidence metadata digest compared with the digest in the ledger request entry (`evidence_integrity_failed`); evidence ages are re-evaluated now | `run_governed_recovery` | yes | denial recorded |
| 13 | **VSL gate evaluation** | Invariants `no_execution_while_suspended` and `action_within_allowlist`, PreNode `verified_report_and_approval` (includes `approval_missing_or_mismatched`); decisions recorded in the ledger before the action | `GovernedActionService.govern` | yes | fail closed on gate or ledger failure (`governance_error`) |
| 14 | **Execution** | `RecoveryRunner`: attempt record, suspension re-check, **atomic single-use consumption** of the approval, then the executor (target database must end in `_test` and be allow-listed; `PROTECTED_DATABASES` refused) | `RecoveryRunner` | yes | the only data change |
| 15 | **Independent verification** | Postcondition check that re-reads state instead of trusting the executor's return; ledger ACTION and VERIFICATION entries; outcomes `executed`, `recovery_verification_failed`, `recovery_uncertain`, `recovery_failed`; escalation entry on failure or uncertainty | runner + verifiers | yes | `verified_outcome` stored |
| 16 | Result returned | `DecisionOut.recovery` and stored `recoveries` row; UI polls or reads `GET /recoveries/{id}` | `RecoveryService.record_recovery_outcome` | yes | view only |

What is **never** a gate: the LLM's recommendation, a chat message, a draft proposal card, an envelope, a Verba explanation, or a UI button state. The "Send for approval" and "Approve" actions are direct human API calls, not chat turns, so a chat turn timing out or being interrupted cannot start, repeat or skip any of steps 2 to 16.

### 10.4 What this phase adds around it (and does not)

| Concern | Design |
|---|---|
| Who starts a protected action | The human, via the card button, with their own token. No agent code calls the recovery or decision endpoints. |
| What the agent contributes | Evidence-gated draft and an explanation. The server re-derives and re-validates everything, so the draft carries no authority. |
| Approval binding, single use, expiry | Unchanged (steps 6, 11, 14). |
| Fail closed | Unchanged. A 409, suspension, rejection or error shows as the stored outcome on the card. No agent retry. |
| Allow-list and permission status | Always from backend responses; chat messages never store them as authoritative. |
| Writes | None added. Governed database writes stay target architecture only (separate least-privilege writer identity, test databases first, deterministic VSL, human approval for high risk, independent verification) and are not enabled here. |

**Lifecycle display.** The four Phase 2 stages map onto stored state through `logical_state()` [E] in `app/recovery/lifecycle.py` (`direct`, `derived`, `approximate`, `not_stored`). "Proposed" is `not_stored` (transient inside the workflow), pending review is `awaiting_approval` plus a pending approval, "Authorized" is an approved unspent approval (derived), executing is `resuming`, succeeded is `executed` (only after the postcondition passed), failed splits into `recovery_failed` and `recovery_verification_failed`. The UI shows the stored reason next to any `approximate` mapping.

---

## 11. Security and threat considerations

Mandatory constraints (from the brief) and how the design meets them:

| # | Constraint | Design response |
|---|---|---|
| 1 | Server-side permission enforcement | `require()` on every chat route; `check_scope_permission` and Verba `authorize` are code, not model |
| 2 | Separate registries and allow-lists | section 9; disjointness test |
| 3 | No unrestricted SQL | no tool accepts SQL; explorer returns bounded pages |
| 4 | Typed, bounded inputs | schema validation, caps, `Ident` pattern |
| 5 | Tool output is data | `untrusted_evidence` framing, markers flagged |
| 6 | Reuse injection detection | `find_injection_markers`, `safe_text`, `clean_incident` on user text, tool output, ledger text |
| 7 | No LLM bypass of checks | model outputs only an enum/draft; checks follow in code |
| 8 | Protected ops via VSL pathway | section 10 |
| 9 | Approval binds to exact proposal | unchanged `binding_digest`; client never sends evidence or reason, the server derives them (10.2) |
| 10 | Single-use and expiry | unchanged |
| 11 | Fail closed | ledger/gate failure remains `governance_error`; Verba reports unknown, never "fine" |
| 12 | Verba read-only | no mutating function in its registry |
| 13 | No writes or write tools now | none added |
| 14 | Do not weaken controls | no change to recovery, approval, suspension, verification, audit |

Threats specific to this design:

| Threat | Mitigation |
|---|---|
| Prompt injection via user text, tool output or ledger payload text | marker detection, redaction, structural defences (typed outputs, no execution capability), Verba verifies citations deterministically |
| LLM proposes a disallowed action | proposal validated against `RECOVERY_ACTIONS` and `risk_policy` in code; recovery service validates again |
| Forged or tampered envelope | server-stored; browser has only an id; fields validated; digest checked against live approval |
| Confused deputy (envelope grants access) | envelope carries ids only; Verba re-checks permission per call |
| Replay of old envelope | expiry plus creator match; consumption audited |
| Cross-conversation or cross-agent leakage (IDOR) | owner and agent filters on every query; tests per route |
| Verba escalation into DataOps | no import path, no shared tool, static test |
| Shared dev token masquerading as a person | documented limitation; owner is a token label; real authentication is a prerequisite for per-person audit claims |
| Denial of service by long or repeated turns | one active turn per conversation (unique index), a proposed per-owner turn limit, existing tool and round budgets |
| Sensitive data in stored messages | redaction before persist; Ecommerce guard unchanged; parameters not copied into envelopes |
| Stale card shows wrong allow-list/permission | cards store references; live fetch at render; "not reported" when missing |
| Background task lost on restart | turn marked failed on startup sweep (section 12); no partial protected action exists because the agent starts none |

---

## 12. Background execution, interruption, polling, idempotency and checkpoints

### 12.1 What `BackgroundTasks` does and does not give us

Existing pattern [E]: `POST .../investigations` stores a `pending` row, returns 202, and schedules `InvestigationService.execute` with FastAPI `BackgroundTasks`. Limits that this design inherits and states openly:

- **Not durable.** The task lives in the API process memory. If the process stops, the task is gone. There is no queue, no retry and no scheduler.
- **No ordering or concurrency control** beyond what we add. Two workers are two processes with separate memory; nothing coordinates them except the database.
- **No cancellation or timeout** other than what the code itself enforces (tool and model timeouts, budgets).
- **Runs after the response.** The client sees 202 and must poll; an error inside the task cannot change the original response.
- **Shares the process** with the API, so a long turn uses server resources. Budgets, one active turn per conversation and a proposed per-owner turn limit bound this.

Consequence: the chat service treats every turn as **at most once and non-resumable**. A turn is a read-only conversation step; it holds no protected operation.

### 12.2 Turn lifecycle and polling

`queued, running, completed | failed | cancelled`. Posting a message creates the user message and a turn row, then schedules the graph. The client polls `GET` the turn (and the messages after the last seen `seq`) with backoff; responses are marked no-store, as the existing ledger routes do. Polling is read-only and idempotent. Closing the browser does not cancel a turn. There is no streaming in the MVP (Q9). A client that stops polling can resume later by reading the conversation, because everything durable is in `messages` and `agent_turns`.

### 12.3 Startup recovery of interrupted turns

Same approach the repository already uses twice:

- Existing [E]: at startup `build_services` calls `sweep_interrupted_investigations()` (pending or running becomes `failed` with `error_kind='interrupted'`, never touching completed rows) and `RecoveryService.reconcile_all()`.
- Proposed [P]: `sweep_interrupted_turns()` at the same point. Any turn still `queued` or `running` is set to `failed` with `error_kind='interrupted'`, its pending assistant message is marked `failed`, and **nothing is re-run**. The user sees "This request was interrupted by a restart. Nothing was changed. Send it again if you still need it."

An interrupted turn is **never automatically repeated, resumed or retried**.

### 12.4 Why an interrupted chat turn cannot repeat a protected operation

Four independent reasons, each checkable:

1. **No protected operation lives in a turn.** The graphs contain no call to `POST .../recoveries`, `POST /approvals/{id}/decision` or `POST /recoveries/{id}/resume` (section 8.1, tested by a graph-inspection test). Sending for approval and approving are human API calls.
2. **Turns are never replayed.** Startup marks them failed; there is no resume path for chat graphs (no checkpointer in the MVP).
3. **Existing recovery protections stay in force** [E]: one active recovery per incident (`ux_recoveries_one_active`, 409 `recovery_in_progress`); one recovery per approval request (`ux_recoveries_request`); atomic `claim_recovery_resume`; single-use approval consumption inside the runner; and `reconcile`, which turns a recovery stuck in `resuming` after a restart into **`recovery_uncertain` with an escalation entry and never retries** when the approval was already consumed, or releases the claim when it was not.
4. **A resend does not re-send anything protected.** If the user resends a message, `propose_action` re-reads current state first (`check_existing_recovery`): an existing active, awaiting or completed recovery is displayed, not duplicated.

An interruption **during** a recovery resume (inside the decision request) is not a chat turn at all. It is handled by item 3, which is existing behaviour that this design does not touch.

### 12.5 Idempotency

| Operation | Mechanism | Status |
|---|---|---|
| Create incident | optional `Idempotency-Key` header; replay returns the original (200) | [E] |
| Start investigation | one active per incident (unique index); second call is 409 | [E] |
| Request recovery | one active per incident; unique approval request per recovery | [E] |
| Decide / resume | approval single use; atomic claim; `resume` is safe to call repeatedly | [E] |
| Post chat message | client sends an idempotency key; `UNIQUE(conversation_id, idempotency_key)` returns the same turn instead of creating another; one active turn per conversation | [P] |
| Create envelope | idempotent per (caller, subject, digest) within TTL, otherwise a new envelope | [P, Q] |

Chat idempotency prevents **duplicate conversation turns**. It is **not** the protection for protected operations; those are protected only by the existing stores above. Because recovery requests have no idempotency header today, a human or UI that times out on `POST .../recoveries` must read `GET /incidents/{id}/status` or `GET /recoveries` before retrying; a retry while the first is active gets 409 `recovery_in_progress`, but after a finished recovery a retry would create a new request that needs its own approval. The UI should disable the button while a request is in flight and refresh state first.

### 12.6 Error paths

| Failure | Behaviour |
|---|---|
| Permission denied | `refuse`, plain message, turn `completed` (an answer, not an error) |
| Model unavailable or invalid output | existing `ModelOutputInvalid` handling and retries (`llm_max_retries` 2); then a failed turn with a safe `error_kind` |
| MCP server unreachable | `McpUnavailable` (existing) becomes a failed turn with a safe message |
| Tool error or timeout | recorded as a tool outcome; graph continues or stops by budget (existing) |
| Ledger unreadable | Verba states it cannot verify; never infers a pass; chain unknown shown as unknown |
| Recovery call returns 409, suspended, rejected | the stored outcome is shown on the card; no agent retry |
| Process restart mid-turn | section 12.3 |

### 12.7 Checkpointing decision (MVP)

- Chat graphs: **no LangGraph checkpointer**. A turn is short or runs to completion; clarifying questions end the turn instead of using `interrupt()`. This avoids a new checkpoint store and the Python 3.10 limitation noted earlier (`interrupt()` is unusable in async nodes there; Docker uses 3.12). Durable state is `agent_turns` plus `messages`.
- Investigation graph: uncheckpointed as today [E]; a failed investigation is re-run by a new request.
- Recovery workflow: keeps `InMemorySaver` and `interrupt_before` [E]; its thread map is in-process. After a restart `resume(request_id)` re-enters at `validate_approval` from the approval store, and resume carries no authority [E]. Unchanged.
- Durable chat checkpointing would need `langgraph-checkpoint-sqlite`, a new dependency. I did not install or verify it **[A/Q7]**.

**Retry limits:** existing config values (section 8). No automatic retry of anything that could change data; neither agent has such a call.

---

## 13. Mermaid architecture diagrams

Legend: green = existing, orange dashed = proposed.

### A. Overall application architecture

```mermaid
flowchart LR
  classDef ex fill:#DDF0E3,stroke:#1F6B3A,color:#141A26
  classDef pr fill:#FBEFD0,stroke:#B7791F,stroke-dasharray:5 3,color:#141A26

  UI["Streamlit UI 1.65<br/>DataOps | Verba | Governance | Monitor | Explorer | Settings"]:::ex
  HC["HttpCore / OpsClient / LedgerClient"]:::ex
  UI --> HC --> API

  subgraph API["FastAPI /api/v1 (single process)"]
    R1["Existing routers: incidents, recoveries, approvals, ledger, databases, health"]:::ex
    R2["chat router + ChatService"]:::pr
    ENV["Envelope service"]:::pr
  end

  R2 --> DG["DataOps graph dataops_chat"]:::pr
  R2 --> VG["Verba graph verba_chat"]:::pr
  R2 --> ENV
  DG --> INV["Existing investigation nodes: plan, execute_tools, evaluate, generate_report"]:::ex
  INV --> TB["Toolbox (MCP client)"]:::ex
  TB --> MCP["MCP servers: 11 simulation + 8 Ecommerce read-only tools"]:::ex
  MCP --> SQL[("SQL Server dataops_* databases")]:::ex
  DG --> EXP["Database Explorer service (database:read)"]:::ex
  EXP --> SQL
  VG --> GT["GovernanceToolbox (7 read-only tools)"]:::pr
  GT --> LV["ledger_view + approvals read + recovery governance read"]:::ex
  LV --> LED[("VerbaLedger JSONL / immudb")]:::ex
  LV --> AST[("Approval store SQLite")]:::ex
  R1 --> REC["Recovery service and workflow (interrupt before approval)"]:::ex
  REC --> GOV["Governed action workflow + VSL gates"]:::ex
  GOV --> LED
  R2 --> OPS[("OperationsStore SQLite: incidents, investigations, recoveries, tickets")]:::ex
  R2 --> CONV[("conversations, messages, agent_turns, context_envelopes (migration 2)")]:::pr
```

### B. DataOps Agent graph

```mermaid
flowchart TD
  classDef ex fill:#DDF0E3,stroke:#1F6B3A,color:#141A26
  classDef pr fill:#FBEFD0,stroke:#B7791F,stroke-dasharray:5 3,color:#141A26
  S([START]) --> LC["load_context<br/>owner check, history"]:::pr
  LC --> SI["sanitize_input<br/>clean_incident + injection markers"]:::ex
  SI --> CI["classify_intent<br/>closed enum"]:::pr
  CI --> CS{"check_scope_permission<br/>deterministic code"}:::pr
  CS -->|denied or out_of_scope| RF["refuse"]:::pr
  CS -->|clarify_needed| AF["ask_followup<br/>ends turn"]:::pr
  CS -->|pipeline_status, explore| RD["read_status / read_explorer"]:::pr
  CS -->|investigate, data_quality| AN["anchor_incident<br/>user asked to investigate"]:::pr
  AN --> PL["plan"]:::ex
  PL -->|tool calls| ET["execute_tools<br/>read-only MCP"]:::ex
  PL -->|no calls| GR["generate_report"]:::ex
  ET --> EV["evaluate"]:::ex
  EV -->|more evidence, within budget| PL
  EV -->|stop| GR
  CS -->|propose_action| RI{"require_incident<br/>exists?"}:::pr
  RI -->|no| EP["explain_prerequisite"]:::pr
  RI -->|yes| RC{"require_completed_investigation<br/>stored row?"}:::pr
  RC -->|none, running or failed| EP
  RC -->|completed| VE{"validate_evidence_gate<br/>PreNode-equivalent preview"}:::pr
  VE -->|failed| EP
  VE -->|ok| CE{"check_existing_recovery"}:::pr
  CE -->|exists| SH["show existing record"]:::pr
  CE -->|none| BD["build_draft<br/>only inbound edge from here"]:::pr
  GR --> FN
  RD --> FN
  BD --> FN
  EP --> FN
  SH --> FN
  AF --> FN
  RF --> FN
  FN["finalize<br/>persist messages and turn status"]:::pr --> E([END])
  BD -. "no edge to recovery or decision endpoints" .- X["Protected zone: a human clicks Send for approval"]
```

### C. Verba Agent graph

```mermaid
flowchart TD
  classDef ex fill:#DDF0E3,stroke:#1F6B3A,color:#141A26
  classDef pr fill:#FBEFD0,stroke:#B7791F,stroke-dasharray:5 3,color:#141A26
  S([START]) --> LC["load_context<br/>owner check, consume envelope checks"]:::pr
  LC --> AZ{"authorize<br/>ledger:read and approval:read"}:::pr
  AZ -->|denied| RF["refuse"]:::pr
  AZ -->|ok| CQ["classify_question"]:::pr
  CQ --> PR["plan_reads<br/>7 governance tools only"]:::pr
  PR -->|reads| ER["execute_reads<br/>GovernanceToolbox, per-call permission"]:::pr
  PR -->|none needed| EX
  ER --> EV["evaluate"]:::ex
  EV -->|more reads, within budget| PR
  EV -->|enough or budget| EX["explain<br/>from retrieved records only"]:::pr
  EX --> VC["verify_citations<br/>ids must be in retrieved set"]:::pr
  VC --> FN["finalize"]:::pr
  RF --> FN
  FN --> E([END])
```

### D. Secure DataOps to Verba hand-off

```mermaid
sequenceDiagram
  autonumber
  participant U as User (token)
  participant UI as Streamlit
  participant API as ChatService
  participant DG as DataOps graph
  participant ES as Envelope store
  participant VG as Verba graph
  participant AP as Approval store
  participant LG as VerbaLedger

  U->>UI: Open in Verba (on a proposal card)
  UI->>API: POST /chat/envelopes {conversation_id, proposal_id}
  API->>API: require approval:read, owner matches conversation
  API->>AP: GET approval (record exists, read binding_digest)
  API->>ES: store envelope (ids + digest only, expires_at)
  API-->>UI: envelope_id
  UI->>API: POST /chat/verba/conversations {envelope_id}
  API->>API: require ledger:read and approval:read (current token)
  API->>ES: load envelope, check schema, expiry and creator match
  API->>VG: start turn with envelope_id (no transcript)
  VG->>AP: get_approval for proposal_id, fresh read
  VG->>VG: digest equals envelope digest? else fail closed
  VG->>LG: trace_decision / get events (read only)
  VG->>VG: explain, then verify_citations
  VG-->>API: answer + cited ids
  API->>ES: audit event consumed
  API-->>UI: message (poll turn status)
  Note over VG,DG: No edge from Verba back to DataOps or any operational tool
```

### E. Conversation and message persistence

```mermaid
erDiagram
  conversations ||--o{ messages : contains
  conversations ||--o{ agent_turns : runs
  agent_turns ||--o{ messages : produces
  conversations }o--o| incidents : anchored_to
  messages }o--o| investigations : references
  messages }o--o| recoveries : references
  context_envelopes ||--o{ context_envelope_events : audited_by
  context_envelopes }o--o| conversations : source_conversation
  conversations {
    text conversation_id PK
    text agent "dataops or verba"
    text owner_label "token identity today"
    text status
    text incident_id FK
  }
  messages {
    text message_id PK
    int seq "unique per conversation"
    text role
    text type "8 UI message types"
    text status
    text proposal_id "approval request_id"
    text recovery_id FK
  }
  agent_turns {
    text turn_id PK
    text status
    text graph
    text idempotency_key
  }
  context_envelopes {
    text envelope_id PK
    text subject_kind
    text proposal_digest "required with proposal_id"
    text expires_at
  }
```

(Tables `incidents`, `investigations`, `recoveries` exist today; the others are proposed in migration 2.)

### F. Protected action lifecycle

```mermaid
flowchart TD
  classDef ex fill:#DDF0E3,stroke:#1F6B3A,color:#141A26
  classDef pr fill:#FBEFD0,stroke:#B7791F,stroke-dasharray:5 3,color:#141A26
  classDef human fill:#FFE8B8,stroke:#B7791F,stroke-width:3px,color:#141A26
  classDef stop fill:#F8DEDE,stroke:#A12A2A,color:#141A26

  subgraph P["1 Proposal: no authority"]
    A0["Stored completed investigation<br/>evidence ids, report status"]:::ex
    A1["DataOps build_draft<br/>enumerated action, validate_action, evidence preview"]:::pr
    A2["Human clicks Send for approval"]:::human
    A0 --> A1 --> A2
  end
  subgraph V["2 Deterministic validation and early VSL evaluation"]
    B0["POST /incidents/id/recoveries<br/>recovery:request"]:::ex
    B1["Re-derive action and evidence from stored report<br/>validate_action strict"]:::ex
    B2["Suspension check<br/>PreNode preconditions: actionable, cited, known, policy"]:::ex
    B3["create_approval_request<br/>binding_digest, expiry, evidence digest"]:::ex
    B0 --> B1 --> B2 --> B3
  end
  subgraph H["3 Human approval"]
    C1["await_human_approval<br/>interrupt_before"]:::ex
    C2["POST /approvals/id/decision<br/>caller credential, recovery:approve:action"]:::human
    C1 --> C2
  end
  subgraph R["4 Revalidation, inside the same decision request"]
    D0["Atomic resume claim: one winner"]:::ex
    D1["validate_approval: approved, unexpired, unspent, digest matches"]:::ex
    D2["Evidence digest re-check<br/>evidence_integrity_failed"]:::ex
    D3["VSL gates: suspension invariant, allow-list invariant,<br/>PreNode verified_report_and_approval, ledger before action"]:::ex
    D0 --> D1 --> D2 --> D3
  end
  subgraph X["5 Execution"]
    E1["RecoveryRunner: suspension re-check,<br/>atomic single-use consumption, executor on *_test only"]:::ex
  end
  subgraph Y["6 Independent verification"]
    F1["Postcondition re-reads state<br/>ledger ACTION and VERIFICATION"]:::ex
    F2["executed, verification_failed, uncertain (escalated)"]:::ex
    F1 --> F2
  end
  A2 --> B0
  B3 -->|202 awaiting_approval| C1
  C2 -->|approved| D0
  C2 -->|rejected or expired| S1["Stop: stored reason shown"]:::stop
  B1 -->|rejected action| S1
  B2 -->|denied: no approval created| S1
  D1 -->|unusable| S1
  D2 -->|integrity failed| S1
  D3 -->|gate or ledger failure: fail closed| S2["governance_error"]:::stop
  D3 --> E1 --> F1
  RS["Restart mid-resume: reconcile<br/>consumed approval becomes recovery_uncertain, never retried"]:::ex -.-> D0
  VB["Verba explains each stage, read only"]:::pr -.-> P
  VB -.-> V
  VB -.-> H
  VB -.-> R
  VB -.-> Y
```

---

## 14. Proposed implementation sequence

Each step is small and independently testable. **Phase mapping is an assumption [A]** (confirm against the Phase 0 brief); the sequence matters more than the label. None of this starts without approval.

1. **Persistence foundation:** migration 2, repositories for conversations, messages, turns, envelopes; ownership and agent filters; tests with a temp SQLite file.
2. **Chat service and routes:** create conversation, post message (202), poll turn, list messages; permission wiring; startup sweep for interrupted turns; per-owner turn limit; idempotency.
3. **Shared safety layer:** wrap `clean_incident`, markers, redaction for chat input and stored messages; message type schemas (the eight types).
4. **DataOps graph:** classify, scope/permission table, wrap existing investigation nodes, status/explorer reads, `ask_followup`, `refuse`, `finalize`; offline mode first; no model required for tests.
5. **Proposal drafting:** the evidence-gated proposal path (`require_incident`, `require_completed_investigation`, `validate_evidence_gate`, `check_existing_recovery`, `build_draft`) with allow-list and risk-classification previews; proposal/approval/execution/verification message builders that fetch live state.
6. **GovernanceToolbox and Verba graph:** seven tools, citation verifier, offline templated explainer; isolation and disjointness tests.
7. **Envelope contract:** create/consume endpoints, digest validation, expiry, audit table, creator matching.
8. **Live-model path for both agents** behind the existing `INVESTIGATION_MODE`-style switch, then the UI (Phase 7 per the earlier plan), then end-to-end tests including injection fixtures and a "Verba cannot reach DataOps" test.

Governed database writes stay after all of this and require their own design review (separate writer identity, test databases first).

---

## 15. Risks, assumptions and unresolved decisions

**Findings from inspection that adjust earlier statements:**

- `app/recovery/lifecycle.py` already defines `LOGICAL_STATES` and `STATE_MAP`, with exactness labels (`direct`, `derived`, `approximate`, `not_stored`). This resolves my Phase 2 caveat: Executed/Verified/Failed are derivable, and "Proposed" is **not stored** (so the Phase 2 queue's "Proposed" stage is a UI stage, not a filterable stored state). Phase 7 should filter on `logical_state()` output, not on raw statuses.
- `operator` has `recovery:request` and `approval:read` but **no `ledger:read`**; `viewer`, `api_reader`, `recovery_approver` and `recovery_admin` do. So the Phase 2 "Open in Verba" link would be denied for an `operator` token. This is a role-matrix decision, not something this phase may change (Q3).
- Investigations run in FastAPI `BackgroundTasks` (not durable) and the investigation graph has no checkpointer. The recovery workflow uses `InMemorySaver`. Both are existing behaviour and are preserved. The repository already sweeps interrupted investigations and reconciles interrupted recoveries at startup; the chat layer copies the former and must not bypass the latter.
- **Approval executes in the same request** (`RecoveryService.decide` calls `resume`). Phase 2 board 3b states that approving "does not run anything by itself" and the Phase 2 specification says execution and verification are "recorded separately". The second is true (separate ledger entries); the first is not. The dialog copy must say that approving authorises one execution which the system performs immediately and reports in the same response. **Phase 2 correction needed in the UI phase; not edited here.**
- **Two risk values.** The Phase 2 mock shows `rerun_pipeline` on `order_ingestion` as "High risk" with a policy rule. The policy class (HIGH, rule `R2_rerun_ingestion_writes_orders`) exists in `risk_policy.classify`, but `ApprovalOut.risk` reports the action spec's value (`medium`). The UI must show what the backend returns; showing the policy class needs a read-only API addition (future work).
- **`operator` cannot use Verba** (section 6.9). Phase 2 board 1 shows "Open in Verba" while signed in as `operator`; that control must render disabled for that role.
- **`suggest_recovery` only proposes `remove_injected_condition`.** `rerun_pipeline` is reachable only by an explicit request. The Phase 2 mock's sample proposal (re-run) is therefore an explicit-choice proposal, not an automatic suggestion.
- **Automatic low-risk authorisation** can shorten request-to-execution when `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` is on (default off). Cards must read status from the backend.

**Assumptions [A]:** duck-typed toolbox works with the graph nodes; a per-owner turn limit is new work (the existing throttle covers failed authentication only); Phase numbering in section 14; `RecoveryService.request` derives or validates the action as documented in the route docstring (read from code; not executed here); I did not run the application or tests in this phase.

**Open questions [Q] for your decision:**

1. Envelope TTL (proposed 30 minutes).
2. One conversation list per agent per owner label, or per incident too?
3. Should `operator` gain `ledger:read`, should Verba access be defined separately from role, or should the restriction stay? Documented in 6.9; any change is a separate approved change outside this phase. Default if you decide nothing: unchanged, Verba refuses `operator`.
4. Should chat access events also be written to VerbaLedger, or stay in `OperationsStore` only (recommended)?
5. Conversation retention, deletion and export.
6. Verba as in-process toolbox (recommended) or a separate MCP server later.
7. Durable LangGraph checkpointing for chat: needed in the MVP, or defer (recommended)?
8. Should DataOps conversations be able to reference **Ecommerce** evidence, given the dq_reader restriction and the separate Explorer API plan (still unverified)?
9. Streaming responses vs polling (polling recommended for MVP).
10. Whether Verba may read investigation report content, or only governance records (recommended: governance only).
11. Is there an existing endpoint returning the caller's permissions? If not, approve a small read-only capability response (for the UI to disable Verba and "Send for approval" correctly).
12. Expose the risk-policy class (and rule id) on `ApprovalOut`/`RecoveryOut`, or show only the existing `risk` field?
13. Which roles hold the per-action permission `recovery:approve:<action>` (read from `app/recovery/auth.py` in Phase 4 before relying on it).
14. Maximum wall-clock time for a chat turn before it is marked failed (proposed 120 seconds; the underlying MCP subprocess is stopped by the existing `Toolbox` context exit).

**Risks:**

- Shared dev tokens make "ownership" and audit weaker than the UI implies. Mitigation: label clearly; require real authentication before any claim of per-person accountability.
- Two agents sharing one process share failure modes; budgets, one-active-turn and a per-owner turn limit limit blast radius.
- Model quality: Verba must not invent governance facts. Mitigation: retrieval-only answers, citation verification, offline templated fallback.
- Scope creep into writes. Mitigation: nothing in this design adds a write tool or path.
- The Ecommerce dq_reader work is still open and unverified; DataOps chat must treat that source as restricted until it is resolved.

---

## 16. Phase 3 acceptance criteria

This document meets Phase 3 if a reviewer can confirm:

- [ ] Both agents have separate responsibilities, graphs, tool registries, permissions and conversation histories (sections 4 to 9).
- [ ] The DataOps graph shows every required step: context loading, intent classification, permission and scope checks, planning, MCP tool execution, evaluation, follow-ups, report, proposal, governance hand-off, final response and persistence (8.1).
- [ ] Read-only investigation and protected actions are clearly separated, and the agent has no path to execute (sections 4 and 10).
- [ ] Verba has no database, pipeline, recovery or DataOps tool, and no way to call back (sections 5, 6.1, 9).
- [ ] The context envelope contract defines creator, consumer, mandatory fields, permission recheck, digest validation, stale handling, audit and sensitive-data exclusion (section 6).
- [ ] The conversation model supports separate histories, multiple conversations, ownership, roles, the eight message types, investigation/proposal/decision references, error and completion states, and long-running turns (section 7, 12).
- [ ] A proposal cannot be drafted without an existing incident, a stored completed investigation and a passing evidence preview, enforced by graph topology and tests (sections 4, 8.1, diagram B).
- [ ] The existing `operator` restriction on Verba is documented with the full role matrix, no permission or role is changed, and the UI must take availability from the backend (6.9).
- [ ] Request and response contracts are documented from source, and the translation from draft to request shows that model-supplied values are untrusted and revalidated server-side (10.1, 10.2).
- [ ] The lifecycle states precisely when validation, VSL evaluation, human approval, approval revalidation, execution and verification occur, including that approval and execution share one request (10.3, diagram F).
- [ ] `BackgroundTasks` limits, startup sweep of interrupted turns, polling and idempotency are stated, and an interrupted turn provably cannot repeat a protected operation (12.1 to 12.5).
- [ ] The identity limitation (development token roles, no person-level identity, no production auth mode) is documented (sections 1, 7, 11, 15).
- [ ] All 14 security constraints are mapped (section 11).
- [ ] Six Mermaid diagrams distinguish existing from proposed components (section 13).
- [ ] Unverified items are labelled and open questions are listed (section 15).
- [ ] No application code, backend API, LangGraph implementation, table, migration, MCP tool, VSL policy, SQL permission, writer credential, approval/recovery behaviour or frontend was changed (verified by checksum comparison, reported in the completion message).

Stop point: awaiting your review and explicit approval before Phase 4.
