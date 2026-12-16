# VSL-Governed AI DataOps Agent

An AI-assisted DataOps platform in which AI **investigates and recommends, but never authorises or executes**. An agent gathers
evidence from read-only tools and writes a structured report. Any proposed fix then passes through **VSL governance**:
deterministic checks, a person's approval (or an explicit, opt-in low-risk policy), a single-use execution claim, independent
verification and a hash-chained audit ledger.

> **Status: reference implementation, not production-ready.**
> Phase 7 achieved **offline, test-double reference-implementation acceptance**. That is *not* production deployment
> acceptance: the production writer and verifier are disabled, real database writes are impossible by design, authentication is a
> development-only static-token scheme, and immudb is not integrated. See [Production-readiness limitations](#9-production-readiness-limitations).
> Phase 8.1-8.9 (optional LLM assistance, session context, hybrid intent routing, governed read-only tool use) is **implemented but off by default and only mock-tested**; persistent memory and any live-model evaluation are **not done**. See [Phase 8](#8-phase-8-ai-assisted-assistant-status). Governed tool use stays refused until the owner ratifies the audit event codes.

## Contents

1. [Overview](#1-overview)
2. [Current architecture](#2-current-architecture)
3. [Technology stack](#3-technology-stack)
4. [Governed lifecycle and VSL integration](#4-governed-lifecycle-and-vsl-integration)
5. [Development progress](#5-development-progress)
6. [Latest QA evidence](#6-latest-qa-evidence)
7. [The platform and the DataOps Assistant today](#7-the-platform-and-the-dataops-assistant-today)
8. [Phase 8 status and remaining roadmap](#8-phase-8-ai-assisted-assistant-status)
9. [Production-readiness limitations](#9-production-readiness-limitations)
10. [Installation and running](#10-installation-and-running)
11. [Configuration reference](#11-configuration-reference)
12. [API](#12-api)
13. [Testing](#13-testing)
14. [Security and safety summary](#14-security-and-safety-summary)
15. [Version history, contributing and license](#15-version-history-contributing-and-license)
16. [Troubleshooting](#16-troubleshooting)
17. [Documentation index](#17-documentation-index)

---

## 1. Overview

**Problem.** When an AI agent can investigate failures and start recovery, the hard part is not diagnosis. It is bounding what the
agent may do, proving who authorised it, preventing duplicate execution, and keeping an audit trail that distinguishes
"proposed", "approved", "attempted" and "verified".

**Approach.**

| Question | Answer |
|---|---|
| What does AI contribute? | **Analysis only.** The investigation agent plans read-only tool calls and drafts a report (observed facts, interpretation, hypotheses). The default mode is a deterministic offline heuristic, **not an LLM**. A live OpenAI mode exists in code but **has never been run**. |
| What does VSL contribute? | Compiled gates that run *before* a protected action: two invariants (action allow-list; no execution while automation is suspended) and one PreNode (verified report, cited evidence and a valid approval). |
| What is ordinary deterministic code? | Risk classification, approval binding and expiry, evidence policy and digest, target guard, idempotency claim, lifecycle and verdicts. Tested Python, not VSL. |
| Who defines policy? | The application developer. VSL provides the governance framework and enforcement mechanism; model output and confidence are never inputs to a decision. |

**Intended users.** Engineers and architects evaluating governed AI-agent patterns for DataOps (LangGraph orchestration, MCP tooling,
human-in-the-loop approval, VSL-governed execution, audit trails), and reviewers of that design.

**Scope.** The system runs against a **simulated** data platform (a SQL Server simulation database plus in-memory fakes). The
legacy recovery path acts only on an in-memory simulation or an allow-listed SQL Server database whose name ends in `_test`.
The Phase 7 Governance Gateway has no real writer; it is exercised with test doubles.

## 2. Current architecture

What is implemented today. Components marked *disabled* or *test double* are not connected to any real database write.

```mermaid
flowchart TB
  U["Operator"]
  subgraph UI["Streamlit"]
    PLAT["Platform app :8503 - seven sections"]
    CHAT["DataOps Assistant: chat_router + chat_engine, deterministic by default; optional LLM classification, off by default"]
    OPSD["Operations Dashboard :8501 and VerbaLedger Explorer :8502 (optional)"]
  end
  subgraph API["FastAPI /api/v1 - bearer-token auth, role permissions"]
    ROUTES["Routes: incidents, investigations, recoveries, approvals, operations, ledger, databases"]
    INVS["Investigation service"]
  end
  subgraph AGENT["Investigation agent (read-only)"]
    LG["LangGraph agent: offline heuristic by default"]
    MCP["MCP server, stdio, 11 read-only tools"]
  end
  OAI[["OpenAI adapter: live mode only, never run"]]
  subgraph GOV["Governance"]
    GWY["Governance Gateway: proposal, risk classifier v2, policy set, approvals"]
    GAS["GovernedActionService: VSL Core + vsl-langgraph gates"]
    EXE["Governed execution: single-use grant, claim, no retry"]
    VER["Independent verification"]
    REC["Legacy recovery runner: in-memory fake or allow-listed _test database"]
  end
  WR["Write adapter: DISABLED, test double only"]
  VR["Verifier: DISABLED, test double only"]
  SQL[("SQL Server simulation database")]
  OPS[("operations.sqlite3 and approvals.sqlite3")]
  LED[("VerbaLedger: local hash-chained JSONL + outbox. immudb not integrated")]
  U --> PLAT
  U --> OPSD
  PLAT --> CHAT
  CHAT -->|"read-only GET, one governed investigation start"| ROUTES
  PLAT --> ROUTES
  OPSD --> ROUTES
  ROUTES --> INVS
  INVS --> LG
  LG --> MCP
  MCP --> SQL
  LG -.-> OAI
  ROUTES --> OPS
  ROUTES --> GWY
  GWY --> GAS
  GAS --> EXE
  EXE --> WR
  EXE --> VER
  VER --> VR
  ROUTES --> REC
  REC --> GAS
  GAS --> LED
  EXE --> LED
  ROUTES -->|"read-only"| LED
```

Four stores on purpose: the SQL simulation database, the operations store, the approval store and the ledger. The chat has no
language model, no streaming, no persistent memory and no dynamic tool selection; the LLM-capable code lives only in the
investigation agent.

## 3. Technology stack

From `requirements.txt`, `requirements-dashboard.txt`, `pytest.ini`, `Dockerfile` and `.github/workflows/ci.yml`:

| Category | Technology | Purpose |
|---|---|---|
| Language | Python 3.10 and 3.12 (CI matrix) | Runtime |
| API | FastAPI 0.143.2, Uvicorn 0.54.0, Pydantic 2.14.1 | HTTP API, validation, settings |
| Orchestration | LangGraph 1.2.16 | Investigation graph and the governed-action workflow |
| Tool layer | `mcp` 2.3.0 (stdio) | Read-only diagnostic tools |
| AI model | `openai` 3.31.0, default model name `gpt-4o-mini` | Live investigation only; optional and unverified |
| Governance | `super-semantics-vsl==0.4.0` (`vsl_core`), `vsl-langgraph==0.2.0` | VSL constructs and gate compilation (exact pins; CI asserts them) |
| Persistence | SQLAlchemy 2.0.54 + pyodbc (SQL Server simulation); SQLite stores; JSONL ledger | State and audit |
| Dashboard | Streamlit 1.65.0, Plotly 7.1.0, pandas 2.3.3 | Platform app, Operations Dashboard, Explorer |
| Tests | pytest 9.1.1, httpx, Streamlit `AppTest` | Offline test suite |
| Packaging | GitHub Actions workflow, `Dockerfile`, `docker-compose.yml` | Foundations; never observed running |

## 4. Governed lifecycle and VSL integration

```mermaid
flowchart TD
  P["Proposal: not authorised, not attempted"] --> V{"Action valid and evidence policy ok?"}
  V -->|no| X1["Rejected: no approval request"]
  V -->|yes| RQ["Approval request: pending review"]
  RQ --> D{"Authorisation"}
  D -->|"person approves"| AU["Authorised: still not executed"]
  D -->|"person rejects"| X2["Rejected: terminal"]
  D -->|"low risk, policy opted in, first use"| AU
  D -->|"time passes"| EX["Expired: cannot be decided"]
  AU --> G{"VSL gates, ledger verifies, not suspended?"}
  G -->|"fail or error"| X3["Denied, fail closed, approval unspent"]
  G -->|pass| T{"Target, preconditions and evidence digest valid?"}
  T -->|no| X3
  T -->|yes| C{"Execution claim for the key"}
  C -->|"already open"| X4["Blocked duplicate"]
  C -->|won| E["Approval consumed, action executed"]
  E --> VF{"Independent verification"}
  VF -->|passed| S["Executed and verified"]
  VF -->|failed| F["Verification failed: escalation, compensation only proposed"]
  VF -->|unknown| U["UNCERTAIN: claim stays open until a person reconciles"]
```

The governance layer uses `vsl_core` constructs through the `vsl_langgraph` adapter. The workflow
(`app/governance/workflow.py`) is a LangGraph graph built with `gated_node` and `route_on_denial`; `execute_action` has a single
incoming conditional edge, from the PreNode gate, and runs only with an authorisation entry in the ledger. Any gate error ends as
`governance_error`.

| Primitive | Name in code | Purpose | Where |
|---|---|---|---|
| Invariant | `action_within_allowlist` | The action type is allow-listed | `app/governance/policy.py`, `gates.py` |
| Invariant | `no_execution_while_suspended` | Nothing runs while automation is suspended (read from the ledger, never from the caller) | `policy.py`, `workflow.py` |
| PreNode | `verified_report_and_approval` | Report verified, evidence policy holds, approval valid for exactly this action | `policy.py` |
| TerminalState | `automation_suspended` | Entered on an invariant violation; only a named human can clear it (not exposed over HTTP) | `policy.py`, `ledger.py` |
| Ledger | VerbaLedger (`GovernanceRecorder`) | Hash-chained JSONL of decisions and gate records; a failed verification denies execution | `app/governance/ledger.py` |

The PreNode encodes "all preconditions hold" as gamma 2.0 and failure as 0.0, marked `gamma_basis: "binary_preconditions"`: it is
binary, **not** a calibrated confidence. VSL does not itself provide idempotency, risk classification, approval or target
checks; those are controls built beside it. The gate catalogue (8 PreNode stages, 22 invariants, with status and test) is in
[docs/governance-catalogue.md](docs/governance-catalogue.md).

**Phase 7 Governance Gateway (database updates).** A typed `apply_database_update` passes through one Gateway: a closed proposal,
the environment registry, risk classifier v2, policy set PSET-000001, the same compiled VSL gates, a digest-v2 approval by
`recovery_admin`, revalidation at the time of use, a sealed single-use grant, a write adapter, independent read-only verification,
then ledger evidence through a transactional outbox with a ledger-degraded mode. **Real writes are impossible today:**
`WRITE_TARGET_ALLOWLIST` is empty (D12), and the production writer and verifier refuse to run until their identities are approved.
See [GOVERNED-LIFECYCLE-ARCHITECTURE.md](docs/implementation/phase-7/GOVERNED-LIFECYCLE-ARCHITECTURE.md).

**Worked examples** (synthetic data; evidence is the named offline test):

| Example | What happens | Evidence |
|---|---|---|
| Duplicated order records | Offline agent cites evidence and proposes an allow-listed action; HIGH risk, so a person is required; nothing runs until approved | `test_t03_high_risk_reprocess_needs_a_persisted_approval_and_runs_only_after_all_checks` |
| Prohibited or destructive action | `drop_table` or arbitrary SQL is rejected by validation and the allow-list invariant; instruction-like text in a reason field changes nothing | `test_t08_arbitrary_sql_unsupported_actions_and_malformed_model_output_are_rejected`, `test_t08_a_prompt_injection_in_the_reason_text_changes_nothing` |
| Human approval | Approval needs `approval:decide` plus the per-action approver permission; approving executes nothing; a spent approval cannot be replayed | `test_t11_roles_without_the_approval_permission_cannot_approve_or_reject`, `test_t21_human_approval_does_not_imply_that_anything_executed` |
| Concurrent duplicate request | A unique open claim per idempotency key lets exactly one resume execute; not exactly-once for external effects | `test_t14_concurrent_resumes_execute_the_operation_exactly_once` |

Narrated demo: `python -m pytest tests/test_governance_demo.py -s -q` ([docs/demo-guide.md](docs/demo-guide.md)).

## 5. Development progress

The project was built in two stages that use **different phase numbering**. Older documents in `docs/` (for example
`phase7-human-approval-recovery.md`, `phase8-api-persistence-ticketing.md`) use the first scheme; the Phase 7 materials below
use the second.

**Stage 1: the original agent (v0.1.0 to v0.3.0).** A simulated SQL Server operations environment and synthetic scenarios; read-only
diagnostic tools and an MCP server; a LangGraph investigation agent with an offline mode and a never-run OpenAI mode; VSL
governance (gates, evidence policy, risk policy, target guard); human approval and controlled recovery; a FastAPI `/api/v1` with SQLite
persistence and optional GitHub Issues ticketing; an Ecommerce data-quality track; the Operations Dashboard and VerbaLedger Explorer;
a V2 upgrade to `super-semantics-vsl` 0.4.0 and `vsl-langgraph` 0.2.0.

**Stage 2: the VSL-Governed DataOps Platform (design, then implementation).**

| Phase | Focus | State |
|---|---|---|
| 3 | [Agent architecture](docs/architecture/PHASE-3-AGENT-ARCHITECTURE.md) | Design |
| 4 | [MCP tool architecture](docs/architecture/PHASE-4-MCP-TOOL-ARCHITECTURE.md) | Design |
| 5 | Governance framework ([completion report](docs/architecture/governance/phase-5/PHASE-5-COMPLETION-REPORT.md)) | Design |
| 6 | Human approval and governed execution ([completion report](docs/architecture/governance/phase-6/PHASE-6-COMPLETION-REPORT.md)) | Design |
| 7 | Implementation (milestones below) | Offline acceptance, see below |

Phases 1 and 2 of this stage have no completion report in this repository, so they are not summarised here.

**Phase 7 milestones** (status from [PHASE-7-ASSESSMENT-AND-ROADMAP.md](docs/implementation/phase-7/PHASE-7-ASSESSMENT-AND-ROADMAP.md) and the [acceptance assessment](docs/implementation/phase-7/PHASE-7-ACCEPTANCE-ASSESSMENT.md)):

| # | Milestone | Offline result | Real (production) dependency |
|---|---|---|---|
| 7.1 | Approval security (digest v2, separation of duties, operation record) | Implemented and tested | n/a |
| 7.2 | Approval service and API | Implemented and tested | n/a |
| 7.3 | Operation lifecycle and reconciliation | Implemented and tested | n/a |
| 7.4 | Governance Gateway | Implemented and tested | Proposal authority (OD6-03/04) undecided |
| 7.5 | Governed execution | Tested with test doubles | **Blocked**: no real writer |
| 7.6 | Independent verification | Tested with test doubles | **Blocked**: no verifier identity |
| 7.7 | VerbaLedger integration (outbox, degraded mode) | Tested on the local hash chain | **Blocked**: immudb |
| 7.8 | Platform and conversational Assistant | Implemented and tested | n/a |
| 7.9 | End-to-end integration | Tested with test doubles | Timeout, late-commit recording and UNCERTAIN resolution open |
| 7.10 | Final acceptance | Offline reference acceptance assessed | **Production readiness: blocked** |

**Acceptance matrix.** Every acceptance area passed offline except *writer timeout and reconciliation* (**PARTIAL**) and *production
infrastructure readiness* (**BLOCKED**). Test doubles are not real database integrations, and the end-to-end tests are not
evidence of a real database write.

## 6. Latest QA evidence

Linux, VSL Core `super-semantics-vsl==0.4.0`, `vsl-langgraph==0.2.0`, `langgraph==1.2.16`; command
`python -m pytest -q -p no:cacheprovider tests -rs`. Source: the Phase 7 acceptance assessment.

| Run | Result |
|---|---|
| Full offline regression, Python 3.10 | **2,952 passed, 53 skipped**, 1 warning |
| Full offline regression, Python 3.12 | **2,952 passed, 53 skipped**, 1 warning |
| VSL conformance suite (`LangGraphAdapter`), 3.10 and 3.12 | CONFORMANT |

The single warning is an OpenTelemetry deprecation warning.

**The 53 skipped tests were not run and are not counted as passed:**

| Skipped | Count | Why |
|---|---|---|
| SQL Server integration tests | 44 | `RUN_SQLSERVER_TESTS` not set; destructive; need an approved disposable database |
| Tests needing a Git work tree | 8 | The archive used for the run was not a Git checkout |
| Live OpenAI request | 1 | Billable; needs explicit approval. **Live OpenAI behaviour has not been verified** |

**Historical, owner-reported (not the latest assessment):** an earlier Windows run reported **2,935 passed, 46 skipped** (44 SQL Server,
1 symlink, 1 OpenAI), and the ledger concurrency tests passed on Windows with Python 3.10.11. These were not reproduced in the latest
Linux assessment. Not run in the acceptance work: the Docker build, `pip check` and CI.

**Writer-timeout limitation (finding).** The governed executor waits `execution_budget_seconds` on a writer future, but a timeout
**does not cancel the underlying writer thread**. The operation becomes `UNCERTAIN`, yet a **late commit may still occur**, and the late
completion is **not currently recorded** in the ledger or the operation record. The target stays blocked until a person resolves it, and
there is no HTTP route or UI to do so. Before any real writer is enabled, the project needs server-side cancellation or fencing,
recording and reconciliation of late completion, an authorised human workflow to resolve UNCERTAIN operations, and a wall-clock limit on
the verifier. This is safe today only because the real writer is disabled.

## 7. The platform and the DataOps Assistant today

**VSL Governed DataOps Platform** (`dashboard/platform_app.py`, port 8503) is a single Streamlit application with seven sections:
Overview, DataOps Assistant, Operations Monitor, Approvals, Governed Actions & Audit (Action Monitor and VerbaLedger Explorer),
Environments and Settings, in a light and dark theme. It reads the authenticated API only. The only state it can change is an
approval decision or withdrawal (relayed with the approver's own token) and the start of the existing read-only investigation agent.
Details: [MILESTONE-7.8-FRONTEND.md](docs/implementation/phase-7/MILESTONE-7.8-FRONTEND.md),
[MILESTONE-7.8-CONVERSATIONAL-ASSISTANT.md](docs/implementation/phase-7/MILESTONE-7.8-CONVERSATIONAL-ASSISTANT.md).

**Implemented chat features:** user and assistant message bubbles; suggested prompts; new conversations with session-level history;
structured response cards; visibility of the backend calls behind each answer; a progress panel during a request; refusal of SQL,
approve, execute and shell requests; and the governed investigation start with polling.

**The chat is deterministic by default; optional LLM assistance (Phase 8) is off unless enabled.** `dashboard/chat_router.py` is a regex and keyword intent router over a fixed table
of read-only API calls, and `dashboard/chat_engine.py` builds the answer from what the backend returns. With the model off it uses no language model. It keeps only session-scoped follow-up context ("the second one"), no persistent memory (history lives in `st.session_state` and ends with the browser session), no streaming and
no dynamic MCP tool orchestration. It never runs SQL and never approves, proposes, executes or verifies anything.

**The LangGraph investigation agent is separate.** `app/agent/` is a bounded plan, execute, evaluate, report loop (3 rounds, 12 tool
calls by default) over 11 approved read-only MCP tools, with input redaction, prompt-injection markers and a report builder that
separates observed findings from hypotheses and caps confidence. It runs offline by default (`INVESTIGATION_MODE=offline`); its
OpenAI adapter exists but has never been run against the live service. The chat can start this agent through
the API; the chat itself does not call a model.

**Permissions.** The chat uses a read-only viewer token for GET requests. Starting an investigation uses a separate
`PLATFORM_INVESTIGATE_TOKEN` whose role (`investigation_runner`) holds only `investigation:run`; with no such token the assistant
fails closed. `operation:propose` is held by no role.

## 8. Phase 8 AI-assisted assistant status

**Implemented (8.1-8.4), model off by default:** an optional language model can classify messages the deterministic router cannot
understand into the *existing* intent catalogue and, if enabled separately, explain data already returned with numbered-evidence
citations. Conversation context is session-scoped, bounded, redacted, expiring and clearable. SQL, commands, URLs and change requests
are refused before any model call; the model has no tools and no write path. Budgets (requests, tokens, optional cost) are hard stops,
and every failure falls back to the deterministic assistant. Enable with `ASSISTANT_LLM_ENABLED=true` and `ASSISTANT_LLM_API_KEY`
(see `.env.example`). **Evidence:** 87 new offline tests; the full suite passes on Python 3.10 and 3.12 with no network. **Not done:**
no live provider call has been made; the intent evaluation uses an offline stand-in model; persistent memory is blocked on per-user
identity. Details: [Phase 8 documents](docs/implementation/phase-8/PHASE-8-IMPLEMENTATION-AND-ACCEPTANCE-REPORT.md).

**Implemented (8.0 and 8.5-8.9), tool use inactive until ratified:** the assistant can call only capabilities in a pinned registry (18 read-only or
bounded Class A capabilities); Class B actions are registered but disabled, Class C (needs a person) is a hand-off, and Class D (SQL, shell, code,
approvals, policy or ledger changes) is never available. Every call is admitted by backend VSL gates and recorded in the audit outbox before it
runs, and the chat shows each governance decision. The audit event codes EV-A01..EV-A06 are provisional: until the owner ratifies them and sets
, assistant tool calls are refused. A provider-independent principal abstraction exists, but no identity provider
is chosen, so per-user memory and Class B autonomy stay off. **Evidence:** 222 further offline tests; the full suite passes on Python 3.10 and
3.12 (3440 passed, 53 skipped). **Not done:** live model validation, production identity, immudb verification, production readiness.
Details: [Phase 8.5-8.6 implementation](docs/implementation/phase-8/PHASE-8.5-8.6-IMPLEMENTATION.md) and
[Phase 8 final acceptance report](docs/implementation/phase-8/PHASE-8-FINAL-ACCEPTANCE-REPORT.md).

**Original discovery findings (Phase 8.1), with current state:**

| Finding | State |
|---|---|
| Existing AI investigation agent and OpenAI adapter (`ChatModel`, strict JSON output) | Exists; live path never run |
| LLM integration in the chat engine | Implemented, off by default, mock-tested only |
| Assistant API and a chat tool-calling layer | Implemented (governed, inactive until the owner ratifies the audit codes) |
| Persistent, user-scoped conversation storage | Missing (session-only context built; persistence refused until identity exists) |
| Per-user identity propagation (the dashboard shares one viewer token) | Missing |
| LLM cost, token and rate controls | Implemented for the assistant (per-session and per-process budgets) |
| A controlled, declarative read-only tool registry | Implemented (pinned digest, default-deny) |
| Prompt-injection and AI-safety testing; live-model evaluation | Offline tests done; live evaluation not done |

**Boundary that Phase 8 must keep:** the LLM can understand, investigate, explain and recommend; it cannot independently authorise or
execute sensitive operations. Protected actions stay behind the backend, Gateway and VSL. VSL is not replaced by model reasoning or
prompts, and prompt injection can be contained by structure but not eliminated.

**Proposed milestones (planning only):**

| # | Milestone | Status |
|---|---|---|
| 8.0 | Identity and access foundation | Proposed |
| 8.1 | Product requirements and architecture | In planning (discovery done) |
| 8.2 | LLM integration | Proposed |
| 8.3 | Conversational context and memory | Proposed |
| 8.4 | Intelligent intent understanding | Proposed |
| 8.5-8.6 | Governed tool orchestration and VSL integration | Proposed |
| 8.7 | Chat-first UI | Proposed |
| 8.8 | AI security and safety | Proposed |
| 8.9 | Evaluation and end-to-end testing | Proposed |
| 8.10 | Final acceptance | Proposed |

## 9. Production-readiness limitations

Outstanding before any production use (none is claimed complete):

| Requirement | Detail |
|---|---|
| Real writer identity and SQL permissions | Writer identity, exact SQL grants and infrastructure approval (F1-F3) |
| Independent verifier identity | Read-only verifier identity and implementation (F4) |
| Approved non-production target | D12 target and `WRITE_TARGET_ALLOWLIST` (empty by design) |
| Proposal-authority decisions | OD6-03 / OD6-04: who may hold `operation:propose` |
| Migration 5 acknowledgement | Owner acknowledgement and backup before running against real data |
| Gateway worker deployment | `python -m app.gateway.cli run-approved` is a manual pass; no scheduler is configured |
| Production authentication | Only `dev_static` and `disabled`; `dev_static` is refused when `APP_ENV=production` |
| immudb integration | **Not integrated or verified.** `LEDGER_BACKEND=immudb` is an untested optional path; the ledger gives local hash-chain integrity only, not external immutability |
| Writer cancellation and UNCERTAIN resolution | See [the writer-timeout limitation](#6-latest-qa-evidence) |
| Verification timeout limits | No wall-clock limit on `verifier.check`; retries are counted, not timed |

Further limits: the simulator is the only data platform; no TLS, multi-replica support or cross-replica rate limiting; `/sim/*` is
unauthenticated; evidence `collected_at` is locally stamped and unsigned; no compliance certification is claimed. Release status of
older claims: [docs/release-readiness.md](docs/release-readiness.md).

## 10. Installation and running

Everything below uses only this repository and your own SQL Server. No account, server or data of the original author is needed.

**Prerequisites:** Windows 10/11 PowerShell (Linux/macOS also work for the offline tests), Git, 64-bit Python 3.10 or 3.12, access to
GitHub and PyPI. For the SQL Server simulator: SQL Server (Express is fine) and the Microsoft ODBC Driver 17/18
([docs/windows-setup.md](docs/windows-setup.md)). The automated tests need neither SQL Server nor an OpenAI key.

```powershell
git clone https://github.com/raheshcse/AI-DataOps-Agent.git
cd AI-DataOps-Agent
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r requirements-dashboard.txt
Copy-Item .env.example .env        # first time only; edit with notepad .env
```

On Linux/macOS use `python3 -m venv .venv` and `source .venv/bin/activate`. `.env` is git-ignored: **never commit `.env`, keys,
passwords, tokens or real operational data.** If activation is blocked: `Set-ExecutionPolicy -Scope Process RemoteSigned`.

**Database setup** (set `DB_SERVER` in `.env` first; Windows Authentication is the default, for SQL authentication set `DB_AUTH_MODE=sql`,
`DB_USER`, `DB_PASSWORD`; `DB_TRUST_SERVER_CERTIFICATE=true` only for a local self-signed instance):

```powershell
python -m scripts.check_prereqs
python -m scripts.db_setup            # read-only plan
python -m scripts.db_setup --apply    # creates only what is missing; never drops or overwrites
```

`db_setup` seeds the deterministic simulator and a small synthetic Ecommerce sample ([docs/database-setup.md](docs/database-setup.md),
[docs/ecommerce-data.md](docs/ecommerce-data.md)). The Ecommerce source is shown only to the restricted `dq_reader` Windows account;
generate its grants with `python -m scripts.db_grants --machine YOUR_MACHINE_NAME` and run them yourself as an administrator
([docs/database-permissions.md](docs/database-permissions.md)).

| Environment | Database | Purpose |
|---|---|---|
| Local development | `dataops_sim` | what the API and dashboards read |
| Test | `dataops_sim_test` | disposable; opt-in integration tests |
| Demo | `dataops_demo_test` | recovery demos, only if you add it to `RECOVERY_TARGET_ALLOWLIST` yourself |
| Ecommerce demo | `dataops_ecommerce_demo` | read-only diagnostics, `dq_reader` only |

**Run the platform (one terminal, recommended):**

```powershell
.\.venv\Scripts\python.exe -m scripts.dev_stack --platform-only --open --show-approver-token
```

The launcher starts the API on `http://127.0.0.1:8000` and the platform on `http://127.0.0.1:8503`, generates and wires the
development credentials, verifies the stack, and prints the approver token you type into an approval confirmation. `Ctrl+C` stops what
it started. Drop `--platform-only` to also start the Operations Dashboard (8501) and the VerbaLedger Explorer (8502); use `--check-only`
to verify a running stack. API docs: <http://127.0.0.1:8000/docs>.

To run the API alone: `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`. To run the pieces yourself, start the API with
`APPROVAL_AUTH_MODE=dev_static`, then:

```powershell
$env:DASHBOARD_API_BASE_URL = "http://127.0.0.1:8000/api/v1"
$env:PLATFORM_API_TOKEN = "<a token whose role has incident:read, operation:read, approval:list, ledger:read>"
$env:PLATFORM_INVESTIGATE_TOKEN = "<an investigation_runner token; optional - without it the assistant cannot start investigations>"
.\.venv\Scripts\streamlit.exe run dashboard\platform_app.py --server.port 8503 --server.address 127.0.0.1
```

`INVESTIGATION_MODE` defaults to `offline`, so investigations need no key. **Recovery is intentionally unavailable (HTTP 503
`recovery_unavailable`) while `DB_NAME=dataops_sim`**; enabling it needs a separate allow-listed `_test` database
([docs/installation-and-configuration.md](docs/installation-and-configuration.md#enabling-recovery-safely)).

**Production note.** There is no JavaScript bundle; the interface is served by Streamlit. A production run would need real
authentication (`APP_ENV=production` refuses `dev_static`), explicit store paths and a reverse proxy. The project is not
production-ready.

## 11. Configuration reference

Source: `app/config.py`, `app/services/container.py`, `app/recovery/auth.py`, `app/gateway/environments.py`, `.env.example`.

| Variable | Purpose | Default | Notes |
|---|---|---|---|
| `APP_ENV` | `development`, `test`, `production` | `development` | `production` enables fail-closed start-up validation and refuses `dev_static` |
| `INVESTIGATION_MODE` | `offline` heuristic or `live` model | `offline` | `live` is billable, sends incident text and tool output to the provider, and has never been run |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | Live model credentials and name | none, `gpt-4o-mini` | Secret; local `.env` only |
| `DB_SERVER`, `DB_NAME`, `DB_AUTH_MODE`, `DB_DRIVER` | SQL Server simulation connection | `localhost`, `dataops_sim`, `windows`, ODBC Driver 18 | `DB_NAME` selects the recovery guard outcome |
| `DB_USER`, `DB_PASSWORD` | SQL authentication | none | Secrets; `sql` mode only |
| `DB_ENCRYPT`, `DB_TRUST_SERVER_CERTIFICATE`, `DB_LOGIN_TIMEOUT_SECONDS` | Connection options | `true`, `false`, `5` | Trust-certificate `true` only for local development |
| `RECOVERY_TARGET_ALLOWLIST` | SQL databases the legacy recovery path may write to | empty | Entries must also end `_test` |
| `RECOVERY_AUTO_AUTHORIZE_LOW_RISK` | Opt-in policy authorisation of one low-risk retry | `false` | Never covers HIGH or UNKNOWN |
| `WRITE_TARGET_ALLOWLIST` | Gateway database-update targets (D12) | empty | Keep empty: real writes are disabled by design |
| `LEDGER_BACKEND` | `jsonl`, or `immudb` (same file plus replication) | `jsonl` | `immudb` is unverified here; needs `immudb-py` and `IMMUDB_*` variables |
| `APPROVAL_AUTH_MODE` | `disabled` or `dev_static` | `disabled` | `disabled`: nobody can approve |
| `APPROVAL_DEV_CREDENTIALS`, `APPROVAL_SIGNING_KEY` | Dev credential digests; approval seal | unset | Generated by `dev_stack`; secrets |
| `DATABASE_URL`, `APPROVAL_STORE_PATH`, `GOVERNANCE_LEDGER_PATH` | Operations store, approval store, ledger | `data/...` | Required explicitly in production |
| `DASHBOARD_API_BASE_URL`, `PLATFORM_API_TOKEN`, `PLATFORM_INVESTIGATE_TOKEN` | Platform app connection | unset | `PLATFORM_INVESTIGATE_TOKEN` has no fallback |
| `GITHUB_TOKEN`, `GITHUB_OWNER`, `GITHUB_REPO` | Optional ticketing | none | Secret token |
| `RUN_SQLSERVER_TESTS`, `TEST_DB_NAME`, `SQLSERVER_TESTS_CONFIRM_WIPE` | SQL Server integration tests | unset | **Destructive**: the fixture wipes and reseeds its target |

Full table: [docs/installation-and-configuration.md](docs/installation-and-configuration.md).

## 12. API

Interactive documentation is at `/docs`; the route list is in [docs/api-reference.md](docs/api-reference.md). All `/api/v1` routes
except `health` and `ready` need `Authorization: Bearer <token>`; errors share one shape,
`{"error": {"code", "message", "request_id", "details"?}}`.

| Area | Routes |
|---|---|
| Health | `GET /health`, `/ready`, `/api/v1/health`, `/api/v1/ready` |
| Incidents | `POST/GET /api/v1/incidents`, `GET /incidents/{id}`, `/status`; simulator list, pipelines, runs and import under `/api/v1/simulator/...` |
| Investigations | `POST/GET /api/v1/incidents/{id}/investigations` (202; `investigation:run`), `GET /investigations/{id}`, `GET /incidents/{id}/report` |
| Recovery | `POST/GET /api/v1/incidents/{id}/recoveries`, `GET /recoveries`, `/recoveries/{id}`, `/recoveries/{id}/governance`, `POST /recoveries/{id}/resume` |
| Approvals | `GET /api/v1/approvals`, `GET /approvals/{id}`, `POST /approvals/{id}/decision`, `POST /approvals/{id}/cancel`, `GET /api/v1/reviews...` |
| Operations (Gateway) | `GET /api/v1/operations`, `/operations/{id}`, `/{id}/approval`, `/{id}/evidence`, `POST /operations/{id}/cancel`; `POST /operations` needs `operation:propose`, which **no role holds** |
| Ledger (read-only) | `GET /api/v1/ledger/summary`, `/events`, `/trace`, `/integrity`, `/audit`, `/governance-status` |
| Databases and other | `GET /api/v1/databases...` (read-only metadata), `/dashboard/summary`, tickets, `/demo/*`, unauthenticated read-only `/sim/*` |

Roles in `app/api/v1/permissions.py`: `api_reader`, `viewer`, `investigator`, `operator`, `recovery_approver`, `recovery_admin`,
`governance_authority` (no HTTP permissions) and `investigation_runner` (`investigation:run` only).

## 13. Testing

```powershell
python -m pytest -q -p no:cacheprovider -rs     # whole offline suite: no SQL Server, no OpenAI key, no network
python -m pytest -q tests/test_p7_8_frontend.py # the platform interface only
python -m scripts.generate_governance_docs      # after changing the catalogue, lifecycle or acceptance map
```

Latest results are in [section 6](#6-latest-qa-evidence). SQL Server integration tests (`pytest -m integration`) and the live-model test are
skipped by default; **a skip is not a pass**. The integration suite is destructive and requires
`SQLSERVER_TESTS_CONFIRM_WIPE=<exact disposable database name>`; it refuses `dataops_sim` and `dataops_demo_test`. Do not run it, or the live
OpenAI test, without approval. See [docs/testing-and-verification.md](docs/testing-and-verification.md).

| Area | Representative tests |
|---|---|
| Governance acceptance (T-01..T-22) | `tests/test_governance_acceptance.py` |
| VSL contract and ordering | `test_governance_vsl_contract.py`, `test_governance_gate_ordering.py`, `test_governance_static.py` |
| Gateway, execution, verification, ledger | `test_p7_4_gateway.py`, `test_p7_5_governed_execution.py`, `test_p7_6_independent_verification.py`, `test_p7_7_verbaledger.py` |
| Platform and assistant | `test_p7_8_frontend.py`, `test_p7_8_chat.py`, `test_p7_8_investigation_token.py` |
| End to end and acceptance | `test_p7_e2e_governed_lifecycle.py`, `test_p7_9_*` |

**What the tests establish:** behaviour of the code against in-memory fakes and test doubles. **What they do not establish:**
behaviour on a real SQL Server, a real writer or verifier, live model output quality, real ticketing, container builds, CI execution or
multi-process concurrency in practice.

## 14. Security and safety summary

| Safeguard | Status |
|---|---|
| Secrets | `.env`, `.dev/`, `data/`, `logs/` git-ignored; dev tokens stored as SHA-256 digests; logs redact common secret fields |
| Read-only agent tools | Application-level allow-list (`APPROVED_TOOLS`) and a server read-only mark; the database login itself is not necessarily read-only |
| Authorisation | Backend-enforced permissions; per-action approver permission; model output cannot authorise |
| Targets | `_test` suffix, allow-list, `DB_NAME()` verification; `dataops_sim` never a target; Gateway allow-list empty |
| Idempotency | Unique open claim per operation key; single-use grant; not exactly-once for external effects |
| AI output | Reports validated in code; findings must cite known evidence; hypotheses are labelled and never promoted to confirmed causes |
| Uncertain outcomes | Reported as `UNCERTAIN`, never as success; require a person |
| Prompt injection | Retrieved text is treated as data, flagged and bounded; the model has no write path. This reduces risk and **does not eliminate it** |

## 15. Version history, contributing and license

| Version | Summary |
|---|---|
| 0.1.0 | The original agent ([rahesh-supersemantics/VSL-Governed-AI-DataOps-Agent](https://github.com/rahesh-supersemantics/VSL-Governed-AI-DataOps-Agent) at `3d073e9`) |
| 0.2.0 | Standard vsl-core gate-decision records and `LEDGER_BACKEND`; no change to what the agent may do ([CHANGELOG.md](CHANGELOG.md)) |
| 0.3.0 | Upgrade to `super-semantics-vsl` 0.4.0 and `vsl-langgraph` 0.2.0 ([CHANGELOG_V2.md](CHANGELOG_V2.md), [V2 report](docs/V2_IMPLEMENTATION_REPORT.md)) |
| Phase 7 | Governance Gateway, governed execution, verification, VerbaLedger outbox, platform interface (offline acceptance) |

Licensed under the MIT License; see [LICENSE](LICENSE). There is no `CONTRIBUTING` file. Suggested workflow: create a branch, keep changes
focused, run `python -m pytest -q`, regenerate governance docs if the catalogue changes, and never weaken a safety guard, allow-list or
assertion to make a test pass.

## 16. Troubleshooting

* `Login failed`: wrong authentication or no permission. `certificate verify failed` / `SSL Provider`: self-signed certificate (set
  `DB_TRUST_SERVER_CERTIFICATE=true` only for a local server). `Data source name not found`: ODBC driver name does not match `DB_DRIVER`.
  `server was not found`: wrong `DB_SERVER` or a stopped service.
* `401` in a dashboard: start with `scripts.dev_stack`, not separate `streamlit run` windows.
* `503 recovery_unavailable`: expected with `DB_NAME=dataops_sim`.
* Port busy: `Get-NetTCPConnection -LocalPort 8000 -State Listen | Select OwningProcess`, or pass `--api-port 8010`.

More: [docs/troubleshooting.md](docs/troubleshooting.md).

## 17. Documentation index

**Phase 9 (Ecommerce read-only diagnostics):** [Service and Windows installation](docs/ecommerce-service.md) · [Owner actions](docs/phase9-owner-actions.md) · [Consolidated acceptance: 15 items, verified vs unverified](docs/phase9-acceptance.md) · [Registry proposal](docs/phase9-registry-proposal.md) · [Performance](docs/phase9-performance.md). Status: offline-tested only; no live (Windows or SQL Server) verification and no production-readiness claim.

**Start here:** [Architecture](docs/architecture.md) · [Installation and configuration](docs/installation-and-configuration.md) ·
[API reference](docs/api-reference.md) · [Testing and verification](docs/testing-and-verification.md) ·
[Release readiness](docs/release-readiness.md) · [Troubleshooting](docs/troubleshooting.md) · [Windows setup](docs/windows-setup.md)

**Phase 8 (AI-assisted assistant):** [Final acceptance report](docs/implementation/phase-8/PHASE-8-FINAL-ACCEPTANCE-REPORT.md) · [8.5-8.6 implementation](docs/implementation/phase-8/PHASE-8.5-8.6-IMPLEMENTATION.md) · [Acceptance report](docs/implementation/phase-8/PHASE-8-IMPLEMENTATION-AND-ACCEPTANCE-REPORT.md) · [Requirements](docs/implementation/phase-8/PHASE-8.1-PRODUCT-REQUIREMENTS.md) · [Architecture](docs/implementation/phase-8/PHASE-8.1-SYSTEM-ARCHITECTURE.md) · [Decisions](docs/implementation/phase-8/PHASE-8-ARCHITECTURE-DECISIONS.md) · [Security](docs/implementation/phase-8/PHASE-8-SECURITY-AND-THREAT-MODEL.md)

**Phase 7 (implementation):** [Assessment and roadmap](docs/implementation/phase-7/PHASE-7-ASSESSMENT-AND-ROADMAP.md) ·
[Acceptance assessment](docs/implementation/phase-7/PHASE-7-ACCEPTANCE-ASSESSMENT.md) ·
[Governed lifecycle](docs/implementation/phase-7/GOVERNED-LIFECYCLE-ARCHITECTURE.md) ·
[7.8 interface](docs/implementation/phase-7/MILESTONE-7.8-FRONTEND.md) ·
[7.8 assistant](docs/implementation/phase-7/MILESTONE-7.8-CONVERSATIONAL-ASSISTANT.md) ·
[7.4-7.7 report](docs/implementation/phase-7/MILESTONE-7.4-7.7-COMPLETION-REPORT.md) ·
[Readiness (7.0)](docs/architecture/implementation/phase-7/PHASE-7-IMPLEMENTATION-READINESS.md)

**Design (Phases 3-6):** [Agent architecture](docs/architecture/PHASE-3-AGENT-ARCHITECTURE.md) ·
[MCP tool architecture](docs/architecture/PHASE-4-MCP-TOOL-ARCHITECTURE.md) ·
[Phase 5 governance](docs/architecture/governance/phase-5/PHASE-5-COMPLETION-REPORT.md) ·
[Phase 6 approval and execution](docs/architecture/governance/phase-6/PHASE-6-COMPLETION-REPORT.md)

**Governance:** [Governance and safety](docs/governance-and-safety.md) · [Governance catalogue](docs/governance-catalogue.md) ·
[Evidence policy](docs/governance-evidence-policy.md) · [Acceptance tests](docs/governance-acceptance-tests.md) ·
[VSL governance notes](docs/vsl-governance.md) · [Demo guide](docs/demo-guide.md)

**Original build notes (earlier phase numbering):** [Agent](docs/agent.md) · [MCP server](docs/mcp-server.md) ·
[Human approval and recovery](docs/phase7-human-approval-recovery.md) · [API and persistence](docs/phase8-api-persistence-ticketing.md) ·
[Validation and cloud foundations](docs/phase9-end-to-end-validation-cloud-infrastructure.md) ·
[Dashboard and Explorer](docs/phase10-operations-dashboard-verbaledger-mcp.md) · [Database Explorer](docs/database-explorer.md)
