# Phase 8.1: System Architecture

## 1. Placement
The assistant runs **inside the Streamlit server process** (`dashboard/assistant/`). No new API endpoint was added: a shared viewer token cannot say who is asking, so a server-side conversation API would have nothing to authorise against. The model is reached only from this process; the browser never sees the key.

```mermaid
flowchart TD
  U[Browser: chat input] --> V[chat_view.py]
  V --> S[AssistantService.respond]
  S --> C[(SessionConversationStore<br/>owner = opaque session token)]
  S --> R[HybridRouter]
  R --> SC[safety.screen<br/>SQL / command / action / injection]
  R --> DR[chat_router deterministic]
  R -. only if router returned UNKNOWN<br/>and model ready and in budget .-> M[AssistantModel<br/>timeout, budget, semaphore]
  M --> P[app.agent.llm OpenAIChatModel]
  R --> E[chat_engine.answer<br/>existing read-only handlers]
  E --> API[Platform API: GET only<br/>+ existing investigation start]
  S --> X[explain.py<br/>cited, validated, optional]
  X -.-> M
  S --> V
```

## 2. Components
| Module | Responsibility |
|---|---|
| `config.py` | env-driven frozen config, never raises, key is a `SecretStr`, invalid settings leave the model off with a reason |
| `usage.py` | thread-safe per-session/per-day meter; pre-call check, record, snapshot |
| `provider.py` | `AssistantModel.complete`: size limit, budget, bounded concurrency, hard timeout in a worker thread, fixed error taxonomy, usage and correlation id; registry of providers |
| `safety.py` | deterministic screen reusing the router's SQL/action/unsafe rules and the agent's injection markers |
| `store.py` | `ConversationStore` protocol; `SessionConversationStore`; persistent store fails closed |
| `context.py` | recording turns, follow-up resolution, bounded model context |
| `classifier.py` | `HybridRouter`: ordered decisions, strict schema, deterministic validation, fallback |
| `explain.py` | numbered evidence, citation validation, certainty-language check, rendering |
| `service.py` | `AssistantService.respond`: orchestration; every failure degrades |
| `models.py` | typed models (`IntentClassification`, `Explanation`, `Conversation`, …) |

Changes outside the package are small and backward compatible: `llm.py` gained `classify`/`explain` tasks and a token-cap override; `chat_router.py` gained an unsafe-request refusal; `chat_engine.py` gained `route=`/`hints=` hooks, three handlers (`unsafe`, `clarify`, `followup_data`) and `Reply.assistant`; `chat_view.py` uses the service.

## 3. Request flow
1. Normalise and cap the message. Open the owner's conversation (store failure ⇒ continue without context).
2. `screen`: SQL/command/URL/action ⇒ refuse. **No model call.**
3. Router understands it ⇒ deterministic answer, unchanged.
4. Reference ("that one", "the first") ⇒ resolve through the conversation focus to a backend-listed id, or ask which.
5. Injection markers ⇒ deterministic result only.
6. Otherwise, if the model is ready and in budget: classify → validate → dispatch an **existing intent** through the **existing** handlers.
7. Optional explanation of data already returned, validated against its evidence.
8. Record a bounded, redacted turn; annotate the reply (`mode`, `fallback_reason`, `usage`, `correlation_id`, `context`).

## 4. Trust boundaries
Browser → server process (user text untrusted). Server → platform API (existing authenticated client; GET plus the existing investigation start). Server → model provider (outbound only, minimal redacted payload). **There is no edge from the model to any tool, endpoint, database or file.** The model returns JSON that deterministic code validates; the data is always fetched by existing handlers.

## 5. Failure behaviour
| Failure | Result |
|---|---|
| model off / not configured | deterministic router, status line explains |
| timeout, rate limit, auth, 5xx, refused, empty, malformed | deterministic fallback, fixed user-safe message, reason recorded |
| budget reached | no call; deterministic fallback |
| store unavailable / expired | answer without context; expiry is stated |
| explanation fails validation | data view shown, "explanation not shown" |

## 6. Scalability and operations notes
Counters and conversations are in process memory: they reset on restart and are per process. Running several Streamlit workers multiplies the daily token budget by the worker count. A shared store and meter belong with Phase 8.0.
