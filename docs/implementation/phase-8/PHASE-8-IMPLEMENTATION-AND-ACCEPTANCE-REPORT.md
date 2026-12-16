# Phase 8.1–8.4: Implementation and Acceptance Report

> **Updated after the technical review (Phase 8 corrections).** Test counts and behaviour below describe the corrected state. The earlier figure of 87 was the count reported at the first delivery; it is **not** a verified net increase over a baseline.

**Branch of work:** `phase-7-implementation-sync` working copy, **uncommitted** (nothing staged, committed or pushed by the assistant).

## Status by phase
| Phase | Status | Evidence |
|---|---|---|
| 8.1 Requirements and architecture | **Complete** | the nine documents in this folder |
| 8.2 LLM integration | **Complete (mock-verified)** | `provider.py`, `usage.py`, `config.py`; `tests/test_p8_provider.py` (30 tests). **No live provider call was made.** |
| 8.3 Conversation context | **Complete (session scope)** | `store.py`, `context.py`; `tests/test_p8_context.py` (15). **Persistent memory is intentionally not built** (needs Phase 8.0 identity) |
| 8.4 Intent routing and grounded explanation | **Complete (offline-evaluated)** | `classifier.py`, `explain.py`, `service.py`; `tests/test_p8_assistant.py` (39), `test_p8_eval.py` (1), `test_p8_ui.py` (2) |
| Live model evaluation | **Not done / blocked on approval** | needs a key, spend and explicit sign-off |

## Test evidence (real runs)
* Phase 8 test modules (`tests/test_p8_*.py`): **265 passed** on Python 3.12 and on 3.10 (provider 30, context 15, assistant 39, eval 1, ui 2, static guards 38, corrections 140). The first delivery reported 87; that figure was reported at the time and is not a verified net increase.
* Full suite, Python 3.12: **3218 passed, 53 skipped**. Python 3.10: **3218 passed, 53 skipped**. Skips are the existing opt-in integration/live tests (SQL Server, live OpenAI), **not run**.
* Static platform tests, chat tests and agent tests pass unchanged, including the exact-4-POST assertion.
* Offline intent evaluation: deterministic 21/27, hybrid with a keyword stand-in 24/27, dangerous classes 100% refused in both. **Not a measure of any real model.**

## Files
**New:** `dashboard/assistant/` (`__init__`, `models`, `config`, `usage`, `provider`, `safety`, `redaction`, `store`, `context`, `classifier`, `explain`, `service`); `tests/assistant_support.py` (a helper, not a test module), and **seven** test modules: `tests/test_p8_provider.py`, `test_p8_context.py`, `test_p8_assistant.py`, `test_p8_eval.py`, `test_p8_ui.py`, `test_p8_static_guards.py`, `test_p8_corrections.py`; `tests/data/assistant_intent_eval.json`; `docs/implementation/phase-8/*` (nine documents).
**Modified (small, backward compatible):** `app/agent/llm.py` (tasks + token-cap override), `dashboard/chat_router.py` (unsafe-request refusal, now for any `scheme://` address), `dashboard/chat_engine.py` (`route`/`hints` hooks, three handlers, `Reply.assistant`), `dashboard/chat_view.py` (service, Clear button, status/mode caption), `.env.example` (commented placeholders), `README.md` (short Phase 8 section).
**Not touched:** VSL pins, governance, ledger, recovery, persistence, `data/`, `.env`, the investigation token flow.

## Known limitations
1. Context and budgets are per process and in memory; they reset on restart and multiply across workers.
2. Isolation is per browser session, not per user, because the platform has no per-user identity.
3. Anchored messages are never overridden, so a few misroutes of the deterministic router remain (see the intent design).
4. Citation validation proves a claim points at evidence, not that the prose is faithful to it.
5. The OpenAI adapter is the existing, never-run-live one; first live use may need prompt tuning.
6. Redaction is pattern-based; an unusual secret with no recognisable shape or label typed into chat would still be sent to the provider when the model is on. See the threat model.
7. Budgets are in memory, per process, and reset on restart. A failed or timed-out provider call is still counted, and when its usage is unknown the worst-case reservation is kept and reported as *uncertain*.

## Production readiness
Safe to merge with the model **off** (default): behaviour equals Phase 7.8 plus the Clear button, status line, a refusal for command/URL requests, and context follow-ups. Enabling the model in production additionally needs: Phase 8.0 identity decisions, a live evaluation, real prices and limits, a provider data-retention review, and an owner decision on explanations.

## Recommended next action
Review and commit this work; then approve either (a) a bounded live evaluation against a real model with a dedicated key and spend cap, or (b) Phase 8.0 identity so persistent memory and per-user budgets can be designed.

## Corrections after review (summary)
| ID | Change |
|---|---|
| M1 | Context follow-ups are resolved **before** the generic keyword anchor; reference detection is precise ("from the last week" is not a reference). Never resolves to an unlisted item and never starts an investigation. |
| M2 | Reserve-then-settle accounting: every actual provider attempt counts against the request limit, including failures and timeouts; uncertain usage is held conservatively and flagged, never invented. |
| M3 | Static guards now cover `dashboard/assistant/` (network, process, file and backend imports; risky calls) independent of the working directory, with tests that prove detection works. |
| M4 | New `redaction.py` (AWS keys, bare hex tokens, credential URLs of any scheme, named secrets, and more). Redaction is distinct from rejection. |
| L1 | Expired content is purged each turn and tombstoned; idle session meters are pruned; `close()` forgets one session. Clear does not reset a budget. |
