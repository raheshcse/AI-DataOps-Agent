# Phase 8.2: LLM Integration Design

## Configuration (`dashboard/assistant/config.py`)
Environment only (see `.env.example`). `load_assistant_config()` never raises. The model is **ready** only if `ASSISTANT_LLM_ENABLED=true`, the provider is supported (`openai`), every numeric setting is in range, a cost limit has both prices, the store is `session`, and a key is configured. Otherwise the model stays off and `status` states why in one line (no secrets). The key is a `SecretStr` excluded from `repr` and `model_dump` output.

## Provider boundary (`provider.py`)
`AssistantModel.complete(task, system, payload, schema, session_id)` returns an `LLMCall` (output, token usage, correlation id, latency, model name) or raises only `AssistantLLMError`.

Order of checks: payload serialisable and within `max_prompt_chars` → budget pre-check → non-blocking concurrency slot (`busy` rather than queueing) → build a **fresh model per call** → run `complete_json` under `asyncio.wait_for` in a worker thread (also joined with a hard limit) → map errors → record usage.

| Provider outcome | `kind` | User text (fixed) |
|---|---|---|
| auth / rate limit / timeout / connection+5xx / bad request / refusal / empty / malformed | `auth`, `rate_limit`, `timeout`, `provider_unavailable`, `provider_rejected`, `refused`, `empty`, `invalid_response` | from `MESSAGES`; provider text never copied |
| anything unexpected | `internal` | generic |
| budget, concurrency, size | `budget`, `busy`, `input_too_large` | generic |

Usage is provider-reported when available; otherwise a character-based estimate **marked `estimated`**. Cost is computed only from configured prices.

## Safety and budget
* Retries default to 0 (`ASSISTANT_LLM_MAX_RETRIES`); a failed call falls back instead.
* Per-session request and token limits and a per-process daily token (and optional cost) limit, checked before the call using worst-case output tokens. A call can exceed a limit only by what the provider reports after the fact.
* Inputs are redacted (`app.agent.safety.safe_text`) and capped before leaving the process; prompts mark message, context and evidence as untrusted data.
* Responses are never executed; they are parsed against a schema, then validated by deterministic code.

## Adding a provider
Register a factory in `PROVIDER_FACTORIES` returning an object with `async complete_json(task, system, payload, schema)` and an optional `last_usage`. Nothing else changes.

## Not done
No live provider call has been made by this phase's code or tests. Prompt tuning against a real model is future work.

## Usage accounting (corrected)
Accounting is **reserve, then settle**.
1. Before anything is sent, `UsageMeter.reserve()` checks the request, token and cost limits against the *worst case* (estimated input plus the output cap) and, if they fit, **counts the attempt and holds the worst-case tokens and cost**.
2. After the call, `settle()` replaces the hold with what happened:
   * provider-reported usage → the reported amount (actual);
   * rejected before processing (authentication, rate limit, provider rejection) → 0 tokens, but the **attempt still counts**;
   * success with no usage reported → an estimate, **flagged as estimated**;
   * timeout, connection loss, server error, malformed or empty response with no usage → the **worst-case hold is kept** and added to *uncertain tokens*. Nothing is refunded or invented.
3. A call that never reached the provider (bad configuration, busy slot, budget refusal) is cancelled or never reserved and consumes nothing.

Every failure therefore consumes one request, so a failing provider cannot be called more than `max_requests_per_session` times.

**Scope:** budgets are held in memory, per process. They reset on restart and are not shared across workers. The daily limits are shared by all sessions in the process; session limits are independent. *Clear conversation* does not reset a budget. Idle sessions are pruned and `AssistantService.close()` forgets one session; daily totals are never reduced by either.
