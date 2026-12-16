# Phase 8: Architecture Decisions

| # | Decision | Why | Alternatives rejected |
|---|---|---|---|
| D1 | Orchestrate in `dashboard/assistant/`, in the Streamlit process; no new API endpoint | the shared viewer token gives no identity to authorise a conversation API; fewer moving parts and no new attack surface | a `/assistant` API (needs per-user identity first) |
| D2 | Model **off by default** and gated by one explicit switch plus a valid key | safe on every existing deployment; tests need no key | on-when-key-present |
| D3 | Separate key `ASSISTANT_LLM_API_KEY` | the investigation agent's key and the dashboard tokens keep their own blast radius | reuse the agent's key |
| D4 | Reuse `ChatModel`/`OpenAIChatModel`; add `classify`/`explain` tasks and a token-cap override | one provider boundary and one error taxonomy; existing JSON-schema enforcement | a second client |
| D5 | Deterministic screen **before** any model call; the model is never asked "is this allowed" | a guard that depends on the thing it guards can be talked out of it | model-based moderation |
| D6 | The model is a **fallback for UNKNOWN**, not a second opinion on messages the router understands | exact, free, reproducible behaviour is preserved; the model cannot override an anchor | model-first routing; confidence-threshold blending |
| D7 | Model output is a strict schema naming only catalogue intents; ids must be backend-listed **and** present in the message or focus | removes hallucinated or smuggled identifiers | trusting model ids |
| D8 | Context follow-ups map to REPORT/INCIDENT/OPERATION, never INVESTIGATE | a pronoun must not start an agent run | allowing "investigate that" |
| D9 | Session-scoped in-memory conversation store keyed by an opaque per-session owner; persistent store **fails closed** | no verified principal exists; a durable store keyed by anything weaker would leak or mix conversations | SQLite/file store keyed by the viewer token |
| D10 | Explanations are optional (default off), numbered-evidence citations, validated; fallback shows the data | a fluent but ungrounded answer is worse than none | free-text summaries |
| D11 | Hard budgets (requests, tokens, optional cost) checked before each call; zero retries; hard timeout; bounded concurrency | cost and latency cannot run away; a failure is visible, not retried silently | provider-side limits only |
| D12 | Errors reduced to a fixed taxonomy with fixed texts | provider text can echo prompts or keys | passing provider messages through |
| D13 | `assistant` metadata on `Reply` (mode, usage, fallback reason, correlation id) | users and auditors can see how an answer was produced | hidden model use |

## Open decisions for the owner
1. **Phase 8.0 identity** (per-user principal) before any persistent memory or per-user budgets.
2. Provider/model choice and real prices for the cost limit.
3. Whether the model may ever see report text beyond the bounded evidence digest (currently: no).
4. A live evaluation against a real model (requires explicit approval; not run).

## Decision: context follow-ups are resolved before the keyword anchor
**Context:** an anchor-first order sent "show the second incident" to the incident list. **Decision:** resolve a reference first when one is present and no other subject is named; keep the anchor for everything else. **Consequence:** standalone requests keep their routes; a reference without usable context falls through to the anchor.

## Decision: reserve-then-settle usage accounting
**Decision:** count and hold the worst case before sending; settle with actual, estimated or conservatively held usage afterwards. **Consequence:** failures cannot bypass limits; budgets stay in-memory and per-process.
