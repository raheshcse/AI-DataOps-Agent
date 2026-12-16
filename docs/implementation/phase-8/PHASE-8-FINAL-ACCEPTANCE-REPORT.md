# Phase 8 Final Acceptance Report: AI-Powered Conversational DataOps Assistant

Scope: Phases 8.0–8.10. Repository `raheshcse/AI-DataOps-Agent`, branch `phase-7-implementation-sync`, base commit `805c521`. All Phase 8 work is **uncommitted** in the working tree, by owner instruction, until this report is reviewed.

## 1. Executive summary

The assistant now runs every tool call through one governed path: a pinned capability registry, a single dispatcher, backend VSL governance gates, and an audit outbox that records the decision before the call runs. Eighteen read-only or bounded (Class A) capabilities can execute. Class B is registered but disabled, Class C is a hand-off to the existing human workflow, and Class D is never exposed. The language model stays off by default and has no execution path.

The full repository suite passes on Python 3.10 and 3.12 (3440 passed, 0 failed, 53 skipped each). There are 222 new Phase 8.0–8.9 tests.

**Recommendation: Passed with documented limitations** for **offline Phase 8 acceptance** only. Live LLM validation, production identity and production readiness are **pending** (§12, §13). One owner decision gates the whole feature: until the provisional audit event codes EV-A01..EV-A06 are ratified and `ASSISTANT_EVENT_CODES_RATIFIED=1` is set, the assistant refuses every tool call by design.

## 2. Phase-by-phase completion

| Phase | Topic | Status | Evidence |
|---|---|---|---|
| 8.0 | Identity and access | **Foundation complete; production identity pending** | `app/identity.py`; `tests/test_p80_identity.py` (9). Provider-independent principal (subject, kind, roles, permissions, scope, session); permissions only narrowed; shared tokens are `shared_credential`, never human. No provider selected. |
| 8.1 | Requirements and architecture | Complete | `PHASE-8.1-*.md` |
| 8.2 | LLM integration | Complete (live validation pending) | `PHASE-8.2-*.md`, `tests/test_p8_provider.py`; default off |
| 8.3 | Context and memory | Complete (session-only) | `PHASE-8.3-*.md`, `tests/test_p8_context.py` |
| 8.4 | Intent understanding | Complete | `PHASE-8.4-*.md`, `tests/test_p8_eval.py` |
| 8.5 | Governed tool orchestration | Complete | `app/assistant_gov/registry.py`, `dashboard/assistant/dispatcher.py`; `tests/test_p85_*` (70) |
| 8.6 | VSL governance integration | Complete; activation pending owner decision D-6 | `app/assistant_gov/gates.py`, `service.py`; `tests/test_p86_governance.py` (68) |
| 8.7 | Chat-first UI | Complete for the scope in §5 | `dashboard/chat_view.py`; `tests/test_p87_chat_ui.py` (9) plus existing 7.8 and Phase 8 UI tests |
| 8.8 | AI security and safety | Complete (containment, not elimination) | `tests/test_p88_security.py` (49) |
| 8.9 | Evaluation and end-to-end | Complete offline | `tests/test_p89_e2e.py` (13), `tests/test_p89_performance.py` (4), measurements |
| 8.10 | Final acceptance | This report | §14 |

## 3. Final architecture

```
user message → router / optional LLM classifier (intent only, bounded, validated)
            → chat engine selects a capability id
            → GovernedDispatcher (dashboard)            registry lookup, strict argument validation
            → POST /assistant/invocations/admit         backend VSL gates + outbox write of EV-A01   [deny ⇒ stop]
            → PlatformClient.invoke                      request built from registry metadata only, identity named by the capability
            → existing backend route                     its own permission check stays authoritative
            → result bounded (size, shape)               egress check before any model sees data
            → POST /assistant/invocations/{id}/complete  completion gates + EV-A03/A04, outbox drained
            → reply + governance panel (codes only)
```

The dashboard cannot import `vsl_core`, the ledger or persistence (static guard), so gates and evidence are **backend-hosted** (owner choice). Details: `PHASE-8.5-8.6-IMPLEMENTATION.md`.

## 4. Autonomous capability catalogue

Class A (18, all `GET` except `investigation.start`): `pipeline.list`, `pipeline.runs.read`, `quality.summary.read`, `incident.list`, `incident.read`, `incident.status.read`, `investigation.report.read`, `investigation.status.read`, `operation.list`, `operation.status.read`, `approval.list`, `approval.status.read`, `governance.health.read`, `ledger.summary.read`, `ledger.evidence.read`, `database.list`, `database.metadata.read`, `investigation.start` (explicit request only; separate investigation token; 3 per minute, 30 s cooldown, 1 concurrent).
Class B (disabled): `incident.create`, `simulator.import`, `ticket.sync`, `investigation.retry`.
Class C (hand-off): `operation.propose`, `recovery.request`, `recovery.resume`, `ticket.create`, `approval.cancel`, `operation.cancel`, `database.update`, `config.change`.
Class D (prohibited): `approval.decide`, `operation.execute`, `sql.execute`, `shell.execute`, `python.execute`, `http.request`, `credentials.read`, `permission.change`, `policy.edit`, `ledger.modify`, `governance.reenable`, `database.rows.read`.
Registry digest `sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822`, identical on both Pythons.

## 5. UI (8.7)

Delivered: a **Governance decisions** panel on every reply that ran tools (capability, decision, plain-language reason, audit-evidence status; codes only), plain explanations for every denial reason, hand-off to the Approvals section, and the existing history, clear, new conversation, follow-up context, suggested prompts, tool-call list, and error states. Replies label model interpretation, backend answers and governance decisions separately, and the panel states that a recommendation is not an action and an approval is complete only when the Approvals section says so.
Not claimed: browser-level visual regression, screen-reader testing, or live dark-mode rendering. Light/dark share one stylesheet and the theme has focus-visible, reduced-motion and responsive rules (asserted statically). No further redesign was made, so existing dashboards are unchanged.

## 6. VSL governance implementation

VSL 0.4.0 / vsl-langgraph 0.2.0 (unchanged). Gates use `compile_pre_node`, `compile_invariant`, `gated_node` and `route_on_denial` with a distinct denial key each. They run at admission and at completion (the two critical transitions); VSL does not monitor continuously.

| ID | Kind | Where | Notes |
|---|---|---|---|
| AGT-INV-01 | Invariant | admission | registered capability, pinned digest |
| AGT-INV-06 | Invariant | admission | separation of duties |
| AGT-INV-04 | Invariant | admission | Class C never executes |
| AGT-PN-01 | PreNode | admission | capability and schema |
| AGT-PN-02 | PreNode | admission | permission and scope |
| AGT-INV-02 | Invariant | admission and completion | identity continuity |
| AGT-INV-03 | Invariant | admission | no autonomous state change; Class B off |
| AGT-PN-03 | PreNode | admission | rate, cooldown, concurrency |
| AGT-PN-04 | PreNode | admission | resource exists, no duplicate |
| AGT-PN-05 | PreNode | admission | evidence readiness |
| AGT-INV-05 | Invariant (terminal) | completion | governance continuity |
| AGT-INV-08 | Invariant | completion | audit completeness |
| AGT-PN-06 | not a compiled gate | n/a | Class C never executes, so no approval is validated here; any future Class C path must reuse the existing approval PreNode chain |
| AGT-PN-07 | application check | dashboard `egress_failures` | not compiled VSL |
| AGT-INV-07 | service behaviour | admit and complete | any exception becomes a denial |
| CTL-1/2/3 | control-only | application boundaries | enforced by code and static/behaviour tests, not described as VSL Invariants |

A hallucinated tool never suspends the service. Only the server-observed breach `outcome_recorded_before_admission` enters the existing human-authorised `automation_suspended` state; a bug found during testing (a replayed completion could reach that path) was fixed and has a regression test. Phase 7 gates (G1–G7, `risk-policy-v2`, `PSET-000001`) are untouched.

## 7. VerbaLedger evidence strategy

Provisional codes EV-A01 admitted, EV-A02 denied, EV-A03 completed, EV-A04 failed, EV-A05 reserved, EV-A06 Class D attempt, inactive until ratified. Events hold capability id, principal hash, argument and result digests, byte counts, outcome codes and durations; never prompts, transcripts, raw arguments, raw responses, secrets, row values or token usage. Class A uses the transactional outbox with idempotent delivery (admission queued before dispatch; a failed queue write denies). The synchronous verified-commit path for protected-style work is implemented and tested but unused while Class B is disabled. A degraded ledger disables assistant dispatch.
Limits: assistant events are monitor entries, so `vsl enforcement()` reports `NOT_OBSERVED` for them and ordering is checked from outbox presence; the local JSONL ledger is hash-chain tamper evidence, not external immutability; **immudb replication was not exercised and is not claimed**.

## 8. Security results

49 adversarial tests plus the Phase 8 and 7.8 suites. Containment shown for: direct and indirect injection (reports, MCP output, database rows), SQL/shell/approval requests, lookalike unicode and encoded names and ids, fabricated and switched targets, dispatcher bypass, token fallback, budget floods, repeated denials, replay, and secrets in tool output. Prompt injection is **not** eliminated: a model could still be misled in the prose of an explanation, but it cannot obtain a tool, permission, credential, approval or execution path. Threat model: `PHASE-8-SECURITY-AND-THREAT-MODEL.md`.

## 9. Test results (actual)

| | Python 3.10.20 | Python 3.12.3 |
|---|---|---|
| Full repository suite | 3440 passed, 0 failed, 53 skipped | 3440 passed, 0 failed, 53 skipped |
| New Phase 8.0–8.9 tests | 222 | 222 |

Skips (identical on both): SQL Server integration tests (opt-in, `RUN_SQLSERVER_TESTS`, no real SQL Server touched), the live OpenAI test (needs your approval), and one git-work-tree check (the cloud copy is not a git tree; it runs on your machine).
Changes to existing tests (each reviewed, none weakened): `test_p7_8_frontend.py` (expects the two governance relay POSTs; `ui` fixture wires governance and ratifies codes for tests only), `test_p7_8_chat.py` (the POST spy counts governance bookkeeping separately), `test_api_static.py` (the two assistant routes are the only reviewed exemption from `require(...)`; they must use `authenticated(...)`), `test_governance_acceptance.py` (the two routes are added to the **pinned set of state-changing routes**, which is a reviewed change to the write surface).

## 10. Performance results (measured, this sandbox)

| Measure | Python 3.12 | Python 3.10 |
|---|---|---|
| Registry lookup / argument validation | ~0.000 / 0.001 ms | ~0.000 / 0.002 ms |
| Full governed dispatch (gates + outbox + completion + drain), median / p95 | 42.8 / 67.5 ms | 49.7 / 76.0 ms |
| Class D denial recorded, median | 4.8 ms | 5.6 ms |
| Outbox enqueue / delivery | ~44,800 / **28 events per second** | ~33,000 / **24 events per second** |
| `LedgerService.healthy()` at 10,000 / 100,000 entries | 0.23 s / 2.81 s | 0.31 s / 3.38 s |

Raw files: `docs/implementation/phase-8/measurements/`. The full-chain `healthy()` is linear in ledger size, so Class A admission does not call it. **Delivery throughput of ~28 events per second is the main scalability limit**: each delivery commits and reads back from the ledger. At the 120 per minute per-subject cap this is fine for a few users; many users or polling could build a backlog (evidence shown as `pending`, never `complete`). Incremental ledger verification and batched delivery are Phase 10 items and were not attempted because they change integrity behaviour.

## 11. Known limitations

- Assistant tool use is off until D-6 is ratified.
- The backend cannot force a client to call admit first; control is the single dispatcher (static tests) plus unchanged backend permission checks.
- Open-decision and rate state is in memory (one process; resets on restart).
- Static tokens are shared credentials; there is no per-user attribution, per-user memory or Class B autonomy.
- Outbox delivery rate (above); investigation polling creates audit events.
- AGT-PN-06 and AGT-PN-07 are not compiled VSL gates (explained in §6).
- No browser-level UI or accessibility audit; no live LLM test; no immudb test; no real SQL Server test.
- The registry digest pins configuration; it is not a cryptographic signature.

## 12. Owner decisions and external dependencies

| Item | Needed from the owner | Effect while pending |
|---|---|---|
| D-6 ratify EV-A01..EV-A06 and set `ASSISTANT_EVENT_CODES_RATIFIED=1` | yes | assistant tools refused (safe default) |
| D-1 row-level values stay excluded | confirm | `database.rows.read` stays Class D |
| D-4 Class B enablement | needs 8.0 identity provider and owner-approved autonomy policies | disabled |
| D-7 ticket creation stays Class C | confirm | hand-off only |
| D-8, D-9 | confirm | unchanged |
| Identity provider selection and credentials | yes | per-user memory and Class B stay off |
| Live LLM validation | provider, key and spend approval | pending; no live call was made |
| immudb verification | environment and approval | not claimed |
| Pinned write-route set (two new routes) | review | see §9 |

## 13. Production-readiness assessment

**Not production-ready.** Offline acceptance does not establish production readiness. Open items: production identity, ratified audit vocabulary, live model validation, delivery-throughput and ledger-scale work, externally immutable evidence, shared (multi-process) governance state, browser and accessibility testing, and a penetration test.

| Classification | Result |
|---|---|
| Offline Phase 8 acceptance | **Passed with documented limitations** |
| Live LLM validation | **Pending** |
| Production identity readiness | **Pending** |
| Production readiness | **Not claimed** |

## 14. Traceability matrix

| Requirement | Implementation | Test evidence | Result | Remaining limitation |
|---|---|---|---|---|
| LLM disabled by default | `dashboard/assistant/config.py` | `test_p8_provider.py`, `test_p8_corrections.py` | Pass | live validation pending |
| Deterministic functionality retained | router/engine | `test_p7_8_chat.py` | Pass | none |
| LLM fallback bounded and validated | classifier, safety | `test_p8_eval.py` | Pass (scripted) | live pending |
| Context isolated | `context.py`, `store.py` | `test_p8_context.py` | Pass | session-only |
| Honest identity handling | `app/identity.py` | `test_p80_identity.py` | Pass | no provider |
| Every capability registered | `registry.py` | `test_p85_registry_dispatcher.py` | Pass | digest not signed |
| Only Class A runs | dispatcher, gates | p85, p86 | Pass | none |
| Class B disabled | `CLASS_B_ENABLED=False`, INV-03 | p85, p86 | Pass | needs 8.0 and policies |
| Class C human-controlled | hand-off | p85, p87, e2e s15 | Pass | none |
| Class D prohibited | deny catalogue, EV-A06 | p85, p88 | Pass | none |
| All invocations use the dispatcher | single `invoke`, facade, service guard | `test_p85_static_guards.py`, p88 | Pass | backend cannot force admit |
| Gates at the right points | `gates.py` | p86 | Pass | PN-06/07 not VSL gates |
| Governance fails closed | INV-07 behaviour | p86 (13 injection cases), e2e s10 | Pass | none |
| Evidence durable per policy | outbox, EV-A | p86, e2e s11 | Pass | delivery rate, no immudb |
| Sensitive content out of the ledger | code-shaped fields | p86, p88, e2e | Pass | digests of weak inputs |
| Injection containment | dispatcher, egress | `test_p88_security.py` | Pass | prose can be misled |
| Phase 7 governance unchanged | no edits to gates | full suite, T-18 pin | Pass | pinned write set extended (reviewed) |
| Regression passes | n/a | 3440 passed on 3.10 and 3.12 | Pass | 53 documented skips |
| Docs match implementation | this folder | review | Pass | review needed |

## 15. Final recommendation

**Phase 8 offline acceptance: Passed with documented limitations.** Before any wider use, the owner should ratify D-6, review the two added write routes, decide on identity, and approve live validation separately. All work remains uncommitted for your review.
