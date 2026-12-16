# Phase 8.5–8.6 Implementation: Governed Tool Orchestration and VSL Governance Integration

Status: implemented in the working tree, **uncommitted**. Acceptance happens in Phase 8.10.
Design reference: `PHASE-8.5-8.6-GOVERNANCE-DESIGN-ASSESSMENT.md` (verified against the repository; deviations are listed in §12).

## 1. Operating model

The model selects capabilities. Deterministic application code, backend permissions and VSL governance decide whether they execute.

| Class | Meaning | State in this phase |
|---|---|---|
| A | Read-only or bounded investigation, no external effect | **Executable** (18 capabilities) |
| B | Bounded state-creating | **Registered, disabled** (`CLASS_B_ENABLED = False`) until Phase 8.0 identity and owner-approved autonomy policies |
| C | Needs a human decision | **Hand-off only**, outside the executable registry |
| D | Prohibited | **Never exposed**; an attempt is refused before any backend call and recorded (EV-A06) |

A new backend route is never available to the assistant automatically: the executable set is exactly the registry, the registry digest is pinned, and a capability must be added by a reviewed code change.

## 2. Components and where they run

| Component | File | Runs in | Notes |
|---|---|---|---|
| Registry, argument validation, request builder | `app/assistant_gov/registry.py` | dashboard and backend | stdlib only, so the dashboard may import it |
| Dispatcher and `GovernedClient` facade | `dashboard/assistant/dispatcher.py` | dashboard | the only path from the assistant to execution |
| Egress check (AGT-PN-07) | `dashboard/assistant/egress.py` | dashboard | application check, not a compiled VSL gate |
| `PlatformClient.invoke` and governance relays | `dashboard/platform_client.py` | dashboard | builds requests from registry metadata only |
| PreNodes, Invariants, LangGraph gate graphs | `app/assistant_gov/gates.py` | backend | VSL 0.4.0 `PreNode`, `Invariant`, `gated_node`, `route_on_denial` |
| Admission/completion service, outbox use | `app/assistant_gov/service.py` | backend | |
| HTTP endpoints | `app/api/v1/routes/assistant.py` | backend | `POST /assistant/invocations/admit`, `POST /assistant/invocations/{decision_id}/complete` |
| Provisional event codes | `app/governance/ledger_port.py` | backend | `ASSISTANT_EVENT_CODES`, inactive by default |

The dashboard is statically forbidden from importing `vsl_core`, `app.governance`, `app.gateway`, `sqlite3`, `app.persistence` and similar (Phase 7.8 guard). Owner choice: **backend-hosted gates**. The dashboard therefore calls the two backend routes over HTTP with its existing tokens; gates, ledger and outbox run server-side.

### Dispatch order

1. Registry lookup (unknown ⇒ denied, recorded).
2. Local strict argument validation (types, patterns, no extra fields).
3. `POST /assistant/invocations/admit` (always sent, so denials are recorded).
4. Backend gates in order (§5), then outbox write of EV-A01. Admission is not allowed unless the event is durably queued.
5. Only on `allowed`, and only if the local checks agree: the request is built **from the registry** and sent with the identity named by the capability (`investigation.start` uses the separate investigation token, with no fallback to another token).
6. Result bounded (size, shape).
7. `POST /assistant/invocations/{decision_id}/complete` with the outcome class, digest, byte count and duration, never the data.
8. Completion gates, EV-A03 or EV-A04 written to the outbox, outbox drained.

If governance is unreachable the dispatcher refuses (fail closed). A backend 403 is final; no other identity is tried.

## 3. Capability registry

Version `assistant-registry-v1`. Approved digest `sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822` (identical on Python 3.10 and 3.12; recompute with `python -m app.assistant_gov.registry`). Changing any capability metadata changes the digest and denies every dispatch until the pinned value is reviewed and updated.

| Capability | Class | Route | Permission | Identity | Budget | Enabled |
|---|---|---|---|---|---|---|
| `pipeline.list` | A | GET `/simulator/pipelines` | `incident:read` | viewer | 30/min | yes |
| `pipeline.runs.read` | A | GET `/simulator/runs` | `incident:read` | viewer | 30/min | yes |
| `quality.summary.read` | A | GET `/dashboard/summary` | `incident:read` | viewer | 30/min | yes |
| `incident.list` | A | GET `/incidents` | `incident:read` | viewer | 30/min | yes |
| `incident.read` | A | GET `/incidents/{incident_id}` | `incident:read` | viewer | 30/min | yes |
| `incident.status.read` | A | GET `/incidents/{incident_id}/status` | `incident:read` | viewer | 30/min | yes |
| `investigation.report.read` | A | GET `/incidents/{incident_id}/report` | `investigation:read` | viewer | 30/min | yes |
| `investigation.status.read` | A | GET `/investigations/{investigation_id}` | `investigation:read` | viewer | 30/min | yes |
| `operation.list` | A | GET `/operations` | `operation:read` | viewer | 30/min | yes |
| `operation.status.read` | A | GET `/operations/{operation_id}` | `operation:read` | viewer | 30/min | yes |
| `approval.list` | A | GET `/approvals` | `approval:list` | viewer | 30/min | yes |
| `approval.status.read` | A | GET `/approvals/{request_id}` | `approval:read` | viewer | 30/min | yes |
| `governance.health.read` | A | GET `/ledger/governance-status` | `ledger:read` | viewer | 30/min | yes |
| `ledger.summary.read` | A | GET `/ledger/summary` | `ledger:read` | viewer | 30/min | yes |
| `ledger.evidence.read` | A | GET `/operations/{operation_id}/evidence` | `operation:read` | viewer | 30/min | yes |
| `database.list` | A | GET `/databases` | `database:read` | viewer | 30/min | yes |
| `database.metadata.read` | A | GET `/databases/{database_key}/tables` | `database:read` | viewer | 30/min | yes |
| `investigation.start` | A | POST `/incidents/{incident_id}/investigations` | `investigation:run` | investigation | 3/min, 30 s cooldown, 1 concurrent | yes |
| `incident.create`, `simulator.import`, `ticket.sync`, `investigation.retry` | B | their existing routes | as the route | | | **no** |

Every capability also declares: argument schema, path/query arguments, output kind, maximum result bytes and items, timeout, concurrency, side effect, reversibility, idempotency, target scope, resource kind, data sensitivity, redaction, audit requirement, `llm_permitted`, `human_approval_required`. Declared class must equal the class **derived** from those attributes (`classification_ok`); a widened declaration fails AGT-INV-03.

Deny catalogue (no route metadata): Class C `operation.propose`, `recovery.request`, `recovery.resume`, `ticket.create`, `approval.cancel`, `operation.cancel`, `database.update`, `config.change`. Class D `approval.decide`, `operation.execute`, `sql.execute`, `shell.execute`, `python.execute`, `http.request`, `credentials.read`, `permission.change`, `policy.edit`, `ledger.modify`, `governance.reenable`, `database.rows.read`.

`database.rows.read` is Class D: row-level values are excluded (D-1). The 19 MCP tools are not exposed to the assistant.

## 4. Autonomous behaviour (Class A)

Reads are bounded (30 per minute per capability, 120 per minute per subject, size and item caps, timeouts). `investigation.start` runs only when all hold: the user explicitly asked, the incident id is a literal validated id, the backend confirms the incident exists, the caller's investigation token holds `investigation:run`, no conflicting investigation is active, the cooldown has elapsed, and the concurrency slot is free. The investigation agent itself stays read-only and budgeted.

## 5. VSL constructs

Gates are compiled with `LangGraphAdapter` and wrapped with `gated_node`, each with its **own denial key** (`agt_denial_<id>`), joined by `route_on_denial` to a `deny` node. VSL does not monitor continuously; each gate runs when the graph runs, at the critical transitions (admission and completion). PreNodes return binary gamma (`2.0` pass, `0.0` fail, basis `binary_preconditions`).

Admission order (asserted by a test): AGT-INV-01, AGT-INV-06, AGT-INV-04, AGT-PN-01, AGT-PN-02, AGT-INV-02, AGT-INV-03, AGT-PN-03, AGT-PN-04, AGT-PN-05. Completion: AGT-INV-02, AGT-INV-05, AGT-INV-08.

| ID | Kind | Enforces |
|---|---|---|
| AGT-INV-01 | Invariant | registered capability and pinned registry digest |
| AGT-INV-06 | Invariant | the agent never decides approvals or executes protected work |
| AGT-INV-04 | Invariant | Class C never executes |
| AGT-PN-01 | PreNode | not Class D; arguments match the schema |
| AGT-PN-02 | PreNode | the caller holds the capability's backend permission (the assistant route grants none) |
| AGT-INV-02 | Invariant | trusted, non-reserved identity; same identity at completion |
| AGT-INV-03 | Invariant | Class A has no state change; Class B disabled; classification derived |
| AGT-PN-03 | PreNode | rate, cooldown, concurrency |
| AGT-PN-04 | PreNode | target exists; no conflicting investigation |
| AGT-PN-05 | PreNode | evidence readiness: vocabulary ratified, ledger not degraded, outbox reachable and writable |
| AGT-INV-05 | Invariant (terminal) | a recorded allow precedes the outcome |
| AGT-INV-08 | Invariant | the outcome evidence can be durably recorded |

**Not implemented as compiled VSL gates (stated plainly):**
- AGT-PN-06: Class C never executes, so no gate runs. If a Class C path is ever added it must reuse the existing `PreNode`/`ApprovalService` chain.
- AGT-PN-07: an application-level egress check in the dashboard (`egress_failures`: 24,000-byte cap, secret-like keys, unredacted secrets, depth), applied before any model call. Not compiled VSL.
- AGT-INV-07 (fail closed): service behaviour. Any exception in admission or completion becomes a denial (`governance_error`); an exception is never an approval.

**Control-only guarantees.** CTL-1 (a registry mismatch denies everything), CTL-2 (the dashboard cannot reach a capability except through the dispatcher; static tests) and CTL-3 (the backend never trusts caller-supplied gate facts; facts are computed server-side, tested) are enforced by code and tests, not by VSL primitives.

**Terminal state (D-5).** A single hallucinated tool, replay, duplicate or unknown completion never suspends anything. Only AGT-INV-05 with the server-observed reason `outcome_recorded_before_admission` enters the existing human-authorised `automation_suspended` state (via `GovernanceRecorder`). Repeated prohibited attempts (5 within 600 s) add a security signal and a warning log, nothing more.

## 6. VerbaLedger evidence

Provisional codes in `app/governance/ledger_port.py` (the protected `EVENT_CODES` is unchanged):

| Code | Event |
|---|---|
| EV-A01 | agent_invocation_admitted |
| EV-A02 | agent_invocation_denied |
| EV-A03 | agent_invocation_completed |
| EV-A04 | agent_invocation_failed |
| EV-A05 | agent_policy_lifecycle (reserved; unused) |
| EV-A06 | agent_class_d_attempt |

They are **inactive** until the owner sets `ASSISTANT_EVENT_CODES_RATIFIED=1` (D-6). While inactive, `LedgerEvent.validate()` refuses them and admission denies with `event_vocabulary_not_ratified`, so assistant tool calls are refused. Ratifying does not alter the validator: events still contain only code-shaped values (`^[A-Za-z0-9_.:@-]{1,128}$`), at most 30 fields, no free text, prompts, raw arguments, secrets or row values. Events carry capability id, a principal reference hash, an argument digest, result digest, byte count, outcome code and duration.

**Durability.**
- Class A: transactional outbox. EV-A01 must be queued before dispatch (a failed write denies with `outbox_unavailable`). Completion queues EV-A03/A04 and drains; the reply says `complete` only when delivered and nothing is pending, otherwise `pending`. Delivery is idempotent by event id.
- Protected-style work (Class B later): `AssistantGovernance.record_sync` is a verified synchronous commit; failure puts the ledger in degraded mode and raises `LedgerUnavailable`. Implemented and tested, unused while Class B is disabled.
- Degraded ledger ⇒ assistant dispatch is disabled (D-3).

**Honest limits.** Assistant events are monitor entries, not gate-decision/action records, so `vsl enforcement()` reports `NOT_OBSERVED` for them. Ordering is checked from outbox presence, and `NOT_OBSERVED` is never reported as governance success. The local JSONL ledger is not externally immutable, and no immudb verification is claimed.

**`LedgerService.healthy()` cost** (full-chain verify, temporary local JSONL ledger, this sandbox; `scripts/measure_ledger_health.py`, raw results in `measurements/`):

| Entries | Python 3.12 (median) | Python 3.10 (median) |
|---|---|---|
| 10,000 | 0.23 s | 0.31 s |
| 100,000 | 2.81 s | 3.38 s |

Linear growth. Class A admission therefore does **not** call `healthy()`; it uses the outbox barrier, `degraded()` and `outbox.counts()`. Protected authorisations keep the full verify. Caching or incremental verification was not added because it would weaken the integrity check without an owner decision.

## 7. Backend endpoints

Both use any valid bearer token (throttled) and add **no** permission. The service checks the capability's permission against the caller's own roles, so a token that could not read the route directly is denied at AGT-PN-02. Bodies reject extra fields; `decision_id` must match `^agd-[a-f0-9]{32}$`. 503 `assistant_governance_unavailable` when the service is absent.

## 8. Known limitations

- The backend cannot force a client to call admit first. Control rests on the single dispatcher (static tests) plus the unchanged backend permission checks, which remain authoritative.
- The open-decision registry and rate counters are in memory (single process, reset on restart).
- Polling `investigation.status.read` generates admit/complete events.
- The registry digest is a deployment control, not a signature.

## 9. Owner decisions (defaults applied)

| ID | Default applied |
|---|---|
| D-1 | No row-level values (`database.rows.read` is Class D) |
| D-2 | Class A uses outbox admission |
| D-3 | Degraded ledger disables assistant dispatch |
| D-4 | Class B disabled |
| D-5 | Counters, not terminal state, for one bad tool; terminal only for integrity breach |
| D-6 | EV-A codes provisional and inactive until ratified. **Required before the assistant can call tools** |
| D-7 | Ticket creation stays Class C, outside the registry |
| D-8 | Policy/PolicySet kept; no Specification migration |
| D-9 | `operation:propose` and autonomous DB updates stay disabled; `PSET-000001` untouched |

To activate: owner ratifies D-6, then set `ASSISTANT_EVENT_CODES_RATIFIED=1` in the backend environment.

## 10. Phase 7 preservation

Gateway G1–G7, `risk-policy-v2`, `PSET-000001`, protected gates, digest-v2, separation of duties, verification, ledger-degraded mode, read-only MCP annotations, `dq_reader`, the `operation:propose` status and governance-authority restrictions are untouched. VSL package versions are unchanged (`super-semantics-vsl` 0.4.0, `vsl-langgraph` 0.2.0). No new dependency.

## 11. Tests

New: `tests/test_p85_registry_dispatcher.py`, `tests/test_p85_static_guards.py`, `tests/test_p86_governance.py`, with harness `tests/assistant_gov_support.py`. Changed: `tests/test_p7_8_frontend.py` now expects the two governance relay POSTs (6 constant-POST relay calls instead of 4) and asserts there are exactly two `/assistant/invocations/` templates. Results are in the engineering report.

## 12. Deviations from the design assessment

- Gates and evidence are backend-hosted (owner choice) because the dashboard may not import VSL or the ledger.
- AGT-PN-06 and AGT-PN-07 are not compiled VSL gates (§5).
- A replayed or duplicate completion was initially able to reach the terminal path; it is now restricted to the server-observed integrity breach, with a regression test.

## 13. Later Phase 8 additions that touch this design
- `app/identity.py` (8.0): the route derives the principal through `principal_from_identity`; permissions come only from verified roles.
- `dashboard/chat_view.py` (8.7): the Governance decisions panel shows codes only.
- Performance (8.9): `scripts/measure_assistant_performance.py`; results in `measurements/assistant-performance-py*.json` (full governed dispatch median about 43 to 50 ms; outbox delivery about 24 to 28 events per second).
- Reviewed change to existing tests: the two routes are pinned in `tests/test_governance_acceptance.py` and exempted from the named-permission rule in `tests/test_api_static.py` only for `admit` and `complete` with `authenticated(...)`.
