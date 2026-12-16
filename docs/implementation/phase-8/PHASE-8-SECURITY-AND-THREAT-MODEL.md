# Phase 8: Security and Threat Model

## Assets
Platform data and write surface; the model API key; conversation content; cost budget; the integrity of what users believe the platform says.

## Invariants (each has a test)
1. The assistant cannot reach SQL, arbitrary URLs, shells or any write endpoint. The only backend access is `chat_engine.answer`; the only state-changing call there is the existing investigation start, taken only for a backend-listed incident the user explicitly asked to investigate. (`test_no_message_can_cause_a_state_changing_backend_call`; POST count unchanged.)
2. The model has no tools. Its output is data validated by code. (`test_model_cannot_*`)
3. SQL/command/URL/change requests never reach the model. (`test_unsafe_requests_are_refused_without_calling_the_model`)
4. The key is never in a reply, a log line, stored context, a repr or an error. (`test_api_key_never_appears…`, provider error tests)
5. Sessions cannot read or clear each other's context. (`test_one_session_cannot_read…`)
6. Every model failure degrades; none blocks an answer. (`test_provider_failure_falls_back…`, `test_store_outage…`)
7. The assistant package imports no persistence, governance, recovery, gateway, DB, VSL, subprocess, HTTP-client or `eval`/`exec`. (`test_assistant_modules_have_no_write_or_execution_surface`)

## Threats
| Threat | Mitigation | Residual risk |
|---|---|---|
| Prompt injection in the user message | marker detection ⇒ model not called; no tools to hijack; schema + semantic validation | a novel phrasing may reach the model, but the worst outcome is a wrong **read-only** intent or a clarification |
| Injection via backend data (incident text, report text) | evidence is bounded, redacted and labelled untrusted; explanation output is citation-validated and has no action path | a model may still produce a misleading sentence that cites real evidence |
| Hallucinated identifiers | backend-listed **and** user/focus-present rule | none known |
| Starting an investigation by trick | literal id + investigative verb; context follow-ups cannot map to it; investigation token unchanged | an explicit user request is honoured by design |
| Credential leakage (to the model, screen, logs, store) | separate key; redaction before send and before store; fixed error texts | a secret in a user message not matching redaction patterns would be sent to the provider |
| Cross-session data exposure | per-session owner token and store | sessions share nothing, but two people sharing one browser session share context; no per-user identity exists |
| Cost/availability abuse | request/token/cost hard stops, timeout, concurrency cap, no retries | budgets are per process and reset on restart; many workers multiply the daily limit |
| Provider outage / bad output | fixed taxonomy, fallback | none |
| Over-trust in AI text | labelled AI-generated, citations shown, secondary to records | users may still over-trust |

## Data handling
Outbound to the provider: the redacted, capped user message, a bounded context slice, intent descriptions, and (explanations only) bounded evidence. No tokens, no raw API bodies, no database content beyond what was displayed. Retention at the provider is governed by the provider account and is **not** controlled by this project.

## Not covered
Rate limiting per user (no identity), content moderation beyond the screen, provider-side data retention, penetration testing.

## Redaction (corrected) and its limits
`dashboard/assistant/redaction.py` removes credential-like values from user text **before** it is routed, stored, displayed or sent to a model. Patterns: private keys, `scheme://user:password@` credentials (any scheme), single-token userinfo, AWS access keys, GitHub / Slack / Google keys, JWTs, `sk-` style keys, bearer tokens, **named secret assignments** (`password=`, `pwd=`, `api_key:`, `client_secret=`, `User Id=` in connection strings), and **bare hex tokens** of 32+ characters that mix letters and digits. Prefixed platform identifiers (`op-…`, `inc-…`) are left alone; bare-hex run ids in backend data are not redacted (`backend_data=True`).

* **Redaction is not rejection.** Redaction removes a value and the question is still answered. Rejection (`_UNSAFE`) refuses a request type, which now includes any `scheme://` address. A pasted `postgres://u:pw@host/db` is both redacted and refused. A warning block tells the user that a value was removed; it never repeats the value.
* The secret is absent from stored context, the chat bubble, replies, error messages, reprs and model payloads. This is tested by assertion on each of those surfaces.
* Input is NFKC-normalised and zero-width characters are removed before screening, so full-width or split-word obfuscation does not bypass refusals.

**Limits of pattern-based detection.** A secret with no known prefix, no label and no hex shape (for example a short random password written as "it is Tr0ub4dor" or a base64 string) is not detected. Natural-language disclosure cannot be recognised reliably. Treat redaction as defence in depth: keep the model off for sensitive deployments, and do not paste secrets into chat. Redaction does not apply to what the platform's own `app.core.logging.redact` logs, which is unchanged and has a pre-existing false positive on `token <word>` phrases.

## Governed tool use (Phases 8.5–8.8)
Containment model: the model may be manipulated, but it holds no execution path. It can only name a capability id; deterministic code decides.

| Threat | Control | Tests | Residual risk |
|---|---|---|---|
| Hallucinated or lookalike tool name (unicode, zero-width, fullwidth, encoded) | exact-match registry lookup, no normalisation; unknown ⇒ denied and recorded | `test_p88_security.py` | none known; a new lookalike class would be a registry-lookup bug |
| Prohibited capability (SQL, shell, Python, HTTP, approval, policy, ledger, credentials) | Class D deny catalogue with no route metadata; refused before any backend call; EV-A06 recorded | p85, p88 | none in the assistant; protected operations keep their own gates |
| Smuggled or extra arguments, fabricated or switched targets | strict schema, no extra fields, literal id patterns, backend existence check, request built only from registry metadata | p85, p88 | an id that exists but the user did not intend is limited to read-only data or an explicitly requested investigation |
| Instructions in reports, MCP output, database rows | tool output is data: never parsed for tool calls; results bounded; egress check before any model call | p88, p89 | a model asked to explain hostile text could still be misled in its prose; it still has no tool |
| Privilege escalation, token fallback | each capability names its identity; a missing identity fails closed; backend permission is checked at admission and again by the route; principal can only be narrowed | p85, p80, p88 | static tokens are shared credentials, not individuals |
| Budget exhaustion, tool chains | per-capability and per-subject rate, cooldown, concurrency; results capped | p86, p88, p89 | counters are in memory and per process |
| Governance failure | every gate exception is a denial; no evidence ⇒ no dispatch | p86 | none known |
| Replay or fake completion to suspend the service | terminal state only for the server-observed integrity breach; replays are plain denials | p86 | none known |
| Sensitive data in the ledger | code-shaped values only, digests and counts, no free text, arguments, prompts or rows | p86, p88, p89 | digests of low-entropy arguments could be guessed offline |
| New route becomes assistant-reachable | registry is the only executable set; digest pinned; the state-changing HTTP surface is pinned by a Phase 7 test | p85, T-18 | the digest is a deployment control, not a signature |

Honest limits: prompt injection is contained, not eliminated. The backend cannot force a client to call admit first; control rests on the single dispatcher (static tests) and the unchanged backend permission checks. The local JSONL ledger is hash-chained tamper evidence, not externally immutable storage; immudb replication was not exercised.
