# Milestone 7.8 addendum: seven sections and the conversational DataOps Assistant

## What changed
The ten-section dashboard became the approved seven-section product. Nothing was deleted: each earlier screen is a view.

| Section | Contents |
|---|---|
| Overview | unchanged |
| **DataOps Assistant** | views: **Conversation** (new), Tools and pipelines, Execution history, Results and reports, Governance agent |
| **Operations Monitor** | views: Execution, Verification |
| Approvals | unchanged (decision and cancel relays with the approver's own token) |
| **Governed Actions & Audit** | exactly two views: Action Monitor, VerbaLedger Explorer |
| Environments | unchanged |
| Settings | unchanged |

Old deep links (`?section=dataops|verba|governance|execution|verification|ledger`) still work and open the matching view.
The sidebar and header are unchanged apart from the new labels.

## How the assistant works, honestly
There is **no chat endpoint, no streaming endpoint, no language model and no endpoint that runs an ad-hoc tool** in the platform.
So the assistant does not generate answers. `dashboard/chat_router.py` maps a message, deterministically, to one of a fixed set
of questions; `dashboard/chat_engine.py` calls the real read-only `/api/v1` endpoints for it and builds the answer only from
what they return. Every reply lists the exact backend calls made and whether each succeeded. Failures (403, 404, 409, timeout)
are shown as such, never as empty data.

Supported questions (the suggested prompts are generated from this same table): pipelines, runs and failures, data-quality
summary, incidents, one incident, **investigate incident `<id>`**, an incident report, operations, one operation, pending
approvals, governance status, ledger summary, data sources.

* **Loading, not streaming.** A status panel shows each step (interpretation, calls, investigation polling), then the answer.
* **Investigations** use the existing `POST /incidents/{id}/investigations` (202, background, `investigation:run`), polled via
  `GET /investigations/{id}`. If it is still running after the wait, the assistant says so and does not guess a result. A 409 is
  reported, a 403 is reported (the default platform token is read-only, so it is refused), and a timeout is "outcome unknown":
  the request is never retried. An incident id is accepted only if the backend listed it.
* **Eight stages are kept apart**: investigation in progress, recommendation, awaiting authorisation, human approval, execution,
  executed, verified, failed or uncertain. The stage comes from the backend's operation record. "Verified" requires state
  SUCCEEDED and a passing verification status; a SUCCEEDED operation without one is shown as "executed, not verified".
  A recommendation never advances any stage.
* **Result cards**: Markdown, key/value cards, expandable tables, notices, copy-response (plain text), tool-call indicators.
  No SQL is generated, so there is no SQL to highlight or copy; fenced code in a reply would use Streamlit's highlighted block.
* **Conversation history** lives in the browser session only (no server-side store exists). The screen says so.

## Governance boundary
The assistant cannot execute, approve, reject, propose, cancel or verify. SQL text is refused, and a request to change
something ("fix", "re-run", "approve") is refused with a pointer to the Approvals section; the router has no intent that
could perform it, and tests assert no state-changing request is sent. The Open button only navigates. The client now has
**four** state-changing calls (decision, cancel approval, cancel operation, start investigation); a test pins that exact set
and that the only `/incidents` POST is the investigation start.

## Limits
No conversational memory beyond the browser session; no free-form analysis or SQL; no ad-hoc MCP tool calls (needs a backend
route); no incident creation from chat (`incident:create` exists, not exposed here); real writes and verification remain
disabled pending F1 to F4 and D12.

## Tests
`tests/test_p7_8_chat.py` submits real messages through the real app over the real API (read answers, SQL refusal, action
refusal, pending-approval honesty, a real investigation, a 403 refusal, new conversation, deep links) plus pure router tests.
