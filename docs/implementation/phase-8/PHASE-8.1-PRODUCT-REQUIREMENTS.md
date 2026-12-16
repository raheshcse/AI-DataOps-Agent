# Phase 8.1: Product Requirements — AI-Assisted Conversational DataOps Assistant

**Status:** implemented (8.1–8.4), model assistance **off by default**. **Scope:** the chat assistant in the Streamlit dashboard.

## 1. Problem
The Phase 7.8 assistant is a deterministic router: precise and safe, but it only understands phrasings its rules anticipate ("what has been breaking lately?" returns *unknown*), it forgets everything between messages ("the second one" means nothing), and it cannot explain data it has just shown.

## 2. Goals
| ID | Requirement | Delivered by |
|---|---|---|
| G1 | Understand reasonable paraphrases and map them to the **existing** intent catalogue | `classifier.py` (hybrid routing) |
| G2 | Keep context within a session so follow-ups ("the second one", "that incident") work | `context.py`, `store.py` |
| G3 | Optionally explain data already returned, citing it | `explain.py` |
| G4 | Work fully with the model **off**, unreachable, over budget or failing | deterministic fallback everywhere |
| G5 | Be honest about how every answer was produced (deterministic / model / fallback / refused), with token usage | `Reply.assistant`, chat caption |
| G6 | Never gain a write path, SQL path or credential exposure | architecture + tests |

## 3. Non-goals
Free-form SQL or code; autonomous or model-chosen actions; approving, proposing, executing, cancelling or verifying anything; any change to VSL, governance, the ledger, pinned versions or the database; durable per-user memory (blocked on identity, §6); streaming; multi-provider routing beyond a registry entry.

## 4. Users and scenarios
Operators, reviewers and developers of the platform using the Assistant screen.
1. *Paraphrase.* "What has been breaking lately?" → understood as failed pipeline runs, answered from `GET /simulator/runs`.
2. *Follow-up.* "List incidents" then "tell me about the second one" → the incident detail for the second listed incident; if ambiguous, a clarifying question.
3. *Explanation (opt-in).* After a report or run table: "which of those had an error code?" → an answer whose every observation cites numbered evidence items, labelled AI-generated.
4. *Refusal.* SQL, commands, URLs and change requests are refused without any model call.
5. *Degradation.* No key, timeout, rate limit, budget reached or malformed output → the deterministic assistant answers and says why.

## 5. Functional requirements
FR1 model disabled unless `ASSISTANT_LLM_ENABLED=true` and the configuration is valid. FR2 SQL/command/action requests refused deterministically before any model call. FR3 text that looks like an instruction to an AI is never sent to the model. FR4 anything the deterministic router understands keeps its deterministic answer. FR5 a model-named identifier is accepted only if the backend lists it **and** the user's message (or the conversation focus) contains it. FR6 an investigation starts only when the user's own words name the incident and ask to investigate. FR7 context is session-scoped, bounded, redacted, expiring and clearable. FR8 explanations must cite existing evidence; unsupported ones are discarded. FR9 per-session and per-day hard budgets; cost shown only from configured prices. FR10 the user can clear the conversation.

## 6. Constraints and dependencies
* **No per-user identity.** The platform has one shared viewer token. A durable, user-scoped memory would need a trustworthy principal, so persistence is **not offered**; `ASSISTANT_CONVERSATION_STORE=persistent` is refused. This is the Phase 8.0 dependency.
* Python 3.10 and 3.12; pinned VSL stack unchanged; investigation agent and its token unchanged.
* The model key is a separate setting (`ASSISTANT_LLM_API_KEY`); it is never read from the dashboard's other tokens.

## 7. Success criteria
All safety invariants in the threat model hold under test; with the model off every Phase 7 test still passes unchanged; on the labelled set the hybrid is no less accurate than the deterministic baseline and never relaxes a refusal (see the evaluation caveat in `PHASE-8.4-TESTING-AND-EVALUATION.md`).
