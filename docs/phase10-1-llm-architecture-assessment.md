# Phase 10.1: LLM integration, architecture assessment and design (OFFLINE; no implementation)

Date: 2026-12-13. Status of this document: assessment and design only. No LLM code, dependency, key, provider call or configuration was added.

## 1. Phase 9 completion gate: NOT ACCEPTED
Documentation that says a step is done is not evidence that a live test passed. Evidence available today:

| # | Gate level | Evidence | Verdict |
|---|---|---|---|
| 1 | Offline implementation complete | code, scripts and docs for 9.3 to 9.10 exist | **Yes** |
| 2 | Offline tests passing | 4015 passed, 87 skipped, 0 failed on Python 3.10 and 3.12 (docs/testing-and-verification.md); skips are not passes | **Yes** |
| 3 | Windows security verified | the ACL script and checker exist; nothing has been applied or run by engineering; owner-reported ACL state is not re-verified | **No** |
| 4 | Rotated PKI verified | certificates exist and pins were computed from the public files; public-certificate ACLs and absence of broad groups on private keys not verified | **No** |
| 5 | Service operational | service has never been started | **No** |
| 6 | Live SQL identity and permissions | owner-reported only; no live query result recorded | **No** |
| 7 | Eight tools tested live | none run | **No** |
| 8 | Governance and end-to-end acceptance | production registry has no Ecommerce capability (digest `sha256:1bd91bfd…ff822` unchanged); proposed digest `sha256:d1a26606…74f2` not applied; EV-A01..EV-A06 unratified | **No** (owner-blocked) |

Consequence, per the gate: Phase 10 is **not activated**; no live LLM integration, no API key, no paid-provider call; nothing is implemented that could bypass or disturb Phase 9
acceptance. Outstanding blockers are exactly the open items in docs/phase9-acceptance.md (ACL apply and checks, service install and start, SQL queries, registry decision,
event-code ratification, live tool and workflow runs).

## 2. What already exists (inspected; reuse, do not duplicate)
* `app/agent/llm.py`: `ChatModel`, a one-method async protocol (task, system prompt, JSON payload -> JSON object), `OpenAIChatModel` (key checked before any client is built; provider errors mapped to fixed key-free `LLMError` kinds: auth, rate_limit, timeout, connection, bad_request, server, refused, empty, malformed, internal), and `app/agent/offline.py` `OfflineHeuristicModel` (deterministic, no network, not a language model). Tasks: plan, report, smoke, classify, explain.
* `app/agent/config.py`, `.env.example`: `OPENAI_API_KEY`, `OPENAI_MODEL`, `AGENT_LLM_TIMEOUT_SECONDS`, `AGENT_LLM_MAX_RETRIES`, budgets; and a documented but separate `ASSISTANT_LLM_ENABLED` / `ASSISTANT_LLM_API_KEY` / `ASSISTANT_LLM_PROVIDER=openai` setting group (default off). Provider choice so far is OpenAI; the dependency `openai` is pinned in requirements.txt. I found no recorded owner approval of a paid provider for production.
* `app/agent/graph.py`, `runner.py`, `profiles.py`, `mcp_client.py`, `app/services/investigations.py`: the older LLM planner/executor loop. Its Ecommerce profile drives the stdio MCP server **directly**. This is the known bypass concern: it does not use admission, Invocation Authorisation or the isolated service.
* `app/agent/investigation_workflow.py`, `app/services/governed_investigations.py`, `POST /ecommerce/investigations`: the single governed, deterministic path (ten LangGraph nodes). `classify()` is a fixed keyword table; tools come only from the `PLANS` map and the eight-tool allow-list; every admitted tool needs `AssistantGovernance.admit`, a signed one-shot authorisation, mTLS and a validated counts-only result.
* Persistence is the existing SQLite operations store; there is no conversation model beyond the Phase 8 session context. Observability exists as ledger events and the run store.

## 3. Provider evaluation and recommendation
Sources checked 2026-12-13: OpenAI Structured Outputs guide (developers.openai.com), Anthropic Structured Outputs, strict tool use and API data-retention pages (platform.claude.com). Latency, cost per token and rate limits change and were **not** measured or copied here: take them from each provider's current pricing page and from a measured benchmark with the mock harness replaced by a real call, which needs an owner credential and approval.

| Criterion | OpenAI | Anthropic Claude | Note |
|---|---|---|---|
| Structured output | JSON Schema `strict` output and strict function calling; app must still handle refusals, incomplete output, API errors and business rules the schema cannot express | JSON outputs (`output_config.format`) and `strict` tool use, listed as generally available | Both enforce schema shape only. Neither validates meaning, so the application validator is mandatory either way |
| Tool calling | yes | yes | Not needed: the LLM must **not** call tools; only structured intent in, structured explanation out |
| Data retention | standard API policy plus enterprise arrangements | zero-data-retention available by arrangement; structured outputs eligible with limited technical retention | Owner/privacy decision, not an engineering one |
| Python SDK | `openai` already pinned and used | `anthropic` SDK, not yet a dependency | Adding one is a dependency decision |
| Existing code | adapter, error mapping, tests exist | none | Switching costs a new adapter plus tests |
| Enterprise suitability, reliability | both established; compare on the owner's contract, region and data terms | | not decided here |

Recommendation (a recommendation, not a decision): keep the **provider-neutral** interface and the existing OpenAI adapter as the only supported adapter until the owner approves a provider, then add a
second adapter behind the same interface only if there is a concrete reason (data-retention terms, quality measured on this project's own intent/summary cases, or cost). Claude Code being used for
development does not imply the application should use the Claude API. Nothing is activated.

## 4. Proposed architecture (to implement only after the gate passes and a provider is approved)
Extend what exists rather than adding a parallel `app/llm` stack:
1. **Interface**: keep `ChatModel` as the provider interface; add a small `ModelResult` with usage (prompt/completion tokens, model id, latency) so token and estimated-cost tracking works for any adapter. Adapters implement the same protocol; the mock/scripted model remains the default in tests and offline mode.
2. **Intent**: new `IntentResult` (pydantic, `extra="forbid"`): `intent` from a fixed enum (the existing `PLANS` kinds plus `explain_results`, `next_steps`, `out_of_scope`), `target` from a fixed enum (the nine `ecom_*` tables, validated against the guard's allow-list), `requested_analysis` from a fixed enum, `requires_investigation`, `confidence`, short `explanation`. Anything outside the enums, any extra field, any text that looks like SQL, a tool name or a capability id, is rejected, and the system falls back to the deterministic keyword `classify()`.
3. **Planning stays deterministic**: a valid intent only selects a `PLANS` key; `select_tools`, `vsl_checks`, `admission`, `execution` are unchanged. The LLM never supplies tool names, arguments, capability ids, digests or approvals. Class A read-only autonomy only; no remediation.
4. **Integration point**: one new optional LangGraph node *before* `classification` (intent interpretation, may be skipped or fail closed to the keyword path) and one *after* `interpretation` (explanation/summary), inside the existing ten-node graph, so there is still one orchestration path. The explanation input is the counts-only `Investigation` record, never raw rows. Its output is validated: it may not introduce numbers, tables, rules or statuses absent from the record; the factual `status`, `findings`, `limitations`, `tools_run`, `run_ids` and `remediation` fields always come from the backend, the model supplies wording only.
5. **Retire the bypass**: the older planner's Ecommerce profile must be routed through the governed workflow or disabled for Ecommerce before any live model is enabled. That is a separate change that needs owner review because it alters a documented path.
6. **Context**: reuse the existing SQLite session context; store only the structured intent, investigation id and a short summary per turn, with a fixed turn/size cap and retention window; never store prompts containing business records.
7. **Response contract** (for the later React frontend, Streamlit untouched): `{message, intent, investigation_status, evidence[], warnings[], uncertainty, next_steps[], approval:{status, approval_id|null}, run_ids[], usage}`. `status` values: `completed`, `unavailable`, `blocked`, `waiting_for_approval`, `action_required`, `uncertain`. `approval_id` is non-null only when a real approval record was returned by the backend.
8. **Reliability**: per-call timeout, bounded retries with jitter **only** for the read-only LLM call, a concurrency semaphore, fixed error kinds (already present), token/cost counters, and an LLM failure never retries or re-triggers an investigation; with the model unavailable the deterministic workflow answers on its own.
9. **Configuration**: reuse `AGENT_LLM_*` and the `ASSISTANT_LLM_*` group; add only `LLM_MAX_TOKENS` and `LLM_TEMPERATURE`-style keys to `.env.example` (never `.env`); keys only in the process environment, never logged.

## 5. Security design
* LLM output is untrusted data: schema-validated, enum-checked, length-capped, never executed, never turned into SQL, a tool name, a capability or an authority.
* Indirect prompt injection: database text reaches the model only as counts and rule ids from the validated result contract; free text from tables is not included. User text and retrieved data are passed as data fields, separate from the fixed system prompt. Prompt instructions are a convenience, not a control: every control is in code (enums, allow-lists, admission, authorisation, result contract).
* The model cannot widen permissions: no new permission, role, capability or registry entry; registry digest and event-code ratification are untouched.
* Honest outcomes: no claim of success without a completed backend run; no approval claim without a real id; `uncertain` is preserved.
* Do not tell users internal denial codes or paths; the message layer already maps failures to fixed text (`app/services/ecommerce_messages.py`).

## 6. Test plan (all offline, scripted mock model; no key needed)
Provider interface and mock; valid/invalid/extra-field/out-of-enum intents; SQL-looking and tool-name-looking output rejected; prompt construction keeps data and instructions separate; injection strings in a question and in a finding label change nothing; token usage and cost counters; timeout, rate limit, bad credentials, outage each fall back to the deterministic path without a second investigation; the call graph has no path from the LLM module to the service client, the MCP server or SQL; one orchestration path (graph node count, no second runner); explanation cannot add facts; approval status honest. Compare the full suite with the 4015/87/0 baseline.

## 7. Owner decisions and approvals needed
1. Complete Phase 9 acceptance (docs/phase9-acceptance.md), including the registry decision and event-code ratification.
2. Approve a provider, its data-retention terms and a spend limit; supply a credential in the process environment only.
3. Decide how the older planner's direct Ecommerce MCP path is retired or routed.
4. Approve any new dependency (`anthropic`) if a second provider is wanted.

## 8. Deliverable status
| Deliverable | Status |
|---|---|
| Architecture assessment (this document) | Implemented (document only) |
| Provider evaluation | Implemented as a qualitative comparison; costs, latency, limits **not measured** |
| Provider abstraction, adapters, schemas, prompts, LangGraph nodes, tests, config, React API contract implementation | **Blocked** by the Phase 9 gate; design above |
| Live tests | **Blocked**: need Phase 9 acceptance, an approved provider and an owner credential |
Phase 10.1 is not started beyond this assessment and must not be reported as complete.
