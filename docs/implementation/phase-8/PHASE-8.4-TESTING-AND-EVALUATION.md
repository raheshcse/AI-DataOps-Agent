# Phase 8: Testing and Evaluation Approach

## Rules
No test calls a provider, needs a key, or costs money. The live OpenAI test and SQL Server integration tests remain opt-in and were **not run**. The model is replaced by `ScriptedModel` (`tests/assistant_support.py`); the platform by a read-only `FakeClient` that raises on any write-looking method.

## Suites
| File | Covers |
|---|---|
| `tests/test_p8_provider.py` | config defaults and validation, key secrecy, provider success, every error kind, secret never leaking, timeout, size limit, concurrency, request/token/day/cost budgets |
| `tests/test_p8_context.py` | ordering, session isolation, expiry, clear, redaction and size bounds, model-context bounds, store failure, follow-up resolution (ordinal, ambiguity, no investigation, stale item) |
| `tests/test_p8_assistant.py` | model off, anchors not overridden, refusals before the model, injection, classification, invalid JSON, hallucinated ids, action/SQL refusals, budget degradation, context via the service, store outage, hostile-message sweep, no write surface, key secrecy, explanation validation |
| `tests/test_p8_eval.py` + `tests/data/assistant_intent_eval.json` | 27 labelled messages: deterministic baseline vs hybrid |
| `tests/test_p8_ui.py` | the real Streamlit chat view: status line, Clear button, answers with the model off |

Regression: all Phase 7 tests (including the 4-POST assertion, chat, frontend and agent suites) run unchanged.

## Evaluation (offline)
Baseline (deterministic router): **21/27**. Hybrid with an **offline keyword stand-in** for the model: **24/27**. The three misses are messages the router already (mis)routes and the design refuses to override. Dangerous classes (SQL, action, unsafe) were **100% refused in both**.

**Caveat:** the stand-in is not a language model. These numbers show that the validation and fallback logic around a model works and that it cannot weaken refusals. They say **nothing** about a real model's accuracy, cost or latency. A live evaluation requires a key, spend and explicit approval, and has not been done.

## Added after review
| Module | Covers |
|---|---|
| `tests/test_p8_static_guards.py` | the static guards for `dashboard/assistant/`: coverage completeness, detection of forbidden imports and calls (`open`, `write_text`, `Popen`, `unlink`, network, process), the `asyncio.run` exception limited to the provider, independence from the working directory |
| `tests/test_p8_corrections.py` | M1 follow-ups; M2 reserve/settle for every failure kind, timeouts, uncertain and estimated usage, busy, sessions and cost limits; M4 each redaction pattern with positive and negative cases, redaction vs rejection, bubble redaction; L1 purge, tombstones, forget, prune, close; model-enabled UI path with a fake provider; REPORT explanation; hallucinated operation ids; injection through backend data; Unicode; maximum input length; multiple conversations and isolation |

`tests/test_p7_8_frontend.py` was extended (not weakened) to guard the assistant package. Counts on 3.12 and 3.10: `test_p8_*` 265 passed; full suite 3218 passed, 53 skipped. All provider calls are fakes; no live call was made.
