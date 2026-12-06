# Phase 6 — API and service contracts

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 8 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · **8. API and service contracts** · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · [10. Architecture diagrams](PHASE-6-ARCHITECTURE-DIAGRAMS.md) · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** Workstream 7. Proposed API and service contracts for the operation and approval lifecycle. They are **design candidates, not claims about existing routes**. Existing routes are marked. Nothing is implemented.

---

## 1. Conventions (Existing, V-31, V-32)

* Routes live under the mounted `/api/v1` application. Every route below is relative to it.
* Authentication is the bearer token (V-17). The caller's identity and roles come only from the verified token (ID-01).
* Request bodies are closed (`Strict`). Unknown fields are refused with 422.
* Errors use `{error:{code, message, request_id, details}}`. Codes below are proposed `code` values. `details.reason` carries the closed reason code, as the existing decision route does.
* Lists use `Page{items,total,limit,offset}` with `limit` 1 to 100 and `offset` 0 to 10000.
* Mutating routes take `Idempotency-Key` (16 to 64 characters, URL-safe). The same key from the same caller on the same route within 48 hours returns the original response with header `Idempotent-Replay: true`. A different body under the same key is `409 idempotency_conflict`.
* Times are UTC `YYYY-MM-DDTHH:MM:SSZ`.

## 2. Endpoint index

| ID | Method and route | Purpose | Status |
|---|---|---|---|
| E01 | `POST /operations` | Create an operation proposal | New |
| E02 | `GET /operations/{operation_id}` | Retrieve an operation | New |
| E03 | `GET /operations` | List operations | New |
| E04 | `GET /operations/{operation_id}/approval` | Retrieve the approval request of an operation | New |
| E05 | `GET /approvals` | List pending approvals (queue) | New (no list route exists, V-15) |
| E06 | `GET /approvals/{request_id}` | Retrieve an approval request | **Existing**, response extended |
| E07 | `POST /approvals/{request_id}/decision` | Approve or reject | **Existing**, behaviour extended for v2 |
| E08 | `POST /approvals/{request_id}/cancel` | Cancel an approval request | New (service method exists, V-12) |
| E09 | `POST /operations/{operation_id}/cancel` | Cancel an operation before execution | New |
| E10 | `GET /operations/{operation_id}/execution` | Execution status | New |
| E11 | `GET /operations/{operation_id}/verification` | Verification results | New |
| E12 | `GET /operations/{operation_id}/evidence` | Operation evidence and receipts | New |
| E13 | `POST /operations/{operation_id}/reconcile` | Resolve an UNCERTAIN operation | New (service method exists, V-11) |

There is **no endpoint that creates an approval request**. It is an internal Gateway call (document 1 AP-R01). Approve and reject are one route with `decision` (E07), as today, so there is one authorisation path to test, not two.

## 3. Shared schemas

| Schema | Fields |
|---|---|
| `ProposalIn` | `action_type` (closed catalogue), `incident_id` (optional), `investigation_id`, `target` `{environment_id, database, schema, table}`, `scope` `{permitted_fields[], key_columns[], keys[]}`, `parameters` (typed per action, `new_values`), `evidence_refs[]` (at most 20), `reason` (at most 500). **No other fields** |
| `OperationOut` | `operation_id`, `kind`, `action_type`, `state`, `state_reason`, `version`, `risk_class`, `risk_rule`, `policy_set_version`, `environment` `{id, class}`, `target`, `scope_summary`, `requested_by`, `on_behalf_of`, `approval_request_id`, `approval_status`, `execution_status`, `verification_status`, `uncertain_kind`, `ledger_commit_state`, `created_at`, `updated_at`, `expires_at`, `links` |
| `ApprovalV2Out` | Existing `ApprovalOut` fields (V-15) plus `operation_id`, `digest_version`, `risk_class`, `policy_set_version`, `requested_on_behalf_of`, `environment`, `expected_before_summary`, `seconds_remaining`, `can_decide` (display hint only) |
| `DecisionIn` | Existing: `decision` `approve` or `reject`, `reason` at most 300 (V-31). Header `Idempotency-Key` |
| `DecisionOut` | Existing `approval` plus `operation` (`OperationOut`). `recovery` is present only for the existing recovery path |
| `ReconcileIn` | `outcome` (`effect_absent` or `effect_present`), `reason` (1 to 300), `evidence_ack` (boolean, must be true) |
| `EvidenceOut` | `operation_id`, `events[]` `{event, entry_id, receipt, committed_at, caused_by}`, `outbox_pending` (count), `ledger_state` |
| Error codes | `unauthenticated` 401, `forbidden` 403, `approval_denied` 403 or 409 with `details.reason`, `operation_not_found` 404, `approval_not_found` 404, `invalid_proposal` 422, `invalid_state` 409, `idempotency_conflict` 409, `rate_limited` 429, `ledger_unavailable` 503, `governance_suspended` 503, `approvals_unavailable` 503 (existing) |

## 4. Endpoint specifications

### E01 — Create operation proposal

| Attribute | Specification |
|---|---|
| Method and route | `POST /operations` |
| Authentication | Bearer token. Agent service principal or a human with the permission |
| Permission | `operation:propose` |
| Request schema | `ProposalIn` |
| Response schema | 202 `OperationOut` with state `PROPOSED` or `VALIDATING`. The proposal is evaluated asynchronously. `Location` header points to E02 |
| Validation | Closed schema. Evidence refs resolved and fresh. Catalogue action. Typed parameters. Registry target. Size and key-count caps. Any trusted field is refused with `invalid_proposal` and `details.field` |
| Status codes | 202, 200 (idempotent replay or duplicate open operation), 400, 401, 403, 409, 422, 429, 503 |
| Error responses | `invalid_proposal`, `governance_suspended`, `ledger_unavailable` (the proposal is refused, not queued, while the ledger is degraded) |
| Idempotency | Required `Idempotency-Key`. A second proposal with the same *operation key* while one is open returns the existing operation with 200 |
| Audit | EV-01 committed before the 202 is sent. A refused proposal writes EV-02 with the reason |

### E02 — Retrieve operation

| Attribute | Specification |
|---|---|
| Method and route | `GET /operations/{operation_id}` |
| Authentication | Bearer token |
| Permission | `operation:read` |
| Request schema | None |
| Response schema | 200 `OperationOut` |
| Validation | `operation_id` pattern `op-[0-9a-f]{32}` |
| Status codes | 200, 401, 403, 404 |
| Error responses | `operation_not_found` |
| Idempotency | Safe |
| Audit | None (read). Reads are not ledger events |

### E03 — List operations

| Attribute | Specification |
|---|---|
| Method and route | `GET /operations` |
| Authentication | Bearer token |
| Permission | `operation:read` |
| Request schema | Query: `state`, `incident_id`, `risk_class`, `environment_id`, `requested_by` (own only unless `operation:read` is broad), `limit`, `offset` |
| Response schema | 200 `Page[OperationOut]` |
| Validation | Closed sets for filters. Paging limits (V-32) |
| Status codes | 200, 400, 401, 403 |
| Error responses | `forbidden` |
| Idempotency | Safe |
| Audit | None |

### E04 — Retrieve the approval request of an operation

| Attribute | Specification |
|---|---|
| Method and route | `GET /operations/{operation_id}/approval` |
| Authentication | Bearer token |
| Permission | `approval:read` |
| Request schema | None |
| Response schema | 200 `ApprovalV2Out` |
| Validation | Operation exists |
| Status codes | 200, 401, 403, 404 |
| Error responses | `operation_not_found`, `approval_not_found` |
| Idempotency | Safe |
| Audit | None |

### E05 — List pending approvals

| Attribute | Specification |
|---|---|
| Method and route | `GET /approvals` |
| Authentication | Bearer token |
| Permission | `approval:list` |
| Request schema | Query: `status` (default `pending`), `risk_class`, `environment_id`, `action_type`, `limit`, `offset` |
| Response schema | 200 `Page[ApprovalV2Out]` ordered by `expires_at` |
| Validation | Closed sets. A request past `expires_at` is shown as `expired` (derived, V-28) |
| Status codes | 200, 400, 401, 403 |
| Error responses | `forbidden` |
| Idempotency | Safe |
| Audit | None |

### E06 — Retrieve approval request (existing)

| Attribute | Specification |
|---|---|
| Method and route | `GET /approvals/{request_id}` |
| Authentication | Bearer token |
| Permission | `approval:read` (existing) |
| Request schema | None |
| Response schema | 200 `ApprovalOut` today. Proposed: `ApprovalV2Out` (additive fields only) |
| Validation | `request_id` pattern `apr-[0-9a-f]{32}` |
| Status codes | 200, 401, 403, 404 |
| Error responses | `approval_not_found` (existing) |
| Idempotency | Safe |
| Audit | None |

**Existing.** New fields are additive, so existing clients keep working

### E07 — Approve or reject (existing route, extended)

| Attribute | Specification |
|---|---|
| Method and route | `POST /approvals/{request_id}/decision` |
| Authentication | Bearer token (the caller's own credential is relayed, V-15) |
| Permission | `approval:decide` for the route, plus `recovery:approve:<action>` for the action (existing). Proposed addition: requester-is-not-approver |
| Request schema | `DecisionIn` |
| Response schema | 200 `DecisionOut`. For an operation of kind `database_update` it returns after the decision is stored and `operation.state` is `APPROVED`. It does **not** execute (AP-R05). For the existing recovery path it behaves as today (V-16) |
| Validation | Request id pattern. Approval is `pending` and unexpired. Digest v2 recomputed. Operation is `PENDING_APPROVAL`. Caller is not the requester or `on_behalf_of`. Reason at most 300 |
| Status codes | 200, 400, 401, 403, 404, 409, 410 (expired), 503 |
| Error responses | `approval_denied` with `details.reason`: `not_permitted`, `requester_cannot_approve`, `expired`, `not_pending`, `binding_mismatch`, `ledger_error`, `operation_not_pending` |
| Idempotency | Required `Idempotency-Key`. A replay returns the stored decision. A *different* decision on a decided request is `409 not_pending` |
| Audit | EV-10 for decisions, EV-11 for refusals (existing `approval_attempt_refused`), committed before the response |

**Interaction with D14.** The existing inline execution remains for the two recovery actions

### E08 — Cancel approval request

| Attribute | Specification |
|---|---|
| Method and route | `POST /approvals/{request_id}/cancel` |
| Authentication | Bearer token |
| Permission | `approval:cancel`. Allowed to the requester or a holder of the action's approve permission |
| Request schema | `{reason}` (at most 300) |
| Response schema | 200 `ApprovalV2Out` with status `cancelled` |
| Validation | Status `pending` or `approved` and **no claim reserved** |
| Status codes | 200, 401, 403, 404, 409 |
| Error responses | `not_cancellable` (existing code), `invalid_state` |
| Idempotency | Required `Idempotency-Key`. A second cancel returns the stored result |
| Audit | EV-23 and the existing `approval_cancelled` |

### E09 — Cancel operation

| Attribute | Specification |
|---|---|
| Method and route | `POST /operations/{operation_id}/cancel` |
| Authentication | Bearer token |
| Permission | `approval:cancel` (requester or approver role) |
| Request schema | `{reason}` |
| Response schema | 200 `OperationOut` with state `CANCELLED` |
| Validation | State is one of `PROPOSED`, `VALIDATING`, `AUTHORISED`, `PENDING_APPROVAL`, `APPROVED`. Not after the claim |
| Status codes | 200, 401, 403, 404, 409 |
| Error responses | `invalid_state` |
| Idempotency | Required `Idempotency-Key` |
| Audit | EV-23 |

### E10 — Execution status

| Attribute | Specification |
|---|---|
| Method and route | `GET /operations/{operation_id}/execution` |
| Authentication | Bearer token |
| Permission | `operation:read` |
| Request schema | None |
| Response schema | 200 `{operation_id, state, execution_status, started_at, finished_at, result_code, row_count, uncertain_kind}`. Never a better state than the stored one (LIFE-007) |
| Validation | Operation exists |
| Status codes | 200, 401, 403, 404 |
| Error responses | `operation_not_found` |
| Idempotency | Safe |
| Audit | None |

### E11 — Verification results

| Attribute | Specification |
|---|---|
| Method and route | `GET /operations/{operation_id}/verification` |
| Authentication | Bearer token |
| Permission | `operation:read` |
| Request schema | None |
| Response schema | 200 `{verification_status, verifier_identity_class, checked_at, after_image_digest, checks[] {id, passed}}`. No row values beyond bounded fields |
| Validation | Operation exists |
| Status codes | 200, 401, 403, 404 |
| Error responses | `operation_not_found` |
| Idempotency | Safe |
| Audit | None |

### E12 — Operation evidence

| Attribute | Specification |
|---|---|
| Method and route | `GET /operations/{operation_id}/evidence` |
| Authentication | Bearer token |
| Permission | `operation:read` and `ledger:read` |
| Request schema | None |
| Response schema | 200 `EvidenceOut` |
| Validation | Operation exists |
| Status codes | 200, 401, 403, 404, 503 |
| Error responses | `ledger_unavailable` when the ledger cannot be read (the failure is shown, not hidden) |
| Idempotency | Safe |
| Audit | None |

### E13 — Reconcile an uncertain operation

| Attribute | Specification |
|---|---|
| Method and route | `POST /operations/{operation_id}/reconcile` |
| Authentication | Bearer token |
| Permission | `recovery:reconcile` (role assignment open, OD6-03). Must not be the requester (OD6-06) |
| Request schema | `ReconcileIn` |
| Response schema | 200 `OperationOut` with state `FAILED` or `SUCCEEDED` |
| Validation | State is `UNCERTAIN`. `evidence_ack` true. For `effect_present` a fresh verification pass must have succeeded. Caller is not the requester |
| Status codes | 200, 401, 403, 404, 409, 422 |
| Error responses | `invalid_state`, `verification_required`, `forbidden` |
| Idempotency | Required `Idempotency-Key`. One reconciliation per operation |
| Audit | EV-21 committed before the response. Escalation EV-22 cleared only by this event |

**Needs an explicit owner decision to expose.** The existing service method is deliberately not routed (V-11)

## 5. Service interfaces (design contract, not code in the repository)

These interfaces are independent of the frontend and of FastAPI. Names are proposals.

```text
ProposalValidator.validate(proposal, caller) -> ValidatedProposal | Refusal
RiskClassifier.classify(validated) -> RiskResult{class, rule, version}
TargetValidator.check(validated, registry) -> TargetResult
VslAuthoriser.authorise(validated, risk, policy_set) -> AuthDecision{outcome, reasons, decision_id}
ApprovalPort.create_request_v2(snapshot) -> ApprovalRecord        # Gateway only
ApprovalPort.decide(request_id, credential, decision, reason)      # persons only
ApprovalPort.cancel(request_id, credential, reason)
ApprovalPort.check_v2(request_id) -> ApprovalCheck
ApprovalPort.reserve_claim(key, request_id) -> bool
ApprovalPort.consume_v2(request_id, expected_digest, operation_id, policy_set_version)
OperationStore.create(...) / .transition(op, from, to, reason, actor) / .get / .list
GrantPort.issue(operation) -> Grant ; GrantPort.redeem(grant_id) -> Plan
ExecutionPort.execute(plan) -> ExecutorResult                       # WriterExecutor only
VerifierPort.verify(operation, expected_after) -> VerifyResult
LedgerPort.commit / read_back / verify / health / export
Reconciler.reconcile(operation_id, person, outcome, reason)
```

Contract rules: `ApprovalPort.create_request_v2` and `GrantPort.issue` are callable only from the Gateway module. `ExecutionPort` is callable only through a redeemed grant. `VerifierPort` receives expected values from the Gateway, never from the executor.

## 6. Consistency checks on this contract

| Check | Result |
|---|---|
| Every route that changes state requires an authenticated caller, a named permission and an audit event | Yes, E01, E07, E08, E09, E13 |
| No route accepts a trusted field from the caller | Yes. `ProposalIn` is closed. `DecisionIn` carries no approver |
| No route creates an approval request | Yes |
| No route executes SQL or accepts SQL | Yes |
| Approval of a database update cannot execute inside the request | Yes (E07) |
| Existing routes keep working unchanged for existing clients | Yes. E06 and E07 only add fields and rules |
| Read routes never return a better state than the stored one | Yes (E02, E10) |

## 7. Requirements and unresolved

Route implementation, schemas and OpenAPI merge (the existing merge for the `/api/v1` application, V-31). Role assignment (OD6-03). Rate limits (existing `Retry-After` pattern, V-17 route code). Whether human roles may propose directly (OD6-04). Queue visibility (OD6-05).
