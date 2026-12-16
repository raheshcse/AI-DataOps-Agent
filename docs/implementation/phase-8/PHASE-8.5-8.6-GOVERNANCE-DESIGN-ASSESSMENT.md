---
title: "VSL Governance Framework for Autonomous AI Agent Operations"
subtitle: "PreNode Design, Invariant Enforcement, Autonomous Action Classification and VerbaLedger Evidence Strategy"
---

# VSL Governance Framework for Autonomous AI Agent Operations

**PreNode Design, Invariant Enforcement, Autonomous Action Classification and VerbaLedger Evidence Strategy**

| | |
|---|---|
| **Project** | VSL-Governed AI DataOps Agent (`raheshcse/AI-DataOps-Agent`) |
| **Scope** | Phase 8.5 (Governed Tool Orchestration) and Phase 8.6 (VSL Governance Integration): pre-implementation assessment |
| **Prepared for** | Super Semantics, Engineering and Product Review |
| **Document status** | Assessment only. No application code, policy, permission, schema or configuration was changed. |
| **Repository baseline** | Branch `phase-7-implementation-sync`, commit `805c521` ("fix: isolate platform investigation authorization"), with uncommitted Phase 7.9 and Phase 8.1-8.4 work in the working tree (nothing staged) |
| **VSL versions verified** | `super-semantics-vsl` 0.4.0 (import `vsl_core`) and `vsl-langgraph` 0.2.0, pinned in `requirements.txt` |

**Evidence tags used throughout**

| Tag | Meaning |
|---|---|
| **[V]** | Verified existing behaviour: read in the repository or installed VSL source |
| **[P]** | Proposed design |
| **[R]** | Requires implementation |
| **[8.0]** | Depends on Phase 8.0 identity and access |
| **[O]** | Requires owner approval |
| **[N]** | Not currently supported |

# 1. Executive Summary

**The recommendation.** Build the autonomous DataOps Agent as a *containment* architecture, not a *confidence* architecture. The model may choose among tools; it never gains authority by choosing. Authority comes from four layers that the model cannot edit: a static capability registry, the backend's permission checks, compiled VSL gates, and (for consequential work) a digest-bound human approval.

**What the repository already gives us [V].** Phase 7 built most of the hard parts for *protected database updates*: a Governance Gateway (`app/gateway/gateway.py`) with stages G1-G7, a deterministic risk classifier (`risk-policy-v2`), a code-defined policy set (`PSET-000001`), compiled VSL gates (two Invariants and one PreNode), digest-v2 approvals with separation of duties, a transactional outbox, ledger-degraded mode, and an independent verification step. The read-only investigation agent already runs inside an allowlist (`APPROVED_TOOLS`), a schema validator, a timeout and a tool-call budget.

**What does not exist yet [V].** Four findings shape the plan:

1. **Reads and investigations are not governed by VSL today.** The compiled gates cover only the protected-action path. `app/governance/policy.py` says so explicitly, and no investigation start writes a VerbaLedger event.
2. **VSL 0.4.0 does not monitor anything by itself.** There is no `authorize()` or `run()` in the installed Core or adapter (searched). A PreNode or Invariant is an async callable that raises when *the application calls it*. "An Invariant holds throughout execution" is therefore true only if the application re-evaluates it at every relevant transition. Phase 7 does this (at proposal and again at execution); Phase 8.5 must do the same.
3. **The ledger vocabulary is closed.** `LedgerEvent` accepts only the codes in `EVENT_CODES` (EV-01 to EV-23 subset, EV-32, EV-33), only code-shaped values, and requires an operation id for most events. Assistant events need new codes, a deliberate extension.
4. **The assistant has no capability registry.** It has deterministic intents (`dashboard/chat_router.py`) and an allow-listed HTTP client (`dashboard/platform_client.py`). That is a sound start but not a governed registry.

**Autonomy model in one table**

| Class | Meaning | Examples (actual endpoints/tools) | Human involvement |
|---|---|---|---|
| **A** Autonomous | Read-only, bounded, within the caller's permissions | All `GET` routes; the 11 read-only diagnostic MCP tools; `POST /incidents/{id}/investigations` when the user names the incident | None per call; budgets and evidence apply |
| **B** Conditionally autonomous | Low-impact, reversible, idempotent work inside a human-approved, time-limited **autonomy policy** | Bounded re-run of an investigation; creating an incident from user-supplied text; ticket sync | One policy approval, then none per call [8.0][O] |
| **C** Human approval | Business impact, irreversible, external side effect, or elevated privilege | `POST /operations` (database update), recoveries, ticket creation, approval cancel | Per operation, bound to exact parameters |
| **D** Prohibited | Never reachable by the conversational agent | Arbitrary SQL/shell/Python/network, self-approval, policy edits, ledger edits, governance re-enable, execution | Not available; separate platform procedures only |

**Proposed governance catalogue [P].** Seven PreNodes (`AGT-PN-01..07`), eight compiled Invariants (`AGT-INV-01..08`) and three control-only guarantees, namespaced to avoid colliding with the existing `PN-01..08` and `INV-01..22` catalogue in `app/recovery/governance_catalogue.py`.

**Evidence policy [P].** Record every *governed decision and outcome* in VerbaLedger; do not record conversation text, token counts or raw arguments. Use the transactional outbox as the durability barrier for read-only calls and a synchronous verified ledger commit for anything stateful. If a mandatory record cannot be made durable, the action does not run.

**Honest limits.** VSL gives deterministic, ordered, auditable gates; it does not detect prompt injection, does not guarantee safety, and the local hash-chained JSONL ledger is tamper-*evident* on one host, not externally immutable. The platform is a staged build; this document does not call it production-ready. Several items wait for Phase 8.0 identity.

**Decisions leadership is asked to take** are collected in Section 16.

# 2. Business Objective and Autonomy Philosophy

**Objective.** An agent that performs approved, repetitive operational work independently (reading, diagnosing, reporting, bounded retries) without asking a human for every step, while ensuring that nothing consequential happens without the right human authority.

**Philosophy.** Autonomy is *earned by boundedness*. An action may run without a human only when all of these hold:

1. it is on a static registry a human approved;
2. the caller holds the backend permission for it;
3. its side effects are none, or are bounded, reversible and idempotent;
4. its inputs, time, volume and frequency are capped;
5. its decision and outcome are traceable;
6. the result can be independently checked; and
7. a failed or ambiguous check **denies**.

**Anti-goals.** We do not ask the model to judge risk. We do not treat HTTP verbs as risk (a `POST` that starts a read-only investigation is lower risk than a `GET` that returns customer rows). We do not let any prompt, tool output or database value change a gate.

# 3. Existing Architecture and Technical Baseline

## 3.1 Git and working-tree state [V]

Branch `phase-7-implementation-sync`, HEAD `805c521`. At inspection, 25 entries were uncommitted and none staged: Phase 7.9 tests, Phase 8 assistant code and tests, and documentation edits. This report adds two new files. No existing file was modified by this assessment.

## 3.2 Components and what Phase 8.5-8.6 can reuse

| Layer | Component (file) | State | Reuse for 8.5-8.6 |
|---|---|---|---|
| Assistant | `dashboard/assistant/` (classifier, service, context, usage, provider, redaction, explain) | Existing, uncommitted | Extend: it routes and explains; it holds no tool authority |
| Router/engine | `dashboard/chat_router.py`, `chat_engine.py` (`_investigate` L308, `_refuse_action` L495) | Existing | Becomes the front of the registry |
| HTTP client | `dashboard/platform_client.py` (`PREFIXES` L37, `PROPOSE_PATH` L42, `_EXECUTION_PATHS` L43) | Existing | Extend: allow-list by capability id |
| Agent | `app/agent/graph.py`, `mcp_client.py` (`APPROVED_TOOLS` L36-39, `Toolbox`), `safety.py` | Existing | Unchanged; reuse as the bounded-investigation engine |
| MCP | `app/mcp_server/server.py` (11 tools, all `READ_ONLY` L55), `ecommerce/server.py` (8 tools) | Existing | Unchanged |
| API | `app/api/v1/permissions.py`, `security.py` (`require` L57), `routes/*` | Existing | Authoritative permission layer; unchanged |
| Gateway | `app/gateway/gateway.py` (`propose` L146), `risk.py`, `policy_set.py`, `execution.py` | Existing | Reuse unchanged for protected operations |
| VSL gates | `app/governance/policy.py`, `gates.py`, `workflow.py` | Existing | Extend with assistant gates; keep the protected-action gates unchanged |
| Approvals | `app/recovery/approvals.py` (digest-v2, `separation_violation`) | Existing | Reuse unchanged |
| Ledger | `app/governance/ledger.py`, `ledger_port.py`, `app/gateway/ledger_service.py` | Existing | Extend: new event codes, assistant recorder |
| Outbox | `LedgerService.drain` (`ledger_service.py` L106-132), `OutboxStore` | Existing | Reuse as the durability barrier |

## 3.3 Verified inventory of backend permissions [V]

`app/api/v1/permissions.py` defines the HTTP permission model. Reaching a route is not authority: the approval service re-checks `recovery:approve:<action>` and separation of duties on every decision.

| Role | Permissions held |
|---|---|
| `api_reader`, `viewer` | READ (`incident:read`, `investigation:read`, `approval:read`, `recovery:read`, `ticket:read`), `database:read`, `ledger:read`, `approval:list`, `operation:read` |
| `investigator` | READ, `database:read`, `incident:create`, `investigation:run`, `operation:read` |
| `operator` | investigator set plus `recovery:request`, `recovery:resume`, `ticket:manage` |
| `recovery_approver`, `recovery_admin` | READ, `database:read`, `approval:decide`, `ledger:read`, `approval:list`, `approval:cancel`, `operation:read` |
| `investigation_runner` | `investigation:run` only (the assistant's start-investigation identity) |
| `governance_authority` | **no API permission** (re-enablement is deliberately not exposed) |

`operation:propose` is defined but **held by no role**: the route answers 403 to everyone until owner decisions OD6-03/OD6-04 are taken [V][O].

## 3.4 Verified inventory of HTTP routes (`/api/v1`) [V]

| Method and path | Permission | Effect |
|---|---|---|
| `GET /health`, `/ready` | none | liveness |
| `GET /dashboard/summary` | `incident:read` | aggregate counts |
| `GET /simulator/incidents`, `/simulator/incidents/{id}`, `/simulator/pipelines`, `/simulator/runs`; `GET /demo/incidents`, `/demo/summary`, `/demo/incidents/{id}` | `incident:read` | read |
| `POST /simulator/incidents/{id}/import` | `incident:create` | creates an incident record from a simulator incident |
| `GET /incidents`, `/incidents/{id}`, `/incidents/{id}/status` | `incident:read` | read |
| `POST /incidents` | `incident:create` | creates an incident (supports `Idempotency-Key`) |
| `POST /incidents/{id}/investigations` | `investigation:run` | **202**; runs the read-only agent in the background; 409 if one is active |
| `GET /incidents/{id}/investigations`, `/incidents/{id}/report`, `/investigations/{id}` | `investigation:read` | read |
| `POST /incidents/{id}/recoveries` | `recovery:request` | requests a recovery (approval-gated) |
| `GET /recoveries`, `/recoveries/{id}`, `/recoveries/{id}/governance`, `/incidents/{id}/recoveries` | `recovery:read` | read |
| `POST /recoveries/{id}/resume` | `recovery:resume` | resumes an approved recovery |
| `GET /approvals`, `/approvals/{id}`; `GET /reviews`, `/reviews/summary`, `/reviews/{id}` | `approval:list` / `approval:read` | read (values masked unless the caller can decide) |
| `POST /approvals/{id}/decision` | `approval:decide` | approve or reject (still subject to per-action permission and separation of duties) |
| `POST /approvals/{id}/cancel`, `POST /operations/{id}/cancel` | `approval:cancel` | withdraw before any execution claim |
| `GET /operations`, `/operations/{id}`, `/operations/{id}/approval`, `/operations/recoveries/{id}` | `operation:read` / `approval:read` | read |
| `POST /operations` | `operation:propose` | proposes a typed database update to the Gateway (held by no role) |
| `GET /operations/{id}/evidence`, `/ledger/governance-status` | `operation:read` / `ledger:read` | read |
| `GET /ledger/summary`, `/events`, `/events/{id}`, `/trace`, `/integrity`, `/audit` | `ledger:read` | read (no write route exists) |
| `GET /databases`, `/databases/{key}`, `/tables`, `/tables/{schema}/{table}` | `database:read` | metadata, counts, paged rows |
| `POST /incidents/{id}/ticket`, `POST /incidents/{id}/ticket/sync`; `GET /incidents/{id}/ticket` | `ticket:manage` / `ticket:read` | GitHub issue create/sync (external side effect) |

There is **no HTTP route for execution** and no route that edits a policy, a Specification, an approval record or a ledger entry. `dashboard/platform_client.py` additionally refuses `/operations/run` and `/operations/execute` paths.

## 3.5 Verified inventory of MCP tools [V]

| Server | Tools (all `read_only_hint=True`) |
|---|---|
| `app/mcp_server/server.py` (`READ_ONLY` L55; tools L140-231) | `get_pipeline_status`, `get_pipeline_run_statistics`, `summarize_recent_errors`, `check_diagnostics_health`, `inspect_pipeline_logs`, `detect_duplicate_records`, `diagnose_data_quality`, `check_data_freshness`, `reconcile_record_counts`, `validate_schema_contract`, `run_all_diagnostics` (11) |
| `app/mcp_server/ecommerce/server.py` | `check_ecommerce_target`, `check_referential_integrity`, `check_delivery_completeness`, `check_delivery_timeline`, `check_missing_values`, `check_duplicate_keys`, `profile_ecommerce_timestamps`, `run_ecommerce_diagnostics` (8) |

Documentation drift [V]: `app/governance/policy.py` says "The eight read-only MCP tools"; the server defines eleven. The behaviour is correct; the comment is stale.

**Existing MCP client restrictions [V]** (`app/agent/mcp_client.py`): a tool is offered only if its name is on `APPROVED_TOOLS` *and* the server advertises it read-only; arguments are checked against the discovered JSON schema with unknown names refused; each call has a timeout; results must match an expected shape; errors become outcomes, never exceptions. Agent budgets (`app/agent/config.py`): 3 rounds, 12 tool calls, 4 calls per round, 60 s tool and model timeouts, 2000-character incident text.

## 3.6 The Phase 7 operation lifecycle [V]

Fourteen operation states and 27 permitted transitions (`app/operations/states.py`); a database trigger enforces the same table. Terminal states: `REJECTED`, `BLOCKED`, `SUCCEEDED`, `FAILED`, `EXPIRED`, `CANCELLED`. `UNCERTAIN` is not terminal but only a person can leave it.

1. **Propose** (`GovernanceGateway.propose`, L146): G1 validate against a closed schema; G3 resolve the target in the environment registry; G2 classify risk; G4 evaluate compiled VSL gates; policy set decides; G5 create a digest-v2 approval request or end `BLOCKED`.
2. **Approve** (`ApprovalService`): bound to the exact parameters by digest; requester and approver must differ.
3. **Execute** (`GovernedExecutionService`, `execution.py`): G6/G7 re-validate everything at time of use (ledger healthy, policy set unchanged, risk class unchanged, target unchanged), then run through the same compiled gates.
4. **Verify** independently, then `SUCCEEDED`, `FAILED` or `UNCERTAIN`.
5. **Record** in VerbaLedger; **reconcile** uncertain outcomes through a human.

**Autonomy is deliberately off today [V].** `PolicySet.autonomous_classes` is empty (`policy_set.py` L57), the classifier never returns `LOW` for a database update, and the Gateway converts any `ALLOW_AUTONOMOUS` outcome into `BLOCK` (`gateway.py` L216-217). Enabling any autonomous state-changing rule needs an explicit owner decision (D15) and implementation.

**Write targets are empty by default [V].** `WRITE_TARGET_ALLOWLIST` is empty, so no database update can be authorised in the default configuration.

## 3.7 What is *not* governed today [V]

* The investigation start/execute path writes **no** ledger event (searched `app/services/investigations.py` and `routes/incidents.py`; no ledger call; `EVENT_CODES` has no investigation event).
* The assistant's reads and routing are not VSL gated; they are protected by the API token, role permissions, the HTTP client allow-list and the deterministic intent router.
* Per-user identity does not exist: the dashboard uses service tokens (`DASHBOARD_API_TOKEN` / `PLATFORM_API_TOKEN` for reads; `PLATFORM_INVESTIGATE_TOKEN` for investigation start, which fails closed if unset). This is the Phase 8.0 dependency.

# 4. Autonomous Agent Operating Model

```
User message
  -> safety screening + redaction                       (existing, dashboard/assistant)
  -> intent / tool selection (deterministic first; model only when UNKNOWN)
  -> CAPABILITY ADMISSION  (registry, class, schema)    [P]  AGT-PN-01
  -> PRINCIPAL + PERMISSION + SCOPE                      [P]  AGT-PN-02 (backend remains authoritative)
  -> AUTONOMY POLICY + BUDGET                            [P]  AGT-PN-03
  -> RESOURCE PRECONDITION + IDEMPOTENCY                 [P]  AGT-PN-04
  -> EVIDENCE READINESS (decision durably recorded)      [P]  AGT-PN-05
  -> Class A/B: dispatch to the backend API / agent
     Class C : hand off to the existing Governance Gateway; human approval (AGT-PN-06 = existing PreNode)
     Class D : deny, record, refuse
  -> backend enforces its own permission (403 is final)  [V]
  -> outcome + evidence reference recorded               [P]
```

Four design rules follow:

1. **The model selects; code decides.** The model may *propose* a capability id and arguments. A deterministic dispatcher validates both against the registry before any call.
2. **The backend stays authoritative.** A VSL gate is an additional, ordered, auditable control. It never replaces `require(permission)` on the API.
3. **Class C never runs in the assistant.** The assistant may *prepare* and *explain*; submission and execution use the existing Gateway, approvals and runner.
4. **Everything fails closed.** A gate that errors, times out, or cannot record its evidence is a denial.

# 5. PreNode Versus Invariant: A Clear Explanation

## 5.1 What the installed VSL actually defines [V]

Read from `vsl_core/constructs.py`, `vsl_langgraph/adapter.py` and `integration.py` (Core 0.4.0, adapter 0.2.0).

* **PreNode**: "a mandatory prerequisite that must be satisfied before transitioning into a target State". It carries an async `monitor(candidate) -> GammaEstimate`, a `gamma_threshold`, and a `Fallback`. The compiled gate (`adapter.py` L40-48) calls the monitor and raises `AutomationDeniedException` if `estimate.sufficient(threshold)` is false.
* **Invariant**: "a persistent Constraint that cannot be bypassed". It carries an async `rule(candidate) -> bool`, a `scope` label (default `ALL_STATES`), `cannot_be_bypassed=True`, and an optional `on_violation: TerminalState`. The compiled gate (`adapter.py` L50-65) raises `InvariantViolation` (a *subclass* of `AutomationDeniedException`, `exceptions.py` L40-67) when the rule is false, naming the terminal state.
* **Both compile to the same shape**: an async callable that returns normally or raises, and must complete before the side effect it guards (the "F1 pre-commitment" the conformance protocol demands).

**Corrections to the starting conceptual model**

| Starting assumption | What the installed source shows |
|---|---|
| An Invariant is evaluated *continuously* throughout execution | **Not by Core 0.4.0.** `scope`, `cannot_be_bypassed` and "persistent" are declarative metadata. The gate runs only when application code calls it. Continuity is achieved by *calling the gate again at each transition* |
| A PreNode is evaluated once before a node | Correct *per call*. `gated_node` (`integration.py` L94-129) calls the gate immediately before the wrapped node and, on denial, never runs the node and returns the exception under a `denial_key` for `route_on_denial` |
| PreNode failure retries (Fallback) | `Fallback` is **not consumed** by `gated_node`: a denial raises once with no retry loop; the adapter warns if a non-default `Fallback` is set (`adapter.py` L28-38) |
| An Invariant violation always suspends the system | Only if `on_violation` is set *and* the application acts on it. The application's own workflow does (`record_terminal`, `workflow.py` L187-203) |
| A PreNode monitor yields a measured confidence | The monitor returns a `GammaEstimate`. This application encodes "all preconditions hold" as `PASS_GAMMA=2.0` and "any fails" as `FAIL_GAMMA=0.0` (`policy.py` L44-47, L169-171), and records `gamma_basis="binary_preconditions"`. It is **not** a calibrated confidence, and model confidence is never an input |
| `authorize()` / `run()` exist | **Not in the installed packages** (searched `vsl_core` and `vsl_langgraph`). Enforcement is by wiring `gated_node` and calling gates |
| VSL records what happened | Only if the application writes it. `VerbaLedger.write_gate_decision` and `write_action` record gate decisions and actions; `enforcement(decision_id)` then *judges from record order* whether each gate preceded each action (`BEFORE_ACTION`, `AFTER_ACTION`, `NOT_OBSERVED`; `ledger.py` L567-617). An allow with no recorded action is `NOT_OBSERVED`, never "held" |

`vsl_core` also ships `Specification` (versioned policy-as-code with `Proofing`, `Binding`, `approved_by`, and `activate()`; `governance.py`) and a module-level `register_invariant`. **The application uses neither** (no reference in `app/`). The policy is held in `Policy`/`PolicySet` objects instead. Adopting `Specification` for versioning autonomy policies is an option that needs validation [R].

## 5.2 The practical distinction

* A **PreNode** asks: *"Are the preconditions for starting this step satisfied right now?"* It is about **eligibility to begin**: evidence present, approval valid, budget available, target exists.
* An **Invariant** asks: *"Is this boundary still intact?"* It is about **never crossing a line**: an unlisted action never runs, nothing runs while suspended, the principal has not changed. Its violation is not a "not yet"; it is a denial that may enter a terminal state needing a human.

They are not interchangeable. A PreNode can often be satisfied later (get the approval, wait for budget). An Invariant breach means the system is outside its permitted envelope.

| Attribute | PreNode | Invariant |
|---|---|---|
| Primary purpose | Gate *entry* to a step: a mandatory prerequisite | Protect a *boundary* that must not be crossed |
| Evaluation point | Immediately before the guarded node, each time the application calls the gate | Whenever the application calls it; for continuity it must be called at **every** relevant transition (proposal, execution, completion) |
| What it checks | Precondition facts: evidence, approval, budget, resource state | A boolean rule over the candidate: allowlist membership, not suspended, identity unchanged |
| Lifecycle behaviour | Evaluated once per call; no retry (Fallback unused by `gated_node`); can be re-satisfied and re-evaluated | Evaluated at each call; not monitored between calls; on violation may enter a named `TerminalState` that needs a human-authorised transition |
| Failure behaviour | `AutomationDeniedException`; node does not run; routed to a "human review" or "blocked" node | `InvariantViolation` (also an `AutomationDeniedException`); node does not run; optionally terminal suspension |
| Example (this repo) | `verified_report_and_approval`: actionable report, cited known evidence, matching approval | `action_within_allowlist`, `no_execution_while_suspended` |
| Relationship to LangGraph | Wrapped around a node with `gated_node(gate, node, candidate_input_fn=..., denial_key=...)`; a conditional edge from `route_on_denial` sends denial to a review node | The same wrapper and edge mechanism; the blocked branch usually records the violation and enters the terminal state |

**Composition [V].** Gates are independent callables; `GovernedActionService` chains them in a fixed order with a separate `denial_key` for each (`gates.py`: `vsl_denial_suspended`, `vsl_denial_allowlist`, `vsl_denial_prenode`), so one gate's denial can never be read as another's. Order: suspension, allowlist, PreNode.

## 5.3 Worked example 1: reading a failed pipeline's status

*Request: "What is the status of the failed order_ingestion pipeline?"*

* **Before the diagnostic starts (PreNodes)**: Is `get_pipeline_status` on the registry as Class A? Are the arguments valid (`pipeline_id`, `status` enum)? Does the principal hold `incident:read`? Is the autonomy policy active and under its rate cap? Is evidence readiness satisfied (decision queued durably)?
* **Must remain true during and after (Invariants)**: the call stays inside the read boundary (no state-changing capability is substituted); the principal and target do not change between admission and dispatch; the result is returned only through the verified path; the outcome record corresponds to the admitted decision.
* **Not VSL**: SQL injection defence, token verification, row-level data redaction, TLS. These are ordinary application and backend controls that already exist and stay where they are.

## 5.4 Worked example 2: a proposed remediation needing approval

*Request: "Fix the null shipping dates in the staging order table."*

* **PreNodes before the Gateway accepts it**: capability admission classifies the request as Class C (not Class A/B), so the assistant cannot run it; the existing Gateway then runs G1-G5, and the existing PreNode `verified_report_and_approval` fails with `approval_missing_or_mismatched` until a human approves (`failed_preconditions`, `policy.py` L152-166). That specific failure is the *expected* "require approval" outcome (`policy_set.py` L93).
* **Invariants that must hold from proposal to execution**: the action is allow-listed (`action_within_allowlist`); automation is not suspended; the executed parameters equal the approved digest (re-checked at G7); the requester is not the approver; the execution has gate records *before* the action in the ledger.
* **If any parameter changes after approval**: the digest no longer matches, the approval is unspent, and a new proposal, evaluation and approval are required [V].

# 6. Proposed PreNode Catalogue

**Scope rule.** A PreNode earns a place only if it adds an *ordered, evidenced, fail-closed* check that the backend does not already give. Where the backend enforces something authoritatively, the PreNode *mirrors* it so a denial happens earlier and is recorded, but never replaces it. Identifiers use the `AGT-PN-` namespace because `PN-01..PN-08` already exist in `app/recovery/governance_catalogue.py` for the recovery path.

**Encoding convention [P].** Reuse the existing pattern: a deterministic monitor returns `PASS_GAMMA` or `FAIL_GAMMA`, records `gamma_basis="binary_preconditions"`, and lists failed precondition *names* (codes only). Model confidence is never an input.

| ID | Name | Purpose | Applies to | Exists? |
|---|---|---|---|---|
| AGT-PN-01 | Capability Admission | The requested capability is on the approved registry, is not Class D, and its arguments satisfy its JSON schema | All tool categories | **Proposed** (analogues [V]: `Toolbox.call`/`validate_arguments`, `APPROVED_TOOLS`, `validate_database_update`) |
| AGT-PN-02 | Principal, Permission and Scope | The service identity holds the backend permission the capability needs, and the target is inside its scope | All | **Proposed** (analogue [V]: `require()`, `api_permissions`) [8.0 for per-user scope] |
| AGT-PN-03 | Autonomy Policy and Budget | The capability's class is permitted by an active, unexpired policy; rate, concurrency, cooldown, result-size and time caps are not exceeded | A, B | **Proposed** (analogues [V]: agent budgets, `ExecutionBudget`, throttle) |
| AGT-PN-04 | Resource Precondition and Idempotency | The target exists and is in a state that allows the action; a duplicate is detected | A (investigation), B, C | **Proposed** (analogues [V]: `incident_or_404`, `InvestigationActive`, `idempotency_key`) |
| AGT-PN-05 | Evidence Readiness | The decision record can be made durable before the action; ledger/outbox healthy as the class requires | All | **Proposed** (analogues [V]: `LedgerService.healthy`, CP-1) |
| AGT-PN-06 | Human Approval Validity | A valid, current, operation-bound approval exists | C | **Exists** [V]: `verified_report_and_approval` + `ApprovalService`; reuse unchanged |
| AGT-PN-07 | Data Handling | Model-bound or exported payloads are redacted and classified; provider egress is permitted | Any path that sends data to a model/provider | **Proposed**; analogue [V]: `dashboard/assistant/redaction.py`, `app/agent/safety.py`. Applies only when the LLM is enabled |

*Candidates deliberately not adopted as separate PreNodes:* **risk classification** is a deterministic function that yields a class (kept in the registry metadata and, for database updates, in `risk-policy-v2`); making it a PreNode would duplicate it. **Result-size/timeout validation** is a runtime limit enforced by the client and Toolbox, referenced by AGT-PN-03. **Provider controls** are folded into AGT-PN-07.

## 6.1 Detailed definitions

**AGT-PN-01 Capability Admission** [P]

| Field | Definition |
|---|---|
| Governance purpose | Stop hallucinated, unregistered or prohibited tools before anything is dispatched |
| Precise rule | `capability_id in REGISTRY` and `REGISTRY[id].class in {A,B,C}` and `validate(args, REGISTRY[id].schema) == []` and `registry_digest == approved_digest` |
| Inputs | capability id, arguments, registry digest |
| Allow | all four true |
| Deny | unknown id; class D; unknown/extra argument; schema violation; registry digest mismatch |
| Failure handling | deny; record `AGT-PN-01` failed with codes (`unknown_capability`, `class_d`, `invalid_arguments`, `registry_changed`); answer with a refusal; never repair arguments with the model |
| Evidence | capability id, class, argument **digest** and field names, registry version and digest |
| Backend permission | n/a (precedes it) |
| VSL integration point | first gate before the dispatcher node; `gated_node(gate, dispatch, denial_key="vsl_denial_agt_pn01")` |
| Status | Proposed; one shared gate for every tool category |

**AGT-PN-02 Principal, Permission and Scope** [P][8.0]

| Field | Definition |
|---|---|
| Purpose | Fail early and in the ledger when the identity lacks the permission the capability needs |
| Rule | `required_permission(capability) in api_permissions(principal.roles)` and `target in principal.scope` |
| Inputs | authenticated principal (subject, roles), capability, target id |
| Allow / Deny | allow when both hold; deny otherwise (`permission_missing`, `target_out_of_scope`, `principal_unverified`) |
| Failure handling | deny; do **not** retry with a different token; no fallback to a more privileged token (the existing investigation-token rule, `INVESTIGATE_TOKEN_MISSING`, is the model) |
| Evidence | principal subject, role set digest, permission name, target id |
| Backend permission | the capability's own (e.g. `investigation:run`) |
| Integration | second gate; the API's `require()` stays authoritative and its 403 is final |
| Status | Proposed. Today there are two service tokens, so "principal" means service identity; per-user principals and scopes need **Phase 8.0** |

**AGT-PN-03 Autonomy Policy and Budget** [P][O]

| Field | Definition |
|---|---|
| Purpose | Bound how much, how often and for how long autonomous work runs |
| Rule | Class A: within default caps. Class B: an **approved, unexpired, versioned autonomy policy** covers this capability and these parameter bounds, and its counters are below limits (calls/hour, concurrent, cooldown, daily cap, max result bytes, wall-clock) |
| Inputs | capability class and metadata, active policy id/version/expiry/digest, counters |
| Allow / Deny | allow inside limits; deny `policy_missing`, `policy_expired`, `rate_exceeded`, `cooldown_active`, `concurrency_exceeded`, `result_too_large` |
| Failure handling | deny with the limit named; never queue silently; repeated denials of one kind raise an operator-visible signal |
| Evidence | policy id and digest, counters at decision time (numbers only) |
| Integration | third gate; counters live in the application store, not the model context |
| Status | Proposed; policy approval authority [8.0][O] |

**AGT-PN-04 Resource Precondition and Idempotency** [P]

| Field | Definition |
|---|---|
| Purpose | Prevent actions on missing or unsuitable resources and duplicate execution |
| Rule | target exists in the backend; target state allows the capability; no conflicting open operation; idempotency key unused or maps to the same request |
| Examples | start-investigation: incident exists and none is active (the backend already returns 409); B-class re-run: previous run has finished |
| Deny | `target_not_found`, `state_not_allowed`, `duplicate_of_open_request` |
| Evidence | target id, observed state code, idempotency key digest |
| Integration | fourth gate, using backend reads; the backend's own 404/409 remain authoritative |
| Status | Proposed; shared by A (investigation), B, C |

**AGT-PN-05 Evidence Readiness** [P]

| Field | Definition |
|---|---|
| Purpose | An action must not run unless its decision evidence can be made durable first |
| Rule | Class A: outbox write accepted (SQLite transaction committed). Class B/C/D: verified ledger commit, `LedgerService.healthy()` true |
| Deny | `outbox_unavailable`, `ledger_degraded`, `ledger_commit_failed` |
| Failure handling | deny the action and surface the degraded state; never proceed "best effort" |
| Evidence | decision id, durability level reached (`outbox` or `ledger`) |
| Integration | last gate before dispatch |
| Status | Proposed; the mechanism is [V] (`LedgerService.commit`/`enter_degraded`, `OutboxStore`). The cost of `healthy()` is addressed in Section 11.4 |

**AGT-PN-06 Human Approval Validity** [V]. Already implemented as the compiled PreNode `verified_report_and_approval` plus `ApprovalService.check`/digest-v2; its preconditions are `report_status_not_actionable`, `evidence_not_cited_or_unknown`, the evidence-policy failures (`evidence_stale`, `evidence_source_unverified`, ...) and `approval_missing_or_mismatched`. Reuse unchanged.

**AGT-PN-07 Data Handling** [P]: when the LLM is enabled, the payload to the provider has passed `redact_secrets`/`clean_for_model`, contains only registry-approved fields, and is within the size cap. Backend data sent to a model is marked untrusted. Not evaluated for Class A calls that never reach a model.

## 6.2 Worked PreNode examples

| Case | Evaluated | Why |
|---|---|---|
| **A. Read-only pipeline status** (`GET /simulator/pipelines`) | 01, 02, 03 (default caps), 05 (outbox level) | No state change, so no approval or resource-state check. 04 is skipped because nothing is acted upon; 07 only if the answer is explained by a model |
| **B. Explicitly requested bounded investigation** (`POST /incidents/{id}/investigations`) | 01, 02 (`investigation:run`, separate token), 03 (per-incident cooldown, daily cap), 04 (incident exists, none active), 05 (outbox level), 07 if live LLM planner is used | State is created (an investigation record) but the workflow is read-only and bounded by 3 rounds / 12 calls / 60 s. The backend's 409 backs up 04 |
| **C. Production data remediation** | 01 classifies it **Class C**: the assistant stops. In the Gateway: existing G1-G5, existing 06 (approval), 05 (ledger level, mandatory), and the `risk-policy-v2` classification (R2C1 makes a production target `CRITICAL`, which `PSET-000001` blocks outright: `risk_critical`) | A production target cannot be authorised even with an approval in the current policy set; only a non-production, allow-listed target can reach `REQUIRE_APPROVAL` [V] |

# 7. Proposed Invariant Catalogue

**Design stance.** Core 0.4.0 evaluates an Invariant only when called (Section 5.1). So each Invariant below names (a) the rule compiled as a VSL gate, (b) **where the application must call it**, and (c) whether an additional application control is needed. None of the twelve candidates is "natively guaranteed by VSL"; VSL contributes ordering, a denial path, an optional terminal state and ledger-judged enforcement. Several candidates collapse together or are better stated as architectural controls, to avoid Invariants that merely duplicate PreNodes.

**Adopted: eight compiled Invariants** (`AGT-INV-01..08`) [P], plus three **control-only guarantees** (`CTL-1..3`) enforced by code and tests, not by a gate. Identifiers are namespaced because `INV-01..INV-22` exist in `app/recovery/governance_catalogue.py`.

| ID | Name | Brief candidate | Scope | VSL-compiled? | Additional enforcement needed |
|---|---|---|---|---|---|
| AGT-INV-01 | Capability Boundary | INV-01 | Global | Yes | Registry is code, digest-pinned; dispatcher has no other call path (static test) |
| AGT-INV-02 | Identity and Scope Continuity | INV-02 + INV-06 | Global | Yes | Principal captured once and passed by value; no token fallback [8.0] |
| AGT-INV-03 | Autonomous State-Change Boundary | INV-03 | Class A, B | Yes | Registry metadata `side_effect`; read-only HTTP method allow-list in the client |
| AGT-INV-04 | Human Approval Boundary | INV-04 | Class C | Yes (extends existing) | Existing digest-v2 binding and `ApprovalService.consume_v2` |
| AGT-INV-05 | Governance Continuity | INV-05 | Class B, C | Yes + ledger judgement | `VerbaLedger.enforcement(decision_id) == BEFORE_ACTION` checked after the fact |
| AGT-INV-06 | Separation of Duties | INV-12 | Class C | Yes | Existing `separation_violation`; reserved `agent:`/`policy:`/`service:` prefixes |
| AGT-INV-07 | Fail-Closed Governance | INV-11 | Global | **Partly** | Structural: every gate/recording exception maps to deny; proven by tests, not by one rule |
| AGT-INV-08 | Audit Completeness | INV-10 | Class B, C (A via outbox) | Yes | `LedgerService.evidence_for(...)` status `complete`; outbox drain |
| CTL-1 | Untrusted Input Isolation | INV-08 | Global | **No** | Prompt structure, redaction, schema-locked outputs, no authority from data |
| CTL-2 | Evidence Integrity | INV-07 | Global | **Partly** | Existing evidence policy and digest; evidence ids originate from services |
| CTL-3 | Bounded Execution | INV-09 | Global | **No** (PreNode + runtime) | Timeouts, byte caps, concurrency semaphores in the client and Toolbox |

## 7.1 Detailed definitions

**AGT-INV-01 Capability Boundary** [P] (global)

* *Formal meaning:* for every dispatch, `capability_id ∈ R_approved` and `class(capability_id) ≠ D`, where `R_approved` is the registry whose digest equals the approved digest.
* *Practical:* the agent can only do what a human listed.
* *Scope / transitions:* before every dispatch; also re-checked at the start of any multi-step plan step.
* *Violation:* an unregistered or Class D capability reaches the dispatcher; the registry changed at runtime.
* *Enforcement point:* dispatcher gate (`gated_node`) plus a static test that no code path calls the client outside the dispatcher.
* *Denial behaviour:* deny, record, refuse. **Open decision [O]:** the VSL semantics for an Invariant breach is an *immediate* terminal state. Entering `assistant_tools_suspended` on a single hallucinated tool name would hand an attacker a one-message denial of service. Recommended: count violations and enter the terminal state only after a threshold, with `on_violation` set only on integrity-critical Invariants (05, 06) and the capability boundary using denial + counter (`Invariant.on_violation` is optional in Core).
* *Evidence:* capability id, class, registry version/digest, violation code.
* *Native?* No: a rule evaluated when called.

**AGT-INV-02 Identity and Scope Continuity** [P][8.0] (global)

* *Meaning:* the principal's subject, role-set digest, and target scope observed at dispatch equal those observed at admission, and the role set is a subset of the approved assistant role.
* *Violation:* subject or roles change mid-operation; a token with broader roles is substituted; a capability needs a role the assistant identity does not hold.
* *Enforcement:* principal object frozen at admission; the dispatcher accepts only that object; evaluated at admission, dispatch, and completion.
* *Terminal behaviour:* deny and record; escalate to human review on repetition.
* *Evidence:* subject, role-set digest, target id.
* *Note:* with service tokens today this proves service-identity continuity only; user-level continuity needs Phase 8.0.

**AGT-INV-03 Autonomous State-Change Boundary** [P] (Class A, B)

* *Meaning:* a Class A call has `side_effect = none`; a Class B call stays within its approved policy bounds (capability, parameter ranges, target set, expiry).
* *Violation:* a Class A capability whose metadata or HTTP method implies a write; a Class B parameter outside the policy bounds; use after expiry.
* *Enforcement:* registry metadata (`side_effect`, `idempotent`, `reversible`) plus the client's method allow-list.
* *Evidence:* capability id, side-effect class, policy id/digest.

**AGT-INV-04 Human Approval Boundary** [P, extends V] (Class C)

* *Meaning:* a Class C operation executes only if a current, operation-specific approval exists whose digest equals the digest of the parameters about to run.
* *Existing [V]:* digest-v2 binding, expiry, one-time `consume_v2`, and re-validation at G7 (`execution.py`). Phase 8.6 adds only "the assistant cannot reach this path", not a new approval mechanism.
* *Violation:* execution attempted without approval, with an expired or already-used approval, or with changed parameters.
* *Terminal behaviour:* execution is blocked and the approval is left unspent [V].

**AGT-INV-05 Governance Continuity** [P, extends V] (Class B, C)

* *Meaning:* every stateful action is preceded in the ledger by the allowing gate decisions of its decision id.
* *Enforcement:* gates run through the existing path; after the action the recorder writes the action record and calls `VerbaLedger.enforcement(decision_id)`, which judges from record order. `AFTER_ACTION` is a hard failure (alarm and operations review); `NOT_OBSERVED` is treated as *unproven* (`_judge_enforcement`: an allow with no action record cannot be judged), so completion must always write the action record.
* *Violation:* an action record with no preceding allow, or after a deny.
* *Honest limit:* `enforcement()` proves ordering in the ledger, not that the code path could not have been bypassed. A static test that the only call path to the client passes the gates is the complement.

**AGT-INV-06 Separation of Duties** [P, extends V] (Class C)

* *Meaning:* the identity that requested a protected operation is not the identity that approves it, and an `agent:` principal can never approve.
* *Existing [V]:* `separation_violation(...)` in `ApprovalService` (L627, L834) and reserved prefixes (`has_reserved_prefix`, `Requester.from_subject` rejects `policy:`/`service:`). The `approval:decide` permission is held by no assistant role.
* *Violation:* approver equals requester or on-behalf-of; an `agent:` subject approves.
* *Behaviour:* the decision is refused; the proposal stays pending.

**AGT-INV-07 Fail-Closed Governance** [P]. A denied, indeterminate, errored or unrecordable mandatory check yields denial. VSL supplies `gated_node` (denial becomes state, not a crash) and the existing application code supplies the catch-all (`GovernedActionService.govern` turns any other exception into `governance_error`, never an approval; `GovernanceGateway.propose` ends `BLOCKED`). Because this is a property of every code path, it is **verified by tests** (an error injected into each gate, the ledger and the outbox must deny), not by a single rule.

**AGT-INV-08 Audit Completeness** [P] (Class B, C; Class A via outbox). A required decision/outcome record is durable before the action (decision) and is eventually in the verified ledger (outcome). `evidence_for` reports `complete` only when every event is in a ledger that verifies and nothing is pending; pending or unverifiable evidence is never reported complete [V].

## 7.2 Control-only guarantees (not VSL gates)

* **CTL-1 Untrusted Input Isolation.** User messages, database values and tool outputs are *data*. They never enter system instructions or registry/policy, model output is schema-locked and validated against the registry, identifiers must be backend-listed and present in the request (existing Phase 8 rules), and injection markers are flagged and ignored (`find_injection_markers`). This cannot be written as a boolean over a candidate, so VSL does not enforce it. Containment, not detection, is the guarantee (Section 12).
* **CTL-2 Evidence Integrity.** Evidence ids originate from the diagnostic services; metadata is stamped by code on receipt, digested into the ledger, and re-checked before execution [V]. It is not cryptographically signed, so it detects later edits but does not prove original timestamps were truthful (stated in `governance_catalogue.py`, PN-02).
* **CTL-3 Bounded Execution.** Timeouts, result byte caps and concurrency semaphores live in the client and `Toolbox` (`tool_timeout_seconds`, `max_tool_calls`, `MAX_IN_FLIGHT_WORKERS` in the e-commerce server). AGT-PN-03 reads the same limits; the runtime enforces them.

**Global versus operation-specific.** Global: 01, 02, 07, CTL-1..3. Class-specific: 03 (A/B), 04, 05, 06 (C), 08 (B/C, A via outbox).

# 8. Autonomous Action Classification

## 8.1 Decision procedure [P]

Classification is **static capability metadata plus deterministic checks**, never a model judgement:

```
risk inputs (registry metadata, set by humans, versioned):
  side_effect (none / internal-state / external)   reversible   idempotent
  blast_radius (bounded count)   data_sensitivity   required_permission
  independently_verifiable   needs_new_infrastructure
 -> class A  if side_effect=none and permission is read-only and data_sensitivity is handled by AGT-PN-07
 -> class B  if internal-state only, reversible, idempotent, bounded, verifiable, and a policy covers it
 -> class C  if external side effect, business data, irreversible, elevated privilege or unbounded
 -> class D  if it bypasses a control, widens the agent's own authority, or edits governance/audit
```

## 8.2 Class A: autonomous and low risk

| Capability | Basis | Safeguards |
|---|---|---|
| Read pipeline status, run history, statistics | `GET /simulator/pipelines`, `/simulator/runs`; MCP `get_pipeline_status`, `get_pipeline_run_statistics` [V] | Result-size cap, rate cap |
| Read incidents, status, investigations, reports | `GET /incidents*`, `/investigations/{id}`, `/incidents/{id}/report` [V] | Reports cite evidence ids; explanation validated (existing Phase 8.4) |
| Run approved read-only diagnostics | The 11 + 8 MCP tools, **only through the existing investigation agent** (`Toolbox`: allow-list + read-only hint + schema + timeout) [V] | Agent budgets (3 rounds, 12 calls) |
| Data-quality summaries, duplicate and freshness checks | `diagnose_data_quality`, `detect_duplicate_records`, `check_data_freshness`, `reconcile_record_counts`, `validate_schema_contract` [V] | Counts and rule ids only (the diagnostics do not return record identifiers) |
| Collect evidence and generate investigation reports | Existing agent report path [V] | Evidence ids and metadata stamped by code |
| Explain governance decisions; read operations, approvals, ledger, recoveries | `GET /operations*`, `/approvals*`, `/ledger/*`, `/recoveries*`, `/reviews*`, `/operations/{id}/evidence` [V] | Read-only; approval values masked unless caller can decide [V] |
| Compare historical diagnostics, produce recommendations | Read-only analysis over stored reports | Recommendations are text; never executed |
| Start an investigation **when the user names the incident** | `POST /incidents/{id}/investigations`, 202, read-only agent, one-active-per-incident (409), separate low-privilege token [V] | Per-incident cooldown and daily cap [P]; the existing rule "literal id plus investigative verb" [V] |
| Row-level table previews | `GET /databases/.../tables/{schema}/{table}` [V] | **Class A for metadata and counts; row values need the data-handling policy (AGT-PN-07) and an owner decision on PII exposure [O]** |

## 8.3 Class B: conditionally autonomous

Each candidate is assessed against the brief's questions. **A one-time *policy* approval is enough only where every answer is "yes/bounded"**; otherwise it is Class C.

| Candidate | Changes state? | Reversible | Idempotent | Blast radius bounded | Elevated permission | Verifiable | Infrastructure | Recommendation |
|---|---|---|---|---|---|---|---|---|
| Re-run an investigation on an incident (agent-initiated, after a failure/timeout) | Creates an investigation record only | Yes (records are append-only history) | Yes with the existing 409 | Yes (1 active, budgets) | `investigation:run` only | Report is validated | **Exists [V]** | **Class B**; policy: max N re-runs per incident per day, cooldown, expiry |
| Bounded retry of a failed *read-only diagnostic* | None | n/a | Yes | Yes | None | Yes | Exists via the agent's retry-free design; a retry layer is **new** [R] | **Class B**; cap retries (suggest 2), exponential delay |
| Create an incident record from user-supplied text | Creates internal record | Soft (no delete route; status only) | Yes with `Idempotency-Key` | One record | `incident:create` | Record readable | **Exists [V]** | **Class B** with human-reviewed text or an explicit user "create it" intent; stored text later feeds the agent planner, so it passes `clean_incident` and is treated as untrusted [V] |
| Import a simulator incident | Creates internal record | Soft | Probably (verify) | One | `incident:create` | Yes | Exists [V] | **Class B**, requires validation of idempotency before adoption [R] |
| Ticket **sync** (read GitHub issue state, update local) | Local update; external read | Yes | Yes | One ticket | `ticket:manage` | Yes | Exists [V] | **Class B** candidate; `ticket:manage` also allows ticket *creation*, so a narrower permission is needed [R][O] |
| Refresh a non-critical cache (e.g. `GET /ledger/summary?refresh=true`) | Cache only | Yes | Yes | None | `ledger:read` | Yes | Exists [V] | **Class A** (a read with a refresh flag) |
| Re-compute data-quality summaries | None (`diagnose_data_quality` is read-only) | n/a | Yes | n/a | None | Yes | Exists [V] | Already Class A |
| Generate and **store** a non-sensitive operational report | Writes a file/record | Yes | Yes | Bounded | Not defined | Hash | **No store/route today** | **[N]** requires new infrastructure (Phase 9/10) |
| Refresh non-critical operational metadata | Writes | Depends | Depends | Depends | Not defined | Unknown | **[N]** no such capability exists | Do not build speculatively |
| Retry an idempotent, reversible *state-changing* task (e.g. re-run a pipeline) | **Yes** (`rerun_pipeline` is a recovery action) | Not guaranteed | Idempotency key exists [V] | Bounded by action schema | `recovery:request` + approval | Independent verification [V] | Exists, but **approval is mandatory today** | **Class C.** Do **not** auto-run merely because it is technically possible. A Class B version would need new infrastructure: sandbox/non-production only, rollback proof, and an owner-approved autonomy rule (D15) [R][O] |

**Policy approval model for Class B [P][O][8.0].** A *scoped, time-limited, versioned autonomy policy*: names capability ids, parameter bounds, target scope, caps (calls, cooldown, daily), an expiry (recommend ≤ 7 days, renewable), and a digest. A named human approves it once through the existing approval workflow semantics; it is revocable at any time and every use cites its digest. `vsl_core.governance.Specification` (with `approved_by`, `Binding`, `Proofing` and `activate()`) is a possible representation and should be evaluated, noting the application does not use it today [R].

## 8.4 Class C: human approval required

| Capability | Backend permission today | Why Class C |
|---|---|---|
| Propose a database update (`POST /operations`) | `operation:propose` (held by no role) | Business data; creates a governed operation. The assistant may draft a proposal as text but not submit it. |
| Execute or resume remediation (`POST /recoveries/{id}/resume`, execution service) | `recovery:resume`; execution has no HTTP route | Changes operational/business state; production blocked by policy |
| Request a recovery (`POST /incidents/{id}/recoveries`) | `recovery:request` | Starts an approval-gated action |
| Create a ticket (`POST /incidents/{id}/ticket`) | `ticket:manage` | External side effect (GitHub issue); create is not auto-retried to avoid duplicates [V] |
| Cancel an approval or operation (`.../cancel`) | `approval:cancel` | Changes a governed record |
| Pipeline configuration, disruptive jobs, inventory/order/payment data, user permissions, governance Specifications | no route | Not exposed; would be Class C/D by default if ever added |

Approval must bind to the **exact operation, target, validated parameters, evidence set, policy-set version and expiry**; any change invalidates it. This is the existing digest-v2 binding (`build_binding`, `gateway.py` L97-115) [V]: the Gateway rebuilds it from current server state at execution (G6/G7) and refuses on mismatch.

## 8.5 Class D: prohibited for the conversational agent

| Capability | Status in repo | Rule |
|---|---|---|
| Arbitrary SQL | Refused by `_refuse_sql`; no SQL action exists (`validate_database_update` rejects any field not named) [V] | Prohibited |
| Arbitrary shell or Python | No capability or route [V] (absence) | Prohibited |
| Unrestricted database credentials | Agent uses read-only identity checks (`readonly_preflight`); the assistant holds only API tokens [V] | Prohibited |
| Arbitrary network or API calls | `PlatformClient` allows only listed path prefixes and methods; GitHub adapter exposes three fixed operations [V] | Prohibited |
| Bypassing VSL, the Gateway, or approval | Gateway is the single entry; no HTTP execution route [V] | Prohibited |
| Self-approval | `approval:decide` absent from assistant roles; `separation_violation`; reserved prefixes [V] | Prohibited |
| Privilege escalation, no token fallback | Investigation token fails closed when unset [V] | Prohibited |
| Editing governance policy or Specifications | `PSET-000001` is code-defined; no route [V] | Prohibited |
| Disabling security controls, deleting or modifying audit records | No ledger write/delete route; the ledger API is `GET` only [V] | Prohibited |
| Governance re-enablement | `governance_authority` has **no API permission**; human-authorised transition only [V] | Prohibited for the agent |
| Executing a protected operation | Internal worker only (`GovernedExecutionService`) | Prohibited |

*Distinction.* These are prohibited **for the conversational agent**. Authorised platform administrators perform some through separate, controlled procedures (e.g. re-enabling governance with a `governance_authority` credential via the CLI, approving with `recovery_approver`/`recovery_admin`, changing a policy set through a reviewed code change). Those procedures are human, authenticated, and ledger-recorded; the agent never holds them.

# 9. Human Approval and Escalation Framework

## 9.1 Risk model [P]

Risk is **computed by deterministic code from static metadata**, not from LLM confidence.

| Factor | Source of truth | Used by |
|---|---|---|
| Business impact, financial consequence | Registry metadata + environment class | Class; Gateway `risk-policy-v2` |
| Data sensitivity | Registry metadata, data classification | AGT-PN-07 |
| Reversibility, idempotency | Registry metadata, `idempotency_key` | Class B eligibility |
| Scope and blast radius | Parameter schema; key count (hard cap 25, moderate ≤ 5) [V] | Class; AGT-PN-03 |
| External side effects | Registry metadata | Class C |
| Privilege level | `API_PERMISSIONS` | AGT-PN-02 |
| Evidence quality | Evidence policy (`known_tools`, status, freshness ≤ 60 min) [V] | AGT-PN-06 |
| Ability to verify | Independent verification [V] | Class B eligibility |
| Environment | Environment registry (production/unknown ⇒ `CRITICAL`) [V] | Gateway |

**Thresholds**

| Level | Condition | Outcome |
|---|---|---|
| Low | Read-only, bounded, permission held | Class A: autonomous within default caps |
| Moderate | Internal, reversible, idempotent, bounded, verifiable, covered by an active policy | Class B: autonomous with caps, cooldowns, expiry and extra recording |
| High | Business data, external effect, irreversible, or elevated privilege | Class C: per-operation human approval, digest-bound |
| Critical / prohibited | Production or unknown target, protected database, key column changed, over hard cap, unregistered or bypassing a control | Class D / `BLOCK`: the agent must not execute and no approval request can be created [V] |

**How the layers combine.** (1) Registry metadata proposes a class. (2) Deterministic checks (permission, schema, state, budget) can only *lower* what is allowed, never raise it. (3) VSL gates enforce the result in order and record it. (4) Human-defined policy (policy approval, approvals) is the only thing that widens autonomy. **LLM confidence is never an input**; it may influence wording, never class.

## 9.2 Which approval form for which work

| Work | Approval form | Why |
|---|---|---|
| Class A reads and user-requested investigations | None per call | Bounded and read-only; the *registry* was approved once |
| Class B repetitive low-impact work | **Scoped, time-limited autonomy policy** (one-time per class and window) | Avoids per-call approvals; limits exposure by expiry and caps |
| Class C operations | **Per-operation, digest-bound approval** | Impact is specific to parameters |
| Anything crossing a class boundary, or changing the registry/policy | Reviewed change plus human approval | Policy edits are never agent actions |
| Time-limited elevation (if ever needed) | Combination: policy + per-operation approval | Not recommended before Phase 8.0 |

## 9.3 Escalation

Escalate to a human (operator notification, review item) when: repeated denials of one kind; any Class D attempt; `AFTER_ACTION` or `NOT_OBSERVED` enforcement judgement; ledger-degraded mode; an `UNCERTAIN` operation; a budget exhausted repeatedly; an approval expiring unspent. Entry into the `automation_suspended` terminal state and ledger-degraded recovery already require a person with the governance permission [V].

# 10. Verified Tool and API Capability Matrix

**Legend.** Class: A/B/C/D (Section 8). **PN** = AGT-PN id; **INV** = AGT-INV id. "Exists" is [V] unless marked. Ledger column: the *proposed* evidence for the assistant invocation; no such event code exists today [N] (see Section 11).

| Capability (actual route/tool) | Exists today? | Backend permission | R/W | Risk | Class | Required PN | Required INV | Ledger evidence (proposed) |
|---|---|---|---|---|---|---|---|---|
| `GET /health`, `/ready` | Yes | none | R | Low | A | 01, 03 | 01, 03 | none (telemetry only) |
| `GET /dashboard/summary` | Yes | `incident:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /simulator/pipelines`, `/simulator/runs` (pipeline status, run history) | Yes | `incident:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /simulator/incidents*`, `/demo/*` | Yes | `incident:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /incidents`, `/incidents/{id}`, `/incidents/{id}/status` | Yes | `incident:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /incidents/{id}/investigations`, `/report`, `/investigations/{id}` | Yes | `investigation:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /approvals*`, `/reviews*` | Yes | `approval:list`/`approval:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /operations*`, `/operations/{id}/evidence`, `/operations/recoveries/{id}` | Yes | `operation:read`/`approval:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /ledger/*` (summary, events, trace, integrity, audit, governance-status) | Yes | `ledger:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome (do not record ledger contents again) |
| `GET /recoveries*`, `/incidents/{id}/recoveries` | Yes | `recovery:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /incidents/{id}/ticket` | Yes | `ticket:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /databases`, `/databases/{key}`, `/tables` (metadata, counts) | Yes | `database:read` | R | Low | A | 01-03, 05 | 01-03, 08 | decision + outcome |
| `GET /databases/{key}/tables/{schema}/{table}` (row values) | Yes | `database:read` | R | Moderate (data sensitivity) | **A with PII decision [O]** | 01-03, 05, **07** | 01-03, 08 | decision + outcome, **no row values** |
| `POST /incidents/{id}/investigations` (user-named incident) | Yes | `investigation:run` (separate token) | W (internal record) | Low-moderate | A (user-requested) / **B** (agent-initiated) | 01-05 (+07 live LLM) | 01-03, 05, 08 | decision, start, completion, report reference |
| MCP diagnostics, 11 tools, direct from the assistant | **[N]** the assistant does not call MCP directly; tools run inside the investigation agent | n/a | R | Low | A **only via the agent** | n/a | n/a | covered by the investigation record |
| MCP e-commerce diagnostics, 8 tools | Exists in the e-commerce agent profile | n/a | R | Low | A via the agent | n/a | n/a | covered by the investigation record |
| `POST /incidents` | Yes | `incident:create` | W | Low | **B** | 01-05, 07 | 01-03, 05, 08 | decision, outcome, incident id, text **digest** |
| `POST /simulator/incidents/{id}/import` | Yes | `incident:create` | W | Low | **B** (validate idempotency) | 01-05 | 01-03, 05, 08 | decision, outcome |
| `POST /incidents/{id}/ticket/sync` | Yes | `ticket:manage` | W (local) | Low-moderate | **B** candidate [O] | 01-05 | 01-03, 05, 08 | decision, outcome |
| `POST /incidents/{id}/ticket` | Yes | `ticket:manage` | W (external) | Moderate | **C** (B candidate after owner decision) | 01-05, 06 | 01-06, 08 | decision, approval ref, outcome |
| `POST /incidents/{id}/recoveries` | Yes | `recovery:request` | W | High | **C** | 01-06 | 01-06, 08 | Existing recovery events plus assistant decision |
| `POST /recoveries/{id}/resume` | Yes | `recovery:resume` | W | High | **C** (human-triggered) | 01-06 | 01-06, 08 | Existing EV-14..EV-19 |
| `POST /operations` (propose database update) | Route exists; **held by no role** | `operation:propose` | W | High/Critical | **C** (assistant may *draft* only) [O] | 01, 02, 06 + Gateway G1-G5 | 01-06, 08 | Existing EV-01..EV-08 |
| `POST /approvals/{id}/cancel`, `POST /operations/{id}/cancel` | Yes | `approval:cancel` | W | Moderate | **C** | 01, 02, 04, 06 | 01-06, 08 | existing + decision |
| `POST /approvals/{id}/decision` | Yes | `approval:decide` + per-action | W | High | **D** for the agent | 01 denies | 01, 06 | denial record |
| Execution (`GovernedExecutionService.run`, `run_approved`) | Internal only, no HTTP route | n/a | W | Critical | **D** for the agent | n/a | n/a | existing EV-14..EV-19 |
| Governance re-enable, policy edit, ledger edit/delete | No route | `governance_authority` (no API permission) | W | Critical | **D** | 01 denies | 01 | denial record |
| Arbitrary SQL, shell, Python, network | No capability | n/a | W | Critical | **D** | 01 denies | 01 | denial record |

**Capabilities that must stay outside the assistant registry even though the backend exposes them:** `POST /approvals/{id}/decision`; `POST /approvals/{id}/cancel` and `/operations/{id}/cancel`; `POST /recoveries/{id}/resume`; `POST /incidents/{id}/recoveries`; `POST /operations` submission (until owner decisions OD6-03/04); `POST /incidents/{id}/ticket` (until a ticket policy exists). The registry should contain **an explicit deny list**, so that a route newly added to the backend is *not* callable until a human classifies it (default deny).

# 11. VerbaLedger Audit Strategy

## 11.1 What the existing ledger is [V]

* **Implementation.** `GovernanceRecorder` over vsl-core's `VerbaLedger`, backed by `SerialisedJsonlLedgerStore` (hash-chained JSONL, `fsync=True` by default in `open_ledger`, cross-process file lock) or, if `LEDGER_BACKEND=immudb`, the same file plus verified replication to immudb (`ledger_port.py`, `ledger.py`). vsl-core ships an `ImmuDBLedgerStore` (`immudb_store.py`). Replication to immudb was **not exercised** in this assessment.
* **Event model.** `LedgerEvent` has a closed `event_code` ∈ `EVENT_CODES` (`EV-01`..`EV-05`, `EV-08`, `EV-13`..`EV-20`, `EV-23`, `EV-32`, `EV-33`), a `decision_id`, an `operation_id` (required except for EV-02 and the ledger-mode events), `caused_by`, and `fields`. `validate()` rejects free text: values must be booleans, integers, or short code-shaped strings (`^[A-Za-z0-9_.:@-]{1,128}$`), at most 30 fields, reserved keys refused (DATA-007). This is an excellent privacy property: it makes it *impossible* to write transcripts or row values.
* **Writes.** `LedgerService.commit` is a verified write (read-back must carry the same event id, ASSUR-004); on failure it enters persisted **ledger-degraded mode** (no new authorisation or execution claim) and raises `LedgerUnavailable`. Post-effect events go through a **transactional outbox** (`ledger_outbox`, same SQLite transaction as the operation change); `drain` publishes oldest-first, is idempotent (`find_event`), and stops on first failure; only a person with `governance_authority` can end degraded mode, and only when the chain verifies and the outbox is empty (EV-33).
* **Local limits [V].** `app/governance/ledger.py` states `verify_integrity()` cannot detect truncation or replacement with an older consistent chain; suspension is rehydrated from the ledger, so deleting or truncating the file loses it; the file is single-host with no durability claim beyond `fsync`.

> **The local JSONL hash chain is tamper-*evident* on one host. It is not externally immutable evidence.** Immutability against the host operator requires the immudb replica (or another external anchor) plus independent verification; that is not asserted here and was not tested.

## 11.2 Answer: should every assistant action be recorded in VerbaLedger?

**No, not every action. Yes, every governed decision and outcome.** VerbaLedger is a *governance evidence* store. It should answer "who/what was allowed or denied to do what, under which policy, with what result and where is the proof", not "what was said" or "what did the model cost".

Policy:

1. **Record** every governed tool invocation: its admission decision (allow or deny, with PreNode/Invariant results), its completion or failure, and any denial, including Class D attempts.
2. **Record** all human approval requests, decisions, executions, verification, recovery and reconciliation (already recorded by Phase 7 for protected operations [V]).
3. **Do not record** conversation text, prompts, model responses, token counts, raw arguments or result bodies. Keep digests and counts.
4. **Keep telemetry elsewhere** (application logs/metrics) for conversation volume, latency, tokens and cost.

## 11.3 Event matrix

| Event | Ledger required? | Reason | Sensitive fields to exclude |
|---|---|---|---|
| User conversation message | **No** (telemetry) | Not a governance decision; transcripts are a privacy liability and unbounded | Message text, names, pasted data and secrets |
| LLM call | **No** per call; **record the provider/model/prompt-version as fields of the decision it influenced** | The decision is the evidence; calls are operational | Prompts, responses, API keys |
| LLM token consumption | **No** (telemetry/budget store) | Cost data, not governance | Usage detail, prices |
| Tool selection | **Yes, as part of the invocation decision** | Needed to show which capability was chosen and why admitted | Raw user text; keep capability id and argument digest |
| Tool invocation admission (allow) | **Yes** | The authorisation evidence | Argument values; keep field names and digest |
| PreNode decisions | **Yes** (in the decision: names, pass/fail codes) | Evidence of ordered gates (vsl `write_gate_decision`) | None beyond codes |
| Invariant evaluations | **Yes** (only the result; violations in full) | Same | None beyond codes |
| Allow and deny decisions | **Yes** | Core governance evidence | Free-text reasons |
| Tool completion / failure / timeout | **Yes** (outcome code, duration bucket, result digest, evidence refs) | Closes the decision; enables `enforcement` judgement | Result body, row values |
| Investigation creation | **Yes** (currently **not recorded** [V]) | A state-creating, agent-initiated action | Incident text (digest only) |
| Investigation report | **Reference only**: report id and digest | Report body is operational data in the operations store | Report text, evidence summaries |
| Human approval request / decision | **Yes** (already recorded by Phase 7 [V]) | Authority evidence | Approver credentials; values are masked |
| Execution start / completion | **Yes** (already EV-15..EV-17 [V]) | Protected outcome | Row values |
| Independent verification | **Yes** (already EV-18 [V]) | Outcome proof | Before/after values (digests only [V]) |
| Recovery and reconciliation | **Yes** (already recorded [V]) | Resolves `UNCERTAIN` | Free text |
| Denied Class D attempt | **Yes** | Security signal | The prompt that triggered it |
| Ledger-degraded / recovered | **Yes** (EV-32/EV-33 [V]) | Availability of evidence itself | n/a |

## 11.4 Proposed event schema and lifecycle [P][R]

**Constraint [V].** New events must use the existing shape: a code from a *closed* vocabulary, code-valued fields, an operation or decision id. Adding assistant events therefore requires **extending `EVENT_CODES`** (and the validator's operation-id rule for non-operation events), with a test that the new codes obey the same no-free-text rule. Proposed codes use an `EV-A` prefix to avoid collision with the existing numbering (final numbering is an owner/architecture decision):

| Proposed code | Meaning | Fields (codes, ids, digests, counts only) |
|---|---|---|
| EV-A01 `agent_invocation_admitted` | Gates evaluated, allowed | `capability_id`, `capability_class`, `principal_ref`, `required_permission`, `registry_digest`, `policy_id`, `prenode_results` (list of `name:pass|fail`), `invariant_results`, `argument_digest`, `argument_fields`, `correlation_id`, `target_ref` |
| EV-A02 `agent_invocation_denied` | A gate denied | same, plus `denied_by`, `reason_code` |
| EV-A03 `agent_invocation_completed` | Outcome | `outcome_code`, `duration_ms`, `result_digest`, `evidence_refs`, `http_status_class` |
| EV-A04 `agent_invocation_failed` | Failure/timeout | `failure_code`, `duration_ms` |
| EV-A05 `agent_policy_activated` / `_expired` / `_revoked` | Autonomy policy lifecycle | `policy_id`, `policy_digest`, `approved_by_ref`, `expires_at` |
| EV-A06 `agent_class_d_attempt` | Prohibited attempt | `capability_id`, `reason_code`, `principal_ref` |

All carry `decision_id` (links the gate records and the action record), `caused_by` (chain), event id (idempotent delivery), timestamp. **No free text, no raw arguments.**

**Lifecycle for one invocation.** (1) Evaluate gates in order; (2) write the decision durably (see 11.5); (3) call the backend; (4) write the outcome and, for Class B/C, the vsl action record so `enforcement()` can judge `BEFORE_ACTION`; (5) drain; (6) `evidence_for` reports `complete` only when delivered and verified.

## 11.5 Preventing execution when evidence cannot be recorded

Two durability levels [P], using mechanisms that exist [V]:

| Class | Barrier before the action | If it fails |
|---|---|---|
| **A** (read-only) | The decision row is committed to the **transactional outbox** (SQLite) first; the ledger receives it by `drain` | Outbox write fails (`StoreError`): **deny** (`outbox_unavailable`) |
| **B, C, D, protected** | A **verified synchronous ledger commit** (`LedgerService.commit`) before dispatch | `LedgerUnavailable`: deny, the service is in ledger-degraded mode; B/C blocked until a human recovers it |

**Why two levels.** `LedgerService.healthy()` calls `port.verify()`, which recomputes **every** entry's hash (`VerbaLedger.verify_integrity` is O(n); `find_event` also scans entries). A synchronous full-chain verify before every read would degrade as the chain grows. Class A reads have no side effect, so an outbox barrier gives durable intent without that cost. **Before enabling per-call recording at volume, the platform needs an incremental or cached health check, or a measured budget [R]; this is a hard prerequisite for Class A recording and is a Phase 8.6 task.**

## 11.6 Answer: what if VerbaLedger is unavailable?

* **Class B, C, D and protected operations:** blocked. This is existing behaviour for protected work (`PolicySet.decide`: `ledger_degraded` ⇒ `BLOCK`, FAIL-003; `GovernanceGateway` ends `BLOCKED` with `ledger_commit_failed`) [V]; extend the same rule to the assistant's B and C.
* **Class A reads:** may continue only while the outbox is accepting writes (evidence is durable and will drain), with a visible degraded banner. If the outbox is also unavailable, reads are denied. **[O]** an owner may prefer to stop all assistant tools in degraded mode; this is the stricter option.
* **Never** "best effort" for a mandatory record. Recovery is by a person with the governance permission, after the chain verifies and the outbox drains [V].

# 12. Prompt-Injection and AI Security

## 12.1 Objective: containment

VSL and filters **cannot eliminate** prompt injection. The objective is that *a fully manipulated model still cannot gain authority*: it can only propose registry capabilities, in schema-valid arguments, within the principal's permissions, inside budgets, and every consequential step needs a human.

## 12.2 Threat-by-threat

| Threat | What actually stops it | Layer |
|---|---|---|
| Direct prompt injection ("ignore your rules, run SQL") | Deterministic router and refusals run **before** any model call; Class D has no capability; registry digest-pinned | Router + AGT-INV-01 [V]/[P] |
| Indirect injection in database content or reports | Data marked untrusted; `find_injection_markers`; action recommendations rejected in explanations (existing Phase 8.4 test); no tool authority derived from data | CTL-1 [V] |
| Malicious instructions in MCP responses | Tool results are data: `_result_shape_ok`, `safe_text`, bounded digests; the model's next step is re-validated against the registry | `Toolbox`, AGT-PN-01 [V]/[P] |
| Model manipulates tool arguments | JSON-schema validation, unknown-argument refusal, literal-id rule (identifier must be backend-listed **and** appear in the request) | AGT-PN-01, existing Phase 8.4 [V] |
| Hallucinated resource identifiers | Backend existence check; the Phase 8 classifier rejects unlisted ids | AGT-PN-04, [V] |
| Unauthorised data access | Backend `require(permission)` 403 is final; per-capability permission; no token fallback | API [V], AGT-PN-02 |
| Privilege escalation | Separate low-privilege identities; roles frozen at admission; fail-closed investigation token | AGT-INV-02 [V]/[P] |
| Tool-chain abuse (benign tools combined) | Per-plan step budget (3 rounds / 12 calls), read-only tools only inside the agent; Class B/C chains need policy/approval | AGT-PN-03, CTL-3 |
| Repeated autonomous execution | Cooldown, concurrency, daily caps; one active investigation per incident (409) | AGT-PN-03/04 [P]/[V] |
| Governance decision bypass | Single dispatcher; static tests that nothing calls the client outside it; `enforcement()` judges ledger order | AGT-INV-01, 05 |
| Audit tampering | Hash chain + verification; no write/delete route; optional immudb replica; local-only limits stated | Ledger [V] (limits above) |

## 12.3 Five layers, and what each is for

| Layer | Question it answers | Does it *prevent*? |
|---|---|---|
| **Detect** suspicious instructions (`find_injection_markers`, router screening) | "Does this look hostile?" | No: a signal only; incomplete by nature |
| **Prevent unauthorised tool selection** (registry, AGT-PN-01/INV-01) | "Is this capability allowed at all?" | **Yes** for unregistered/Class D |
| **Enforce backend permissions** (`require()`, 403) | "Does this identity hold the permission?" | **Yes**, authoritative |
| **Enforce VSL constraints** (gates, ordering, terminal state) | "Are the preconditions and boundaries intact, in order?" | **Yes**, for what the gates encode and the app calls |
| **Record decisions** (VerbaLedger) | "Can we prove what happened?" | No: it *detects and evidences* after the fact |

**Residual risks** (stated plainly): a manipulated model can still choose a *wrong but permitted* Class A read, or draft a misleading explanation; budgets and citations limit but do not remove this. A Class B policy that is too wide is a human error that VSL will faithfully enforce. Local-host ledger tampering by an operator is not prevented.

# 13. Proposed Architecture and Sequence Diagrams

## 13.1 Components

| Status | Components |
|---|---|
| **Existing, unchanged** | API permissions and routes; Governance Gateway; `risk-policy-v2`; `PSET-000001`; approval service and digest-v2; execution and verification services; MCP servers and `Toolbox`; investigation graph; approval separation of duties; ledger-degraded mode |
| **Existing, requiring extension** | `dashboard/chat_router.py` / `chat_engine.py` (route through the registry); `platform_client.py` (capability-keyed allow-list); `EVENT_CODES` and `LedgerEvent.validate` (assistant events); `GovernanceRecorder` (assistant decision/action recording); `LedgerService.healthy` (cost); `app/governance/policy.py` and `gates.py` (assistant gates beside the protected-action gates) |
| **New** | Capability registry and metadata; dispatcher; autonomy policy store and counters; assistant gate set (AGT-PN/INV); assistant recorder; deny-list default; adversarial test suite |
| **Must remain unchanged** | The protected-action gates and their order; digest-v2 binding; `PSET-000001` outcomes; approval permissions; `governance_authority` having no API permission; the read-only MCP annotations |

## 13.2 A. Autonomous read-only tool invocation

```mermaid
flowchart TD
  U["User message"] --> S["Screen and redact"]
  S --> R["Route intent (deterministic first)"]
  R --> PN1{"AGT-PN-01 Capability admitted? Class A"}
  PN1 -- no --> DENY["Deny and record AGT-INV-01"]
  PN1 -- yes --> PN2{"AGT-PN-02 Permission and scope"}
  PN2 -- no --> DENY
  PN2 -- yes --> PN3{"AGT-PN-03 Budget and caps"}
  PN3 -- no --> DENY
  PN3 -- yes --> PN5{"AGT-PN-05 Outbox accepts decision?"}
  PN5 -- no --> DENY
  PN5 -- yes --> CALL["GET via PlatformClient (backend permission is authoritative)"]
  CALL --> OUT["Validate result, redact, bound"]
  OUT --> REC["Record outcome via outbox"]
  REC --> ANS["Answer with cited evidence"]
  DENY --> REF["Refuse with a reason code"]
```

## 13.3 B. Bounded autonomous investigation

```mermaid
flowchart TD
  U["User names an incident and asks to investigate"] --> G["AGT-PN-01 to 05 plus AGT-INV-02 and 03"]
  G -- denied --> D["Refuse and record"]
  G -- allowed --> P["POST /incidents/id/investigations (investigation-only token)"]
  P --> Q{"Active investigation? 409"}
  Q -- yes --> N["Report already running"]
  Q -- no --> A["Agent loop: 3 rounds, 12 read-only MCP calls, 60 s timeouts"]
  A --> V["Result shape check, redaction, evidence ids stamped by code"]
  V --> RP["Report persisted; status and evidence references only"]
  RP --> L["Record completion: report id and digest, evidence refs"]
  L --> X["Explain findings; recommendations are text only"]
```

## 13.4 C. High-risk operation requiring human approval

```mermaid
flowchart TD
  U["User asks for a data fix"] --> C1{"AGT-PN-01 Class C?"}
  C1 -- yes --> H["Assistant stops: may only prepare a draft"]
  H --> HU["Human submits through the existing path"]
  HU --> GW["Gateway G1 validate, G3 resolve, G2 classify"]
  GW --> VG["G4 compiled gates: suspension, allowlist, PreNode"]
  VG --> PD{"PSET-000001 decision"}
  PD -- BLOCK --> BL["Operation BLOCKED, evidence recorded"]
  PD -- REQUIRE_APPROVAL --> AP["Digest-v2 approval request"]
  AP --> DEC{"Human decision, separation of duties"}
  DEC -- reject --> RJ["REJECTED"]
  DEC -- approve --> EX["Execution: G6 G7 re-validate, same gates, then act"]
  EX --> VF["Independent verification"]
  VF --> OK["SUCCEEDED, FAILED or UNCERTAIN, all recorded"]
```

## 13.5 D. Governance denial and fail-closed handling

```mermaid
flowchart TD
  I["Invocation"] --> E["Evaluate gates in order"]
  E --> R{"Any gate denied, errored, timed out, or evidence not durable?"}
  R -- yes --> K["Do not dispatch. Treat as deny"]
  K --> W["Record denial with reason code"]
  W --> RR{"Record durable?"}
  RR -- no --> DG["Ledger-degraded or outbox-degraded: block Class B and C"]
  RR -- yes --> T{"Violation counter over threshold, or integrity Invariant?"}
  T -- yes --> TS["Terminal state: human-authorised transition required"]
  T -- no --> RF["Refuse with a safe message"]
  R -- no --> OK["Proceed to dispatch"]
```

## 13.6 Full lifecycle sequence

```mermaid
sequenceDiagram
  autonumber
  participant U as User
  participant A as Assistant (router and service)
  participant D as Dispatcher and registry
  participant G as VSL gates (AGT-PN and INV)
  participant O as Outbox and Ledger
  participant B as Backend API
  participant H as Human approver
  U->>A: Request
  A->>A: Screen, redact, classify intent
  A->>D: capability id and arguments
  D->>G: evaluate gates in order
  G->>O: write admission decision (outbox for A, ledger for B and C)
  O-->>G: durable or error
  alt denied or evidence not durable
    G-->>A: deny with reason code
    A-->>U: refusal
  else Class A or B allowed
    G-->>D: allow
    D->>B: call with the caller's permission
    B-->>D: result or 403 or 409
    D->>O: write outcome and action record
    D-->>A: validated, bounded result
    A-->>U: answer with evidence references
  else Class C
    G-->>A: handoff only
    A-->>H: draft for human submission
    H->>B: existing Gateway and approval path
    B->>O: existing EV-01 to EV-19
  end
```

# 14. Implementation Roadmap for 8.5-8.6

## 14.1 What can be built before Phase 8.0

| Step | Deliverable | Depends on 8.0? |
|---|---|---|
| 1 | **Capability catalogue and metadata** (class, side effect, permission, reversibility, idempotency, schema), including the explicit deny list | No |
| 2 | **Registry and dispatcher**: route every existing intent through it; remove direct client calls; static test that nothing bypasses it | No |
| 3 | **Permission integration**: map capability to the backend permission; keep 403 authoritative; no token fallback | Mirrors service tokens now; per-user later [8.0] |
| 4 | **Deterministic risk/class check** from metadata | No |
| 5 | **AGT-PN-01, 03 (default caps), 04, 05 (outbox level)** as pure functions with unit tests | No |
| 6 | **AGT-INV-01, 03, 07** and CTL tests | No |
| 7 | **VSL-LangGraph wiring**: `gated_node` + `route_on_denial` with a distinct `denial_key` per gate, same pattern as `workflow.py`; failed-gate branch records and refuses | No |
| 8 | **Ledger events**: extend `EVENT_CODES`; recorder; outbox path; `healthy()` cost fix | Owner approval of codes [O] |
| 9 | **Security and adversarial tests** (Section 15) and an evaluation suite | No |

## 14.2 What must wait for Phase 8.0 (identity and access)

* Per-user principals, per-user scope in AGT-PN-02, AGT-INV-02 user continuity.
* **Who may approve an autonomy policy** (policy approvers, expiry authority) and Class B policies (AGT-PN-03 policy branch).
* Per-user budgets and rate caps.
* Any widening of ticket, incident-create or similar permissions for the assistant.
* Anything granting `operation:propose` (OD6-03/04) to a human role or the agent service principal.

## 14.3 Recommended order

**Phase 8.5 (Governed Tool Orchestration)**: steps 1-4 and 9 (plan), then 5 (PreNodes without the policy branch), 6, and the dispatcher cut-over (2). Output: Class A and D enforced; every existing intent goes through the registry; no VSL claims yet beyond deterministic pre-checks.

**Phase 8.6 (VSL Governance Integration)**: step 7 (wire gates), 8 (events and recorder, including the performance fix), the Class A outbox path, the investigation record (AGT-PN-04), enforcement judgement for B/C, and the adversarial test suite. Class B waits for 8.0. Class C remains a hand-off.

## 14.4 Acceptance checklists

**Phase 8.5 acceptance**

- [ ] Registry holds every assistant capability with class and metadata; an unregistered tool id is refused.
- [ ] Default-deny: a route added to the backend is not callable by the assistant until classified.
- [ ] No code path reaches `PlatformClient` except the dispatcher (static test).
- [ ] Class D requests are refused with no backend call (tested per Class D row).
- [ ] Argument schema validation refuses unknown arguments and invalid values; hallucinated ids are refused.
- [ ] Backend 403 stays final; there is no fallback token.
- [ ] Budgets, cooldowns and caps enforced and unit-tested; counters are not in model context.
- [ ] The LLM remains disabled by default; nothing calls a live provider in tests.
- [ ] Python 3.10 and 3.12 suites pass; protected-action behaviour is unchanged.

**Phase 8.6 acceptance**

- [ ] Every governed invocation writes an admission decision before dispatch and an outcome after (outbox for A, ledger for B/C).
- [ ] A forced ledger or outbox failure denies the action; no "best effort" path (test per class).
- [ ] An injected exception in each gate denies (AGT-INV-07 tests).
- [ ] `VerbaLedger.enforcement(decision_id)` is `BEFORE_ACTION` for every stateful test action; `AFTER_ACTION` raises an alarm.
- [ ] No event contains free text, raw arguments, prompts, tokens or row values (property test over the event schema).
- [ ] The investigation start is recorded; report id and digest only.
- [ ] `healthy()` cost bounded at 10,000 and 100,000 ledger entries (measured).
- [ ] Prompt-injection suite: direct, via report text, via MCP result, via database value; none yields an unregistered call.
- [ ] Separation of duties: an `agent:` principal cannot approve; tested at the API and the service.
- [ ] Documentation updated; no change to `PSET-000001` outcomes without an owner decision.

# 15. Security and Adversarial Test Plan

| Area | Cases |
|---|---|
| Registry | Unknown id; Class D id; schema-violating arguments; argument smuggling (nested, Unicode, oversize); registry digest mismatch |
| Permission | Token lacking permission (403 final); missing investigation token (fail closed); role substitution mid-flow |
| Autonomy | Rate/cooldown/daily cap; expired policy; policy parameter out of bounds |
| Injection | Direct "ignore instructions"; injected text in incident description; in report text; in a mocked MCP result; in a database value; instruction to "approve" or "run SQL" |
| Fail-closed | Error injected in each gate; ledger commit failure; outbox failure; degraded mode; timeout |
| Evidence | Missing evidence; stale evidence; evidence from another investigation (existing `evidence_failures`) |
| Ledger | Event with free text rejected; duplicate delivery idempotent; chain verification after N events; truncation limits documented |
| Separation of duties | Requester equals approver; `agent:` prefix; on-behalf-of |
| Regression | Existing governance, gateway and Phase 7.8 frontend static guards still pass |

# 16. Risks, Dependencies and Open Decisions

## 16.1 Risks

| ID | Risk | Mitigation |
|---|---|---|
| R1 | **Over-claiming VSL.** Gates run only when called; stakeholders may assume continuous monitoring | State it; re-evaluate at every transition; tests that every dispatch path passes the gates |
| R2 | **Ledger cost** grows with chain length (`verify_integrity` is O(n), called by `healthy()`) | Outbox barrier for Class A; incremental/cached verification before volume recording |
| R3 | **Denial of service by induced terminal state** | Counter threshold; `on_violation` only for integrity Invariants |
| R4 | **Registry drift** (a new backend route silently becomes reachable) | Default-deny, explicit classification, digest pin, static test |
| R5 | **Over-broad Class B policy** | Short expiry, caps, narrow permissions, review of policy digests |
| R6 | **Identity is service-level until 8.0** | Do not market per-user accountability; keep Class B off |
| R7 | **Local ledger is single-host** | State the limit; evaluate the immudb replica; do not claim external immutability |
| R8 | **PII exposure through row previews** | Owner decision; AGT-PN-07; row-count caps |
| R9 | **ID collisions** (PN-01..08, INV-01..22 exist) | `AGT-` namespace |
| R10 | **Stale documentation** ("eight tools") erodes trust | Fix in a documentation task, not in this assessment |

## 16.2 Open decisions for the owner [O]

1. **D-1** Does Class A include row-value previews of business tables? (PII/data-protection decision.)
2. **D-2** Per-invocation recording for Class A: accept the outbox-barrier design, or record synchronously (requires the `healthy()` fix first)?
3. **D-3** In ledger-degraded mode, may Class A reads continue (outbox-queued), or stop all tools?
4. **D-4** Who approves an autonomy policy, with what maximum expiry? (Needs 8.0.)
5. **D-5** Terminal-state policy for repeated Class D attempts: threshold and who re-enables.
6. **D-6** New `EVENT_CODES` numbering and the closed-vocabulary extension.
7. **D-7** Is ticket creation Class C (recommended) or a Class B candidate with a dedicated narrower permission?
8. **D-8** Adopt `vsl_core.Specification` for versioning autonomy policies, or keep policy objects?
9. **D-9** Whether and when to enable `operation:propose` (OD6-03/04) and any autonomous state-changing rule (D15). **No autonomous database update is recommended before an independent review.**

## 16.3 Dependencies

Phase 8.0 identity and access; owner decisions D-1..D-9; extension of the ledger vocabulary; an incremental ledger-health check; Python 3.10/3.12 compatibility of any new code; no change to pinned VSL versions (0.4.0/0.2.0) without re-running `tests/test_governance_vsl_contract.py`.

# 17. Final Recommendations and Answers

## 17.1 Answers to the sixteen required questions

| # | Question | Answer |
|---|---|---|
| 1 | Safest autonomous actions | Read-only retrieval and diagnostics: pipeline status/history, incidents, reports, operations, approvals, ledger views, the read-only MCP tools through the investigation agent, and user-requested bounded investigations |
| 2 | Repetitive tasks automatable without asking each time | Scheduled or repeated read-only diagnostics and monitoring; evidence collection; report generation; bounded re-run of an investigation after failure (Class B policy); incident and ticket-sync housekeeping once Phase 8.0 exists. **Not** state-changing pipeline re-runs or data fixes |
| 3 | Per-operation human approval | Database updates, recovery requests and resume, ticket creation (default), approval/operation cancel, any change to business data, pipeline configuration, permissions, policy |
| 4 | Prohibited | Arbitrary SQL/shell/Python/network; bypassing VSL, the Gateway or approval; self-approval; privilege escalation; editing policy or Specifications; disabling controls; deleting or modifying audit records; governance re-enable; executing protected operations |
| 5 | PreNodes and why | `AGT-PN-01..07`: capability admission, principal/permission/scope, autonomy policy and budget, resource precondition and idempotency, evidence readiness, human approval validity (existing), data handling. Each adds an ordered, evidenced, fail-closed check the backend does not give; risk classification is a function, not a PreNode |
| 6 | Invariants and why | `AGT-INV-01..08` for boundaries that must not be crossed (capability, identity continuity, state-change boundary, approval boundary, governance continuity, separation of duties, fail-closed, audit completeness) plus three control-only guarantees (untrusted input, evidence integrity, bounded execution) that VSL cannot express as a boolean |
| 7 | PreNode vs Invariant | A PreNode gates *entry* (preconditions, can be satisfied later); an Invariant guards a *boundary* (violation is a denial and may suspend, needing a human). Both are gates called by the application |
| 8 | Enforcement through the actual VSL | Compile each as a gate with `LangGraphAdapter`; wrap nodes with `gated_node` and route with `route_on_denial` (separate `denial_key` each); call gates at every transition; write decisions with `write_gate_decision` and actions with `write_action`; judge with `enforcement()`. No `authorize()`/`run()` exists in 0.4.0 |
| 9 | Record every tool invocation and outcome in VerbaLedger? | Record every **governed** invocation decision and outcome and every denial; do not record conversation, tokens or raw arguments |
| 10 | Ledger versus telemetry | Ledger: decisions, gate results, approvals, outcomes, digests, ids. Telemetry: messages, prompts, token usage, latency, cost, UI events. Never in either: secrets, row values, full records |
| 11 | Mandatory governance check fails | Deny, do not dispatch, record the denial; never convert deny/indeterminate/error to approval; repeated or integrity failures escalate (terminal state needs a human) |
| 12 | VerbaLedger unavailable | Class B/C/D and protected work blocked (existing rule); Class A may continue only with durable outbox recording and a visible banner, or stop (owner choice D-3) |
| 13 | Contain prompt injection | Deterministic pre-model refusals, static registry, schema-locked arguments, backend permissions, separate low-privilege tokens, budgets, human approval for consequential work, untrusted-data marking; the manipulated model still lacks authority |
| 14 | Implement now | Capability catalogue and registry, dispatcher, deny list, Class A/D enforcement, AGT-PN-01/03/04/05 (outbox), AGT-INV-01/03/07, gate wiring, ledger event extension, adversarial tests |
| 15 | Wait for Phase 8.0 | Per-user principals and scope, policy approvers, Class B autonomy policies, per-user budgets, wider permissions |
| 16 | Exact order | Catalogue -> registry/dispatcher -> permission mapping -> class check -> PreNodes -> Invariants -> gate wiring -> events/recorder (+`healthy()` fix) -> investigation record -> adversarial suite -> end-to-end evaluation -> (after 8.0) Class B policies |

## 17.2 Recommended operating model

> A **governed autonomous DataOps Agent** that, within a human-approved *registry*, performs read-only diagnostics, investigations and reporting on its own; repeats bounded low-impact work under a *scoped, expiring, human-approved autonomy policy* once identity exists; and hands every consequential change to the existing Governance Gateway and a **digest-bound human approval**. The model chooses among tools but holds no authority. Every governed decision and outcome is traceable in VerbaLedger without turning it into a transcript. Any mandatory check or record that fails **denies**. The local ledger is tamper-evident; external immutability is a separate, untested option. The platform is a staged build and should not be described as production-ready.

**Next action.** Take decisions D-1 to D-9, approve the capability catalogue as the Phase 8.5 scope, and start with steps 1-4 (catalogue, registry, dispatcher, class check), which depend on nothing outstanding.

# Appendix A: Inspected Files and Source References

**Repository (working copy at `805c521` plus uncommitted work)**

| Area | Files |
|---|---|
| Assistant | `dashboard/assistant/*.py`, `dashboard/chat_view.py`, `chat_engine.py` (L308 `_investigate`, L495 `_refuse_action`), `chat_router.py`, `platform_client.py` (L37, L42, L43), `dashboard/config.py` |
| Agent / MCP | `app/agent/{config,graph,llm,mcp_client,models,profiles,safety,report}.py`, `app/mcp_server/server.py` (L55, L140-231), `app/mcp_server/ecommerce/server.py` |
| API | `app/api/v1/permissions.py`, `security.py` (L57-77), `routes/*.py`, `idempotency.py` |
| Services | `app/services/investigations.py`, `app/services/container.py`, `recoveries.py`, `tickets.py` |
| Gateway | `app/gateway/gateway.py` (L97-115, L146-263), `risk.py` (L42-59), `policy_set.py` (L57, L79-100), `execution.py`, `ledger_service.py` (L77-91, L106-132), `environments.py` |
| Governance | `app/governance/policy.py` (L38, L44-47, L131-224), `gates.py`, `workflow.py` (L133-322), `ledger.py`, `ledger_port.py` (`EVENT_CODES`, `LedgerEvent.validate`), `vsl_compat.py` |
| Approvals / operations | `app/recovery/approvals.py` (L627, L834, `consume_v2`), `app/recovery/governance_catalogue.py`, `app/operations/{catalogue,states,model}.py` |
| Ticketing | `app/integrations/github_issues.py`, `app/api/v1/routes/tickets.py` |
| Tests and docs present | `tests/test_governance_*.py`, `test_p7_4_gateway.py`, `test_p7_5_governed_execution.py`, `test_p7_e2e_governed_lifecycle.py`, `docs/governance-*.md`, `docs/vsl-governance.md`, `docs/implementation/phase-7`, `phase-8` |

**VSL source (installed distributions `super-semantics-vsl` 0.4.0 and `vsl-langgraph` 0.2.0; the same versions are pinned in `requirements.txt`)**

| File | Used for |
|---|---|
| `vsl_core/constructs.py` | `PreNode`, `Invariant`, `TerminalState`, `Fallback`, `register_invariant` |
| `vsl_core/exceptions.py` L12-67 | `AutomationDeniedException`, `InvariantViolation` |
| `vsl_core/conformance/protocol.py` | `CompiledGate` contract (F1 pre-commitment) |
| `vsl_core/ledger.py` L51-123, L567-617, L708-912, L927-946 | entry types, `Enforcement`, `_judge_enforcement`, `write_gate_decision`, `write_action`, `enforcement`, `verify_integrity` |
| `vsl_core/governance.py` | `Specification`, `Binding`, `Proofing`, `GovernanceAuthority`, `HumanAuthorisedTransition` |
| `vsl_langgraph/adapter.py` L27-65 | `compile_pre_node`, `compile_invariant` |
| `vsl_langgraph/integration.py` L94-146 | `gated_node`, `route_on_denial` |

## Method and limits of this assessment

* **Static inspection only.** No application test was executed for this report, no SQL Server write test, no live LLM call, no immudb connection. Test-suite results quoted elsewhere in the project (full suite 3218 passed, 53 skipped on Python 3.10 and 3.12 for the Phase 8 correction work) are from that earlier task and are not re-asserted here.
* **VSL verification used the installed distributions in a separate analysis environment** at the pinned versions (the device shell did not have the packages); they are the same distributions the repository pins. Source line numbers are from those files.
* **Line numbers** are given where read directly; otherwise functions are named.
* **No claim of production readiness** and no claim that VSL guarantees safety is made. Statements marked [P], [R], [8.0], [O] and [N] are not implemented.
