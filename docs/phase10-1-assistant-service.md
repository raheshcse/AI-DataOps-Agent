# Phase 10.1 - Server-side AI Assistant service

Status: implemented and tested with scripted models only. No live provider call was made, `INVESTIGATION_MODE` was not changed, the real SQL
write remains NOT ENABLED, the positive remediation scenario remains SIMULATED, and production is NOT READY.

## What exists

One assistant, in FastAPI: `app/assistant/` (logic) + `app/persistence/assistant_conversations.py` (storage) +
`app/api/v1/routes/assistant_conversations.py` (HTTP). Streamlit is a client of it (`dashboard/assistant/remote.py`, opt-in with
`PLATFORM_ASSISTANT_MODE=server`). A future React frontend uses the same endpoints.

| Module | Role |
|---|---|
| `llm_settings.py` | the one canonical model configuration (`LLM_*`) with deprecated aliases |
| `provider.py`, `config.py`, `usage.py`, `redaction.py`, `egress.py`, `safety.py` | provider wrapper (OpenAI only), limits, budgets, secret redaction, egress allow-list, injection markers (moved from `dashboard/assistant/`; old paths are aliases) |
| `schemas.py` | closed intent enum, strict `IntentResult`, 12 typed response blocks, API models |
| `nlu.py` | deterministic first, then (only for unplaced, marker-free messages) a scripted/real model constrained to the schema |
| `backend.py` | in-process read-only client of the platform's own `/api/v1` (caller's token, whitelist of GET paths + the side-effect-free preview) |
| `service.py` | handlers, rate limit, idempotency, block validation, usage recording |

## Configuration

Canonical: `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_OUTPUT_TOKENS`,
`LLM_PRICE_INPUT_PER_1M`, `LLM_PRICE_OUTPUT_PER_1M`. Precedence `LLM_*` > `ASSISTANT_LLM_*` > `AGENT_LLM_*`/`OPENAI_*` > default.
Deprecated (still read): `OPENAI_API_KEY`, `OPENAI_MODEL`, `ASSISTANT_LLM_API_KEY|MODEL|PROVIDER|TIMEOUT_SECONDS|MAX_RETRIES|PRICE_*`,
`AGENT_LLM_TIMEOUT_SECONDS|MAX_RETRIES`. The assistant model stays off unless `ASSISTANT_LLM_ENABLED=true`. The key is never in a response,
log, row or `repr`. The investigation agent reads the same canonical model/key; its rounds, tool budgets and `INVESTIGATION_MODE` are unchanged.

## API (`/api/v1/assistant/conversations`)

`POST ""` create (201) - `GET ""` list - `GET /{id}?limit&offset` history (limit <= 200) - `POST /{id}/messages` (body `{content}` <= 2000 chars;
optional `Idempotency-Key`; 201, or 200 with `replayed: true`) - `DELETE /{id}` clear/archive - `GET /{id}/focus` live incident/investigation/operation
status. Errors use the standard envelope with a request id: 401, 403 `identity_required`, 404 `conversation_not_found` (also for another
person's conversation), 409 `conversation_full|too_many_conversations|idempotency_conflict`, 422, 429 `rate_limited` (+`Retry-After`),
503 `assistant_unavailable|assistant_store_unavailable`. No streaming. The message endpoint never executes, submits or approves anything.

## Intents and what the model may do

Closed set including `fix_request`, `create_incident_from_text`, `explain_operation`, `out_of_scope`. The model may only choose an intent and
name an incident/operation/finding reference that the user wrote and the backend lists. It cannot supply SQL, tables, columns, tool names,
capability ids, digests, credentials, approvals, grants or VSL decisions: the schema has no such fields and `extra="forbid"` rejects them.
Messages containing injection markers are never sent to the model. Backend data is never sent to the model; answers are built from backend data.

- `fix_request`: the backend resolves the structured finding (`remediation-findings`) and returns the deterministic planner's PREVIEW
  (`remediation_preview`, `submitted:false`). The assistant never calls the submit endpoint. Ambiguous/missing/unsupported -> refused or clarified.
  Submission, approval and execution remain separate human/governed steps.
- `create_incident_from_text`: an `incident_draft` block only (`created:false`). Creating it is the existing `POST /incidents`, by the user.
- `explain_operation`: states come from the operation record; success wording only for SUCCEEDED + committed + verification passed.

## Storage

SQLite migration 8: `assistant_conversations`, `assistant_messages`, `assistant_message_keys`, `assistant_model_calls`. Owner-scoped on every
access, append in one `BEGIN IMMEDIATE` transaction, bounded (400 messages, 50 active conversations per owner). "Clear" archives and blanks the content
(no row-removal SQL exists). Model-call rows hold metadata only (ids, task/intent, provider/model, prompt version, timestamps, tokens, cost, result,
error category, latency) - never content or secrets.

## Identity (IMPORTANT)

The owner is the validated token subject, never a client field. `dev_static` is development authentication, not production authentication. The
Streamlit dashboard uses ONE shared server-side role token, so in server mode all dashboard users share one subject and one conversation scope;
and that role (viewer) cannot start investigations. Production per-person isolation needs a real identity provider issuing a stable, unique
subject per person. No identity provider was invented here.

## Ecommerce governance boundary

Only `scripts/investigate_ecommerce.py` drives the Ecommerce MCP server directly from the planner (`ECOMMERCE_PROFILE`). That path is not
routed through governed admission, so a live model there cannot be proven safe. It is DISABLED (fail closed): `investigate()` raises
`LivePlannerDisabled` for profile + live model; offline and scripted models are unaffected; there is no environment override. Owner decision
needed: either route live planning through the governed admission path (a reviewed code change) or accept it stays offline-only.

## Run

    uvicorn app.main:app --port 8000
    curl -s http://127.0.0.1:8000/api/v1/health
    # token-authenticated: POST /api/v1/assistant/conversations, then POST .../{id}/messages {"content":"help"}
    PLATFORM_ASSISTANT_MODE=server PLATFORM_ASSISTANT_SHARED_IDENTITY=acknowledged streamlit run dashboard/app.py   # optional, single-user development only

## Closeout additions (Phase 10.1 final)

### Grounded server-side explanations (`app/assistant/explain.py`)
- Intent `explain` ("explain incident inc-…", "why …" about the focused incident) and the operation explanation add one `explanation` block
  AFTER the authoritative records. Off by default (`ASSISTANT_LLM_EXPLAIN=true` plus a ready model); otherwise the answer is a deterministic restatement.
- Evidence is gathered only through the caller's own authorised in-process API calls, numbered `E1…`, redacted (`sanitise(..., backend_data=True)`)
  and bounded (40 items, 160 chars per cell, `max_explain_rows`). Anything cut, left out or hidden behind a larger table total means the model is NOT called.
  Instruction-like text in stored data means the model is NOT called. No raw SQL output, rows beyond the cap, credentials or unredacted tool output is ever sent.
- Output must match `EXPLAIN_SCHEMA`, cite only existing evidence ids, state hypotheses as hypotheses, recommend no action words, introduce no
  `inc-/op-/apr-/inv-/cnv-` id and no number that is not in the evidence, and make no success claim (succeeded, fixed, applied, verified…) that the evidence does
  not back. For an operation, success wording is allowed only when the platform records SUCCEEDED + committed + verification passed + ledger committed.
  Any violation, provider error, budget stop or empty answer returns the deterministic block with a `fallback_reason`; the model never changes any state.
- Usage is recorded through the existing `UsageMeter` and `assistant_model_calls` (task `explain`, prompt version `assistant-explain-2026-12-16.1`; no content stored).

### Incident draft confirmation
`POST /api/v1/assistant/conversations/{id}/messages/{message_id}/draft` with `{"action":"confirm"|"discard"}`. The draft is read from the caller's own stored
message (never from the request), validated again, and created through the existing incident store with `incident:create` (the caller's role must hold it),
idempotently (a repeated confirm replays; confirm-after-discard is 409 `draft_already_resolved`). The reply carries the REAL incident id. No investigation is
started and no operation is created. A failure creates nothing, reports it, and can be retried. A model suggestion alone never creates an incident.

### Consolidation
`app/assistant/` is the single implementation (service, nlu, backend, explain, classifier, context, store, redaction, egress, usage, safety, models, config,
provider, router). `dashboard/assistant/{explain,classifier,context,store,redaction,egress,usage,safety,models,config,provider}.py` are alias shims that point at the
central modules (imports and monkeypatching keep working). `dashboard/assistant/service.py` (local-mode orchestration) and `dispatcher.py` (governed UI dispatcher)
remain as the legacy local-mode wrappers; server mode (`remote.py`) only renders blocks and calls the API.

### Identity and isolation
Ownership is the authenticated token subject; a client `user_id`/`owner` is rejected (422). The dashboard signs in with ONE shared token, so it does not provide
per-person isolation: it fails closed unless `PLATFORM_ASSISTANT_SHARED_IDENTITY=acknowledged`. On the server, subjects listed in `ASSISTANT_SHARED_SUBJECTS`
(comma list) are refused (403 `shared_identity_not_allowed`) unless `ASSISTANT_ALLOW_SHARED_DEV_IDENTITY=1`, in which case conversations are labelled
`owner_scope="shared_service"`. `authentication` reports the server's real mode (`dev_static`, …). **Production dependency: a real identity provider that supplies a
distinct, verified subject per person. Until then multi-user isolation for Streamlit is NOT claimed.**

### Not done (owner decisions / later phases)
Streaming, a production identity provider, live OpenAI approval, the owner decision on live Ecommerce planning, Phase 10.2 and 10.3.
