# Phase 6 — Architecture diagrams

**Project:** VSL-Governed DataOps Platform · **Phase:** 6 of 10 · **Document 10 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Approval architecture](PHASE-6-APPROVAL-ARCHITECTURE.md) · [2. Identity and permission model](PHASE-6-IDENTITY-AND-PERMISSION-MODEL.md) · [3. Approval digest v2](PHASE-6-APPROVAL-DIGEST-V2.md) · [4. Operation record and lifecycle](PHASE-6-OPERATION-RECORD-AND-LIFECYCLE.md) · [5. Governed execution architecture](PHASE-6-GOVERNED-EXECUTION-ARCHITECTURE.md) · [6. Execution verification](PHASE-6-EXECUTION-VERIFICATION.md) · [7. VerbaLedger integration](PHASE-6-VERBALEDGER-INTEGRATION.md) · [8. API and service contracts](PHASE-6-API-AND-SERVICE-CONTRACTS.md) · [9. Test and failure strategy](PHASE-6-TEST-AND-FAILURE-STRATEGY.md) · **10. Architecture diagrams** · [11. Decision register](PHASE-6-DECISION-REGISTER.md) · [12. Completion report](PHASE-6-COMPLETION-REPORT.md)

**Labels used in every document.** **Existing** = present in the repository and read during Phase 6 (evidence ids V-nn, see below). **Approved** = decided by the project owner (D1 to D26, Phases 3 to 5). **Proposed** = Phase 6 design, not implemented. **Future** = needs a separate decision. **Unresolved** = depends on an open decision (OD6-nn) or technical dependency (F6-nn).

**Naming caution.** Docstrings in `app/recovery` and `app/api` say "Phase 7" for the application's *own* earlier build phases. That numbering has nothing to do with this project's phases. In this package "Phase 7" means the next project phase, which is not started.

**Purpose.** The ten required diagrams. Each shows the written specification and nothing else. Labels say what is Existing. All enforcement arrows form a directed acyclic graph with Verba outside it.

---

## Diagram 1 — Human approval architecture

Source: document 1 §2 and §3. Solid arrows are calls. The agents have no path to approval creation or decision.

```mermaid
flowchart LR
  subgraph UI["Presentation"]
    HUI["Human Approval Interface"]
    EXP["VerbaLedger Explorer"]
  end
  subgraph AG["Agents: propose and read only"]
    DA["DataOps Agent"]
    VA["Verba Agent"]
  end
  subgraph BE["Backend"]
    API["Approval API and Operation API"]
    GW["Governance Gateway"]
    VSL["VSL authorisation layer"]
    APS["ApprovalService"]
    OPS[("OperationsStore: operation record")]
    APR[("Approval store: approvals and claims")]
    LGS["VerbaLedger service"]
  end
  HUI -->|"decision with the approver token"| API
  EXP -->|"read ledger"| API
  DA -->|"typed proposal"| API
  VA -->|"read only tools"| API
  API --> GW
  API --> APS
  GW --> VSL
  GW -->|"create request, claim, consume"| APS
  GW --> OPS
  APS --> APR
  GW -->|"commit evidence"| LGS
  APS -->|"commit evidence"| LGS
  API -->|"read evidence"| LGS
```

## Diagram 2 — Operation proposal lifecycle

Source: document 4 §6 and document 5 §4. Shows the first stages and where each outcome ends.

```mermaid
flowchart TD
  P["Agent proposal"] --> G1{"G1 closed schema valid and no trusted fields"}
  G1 -- no --> B1["BLOCKED invalid_proposal"]
  G1 -- yes --> PR["PROPOSED then VALIDATING, EV-01"]
  PR --> G2{"G2 risk class"}
  G2 -- "CRITICAL or UNKNOWN" --> B2["BLOCKED, no approval request"]
  G2 -- "LOW, MODERATE or HIGH" --> G3{"G3 target in an approved non-production scope"}
  G3 -- no --> B3["BLOCKED target_not_approved"]
  G3 -- yes --> G4{"G4 VSL: PreNode, invariants, policy"}
  G4 -- BLOCK --> B4["BLOCKED"]
  G4 -- ALLOW_AUTONOMOUS --> AU["AUTHORISED by policy principal"]
  G4 -- REQUIRE_APPROVAL --> PA["PENDING_APPROVAL, EV-09"]
  PA --> DEC{"Person decides"}
  DEC -- reject --> RJ["REJECTED"]
  DEC -- "no decision before expiry" --> EXP["EXPIRED"]
  DEC -- approve --> AP["APPROVED, EV-10"]
  AU --> NEXT["Revalidate, claim, execute (Diagram 5)"]
  AP --> NEXT
```

## Diagram 3 — Approval digest v2 generation and verification

Source: document 3 §3 and §4.

```mermaid
flowchart TD
  S["Operation snapshot built by the Gateway from server held values"] --> B["Binding object v2: operation, environment, target, scope, parameters, before digest, evidence digest, report status, risk class, policy set version, requester, expiry, idempotency key"]
  B --> C["Normalise strings to NFC, sort set-like arrays, no floats"]
  C --> J["Canonical JSON: sorted keys, compact, ASCII escapes"]
  J --> H["SHA-256 over prefix vsl.approval.digest.v2 and the JSON"]
  H --> ST["Stored with digest_version 2"]
  ST --> AD["Approver decides"]
  AD --> SE["Seal: HMAC over digest, operation id, class, policy set version, approver, times, decision, key id"]
  SE --> V1{"Before claim: recompute digest and compare"}
  V1 -- mismatch --> X1["BLOCKED binding_mismatch"]
  V1 -- equal --> V2{"Verify seal, ledger decision, approver permission, requester rule"}
  V2 -- fail --> X2["BLOCKED seal_invalid or other code"]
  V2 -- ok --> V3{"Rebuild binding from current state equals the approved digest"}
  V3 -- no --> X3["BLOCKED, new approval needed"]
  V3 -- yes --> OK["Approval usable: go to the claim"]
```

## Diagram 4 — Human approval and rejection sequence

Source: document 1 §3, document 2 §5, document 8 E07.

```mermaid
sequenceDiagram
  autonumber
  participant HUI as Human Approval Interface
  participant API as Approval API
  participant APS as ApprovalService
  participant AU as Authenticator
  participant GW as Gateway
  participant LG as VerbaLedger service
  HUI->>API: POST decision with approver token and Idempotency-Key
  API->>AU: authenticate the token
  AU-->>API: subject and roles
  API->>APS: decide using the caller credential
  APS->>APS: recompute digest, check expiry and status
  APS->>APS: approver differs from requester and on-behalf-of
  APS->>APS: approver holds the action permission
  alt refused
    APS->>LG: commit approval_attempt_refused
    APS-->>API: denied with reason code
    API-->>HUI: 403 approval_denied with reason
  else rejected
    APS->>LG: commit approval_decided rejected
    APS->>GW: operation PENDING_APPROVAL to REJECTED
    API-->>HUI: 200 rejected
  else approved
    APS->>APS: seal the approval
    APS->>LG: commit approval_decided approved
    APS->>GW: operation PENDING_APPROVAL to APPROVED
    API-->>HUI: 200 approved, nothing has executed
  end
```

## Diagram 5 — Governed execution sequence

Source: document 5 §4 and §6.

```mermaid
sequenceDiagram
  autonumber
  participant GW as Governance Gateway
  participant APS as ApprovalService
  participant LG as VerbaLedger service
  participant EX as WriterExecutor
  participant DB as SQL Server non-production
  participant VF as Independent verifier
  participant OPS as OperationsStore
  GW->>GW: revalidate class, policy set, target, suspension, ledger health
  GW->>APS: check approval and rebuild binding
  APS-->>GW: approved and valid
  GW->>APS: reserve claim
  GW->>LG: commit execution_intent and read back
  LG-->>GW: receipt
  GW->>APS: consume approval atomically
  GW->>OPS: grant issued, operation EXECUTING
  GW->>EX: sealed single use grant with the statement plan
  EX->>GW: redeem grant
  EX->>DB: one transaction with expected before predicate
  DB-->>EX: row count and commit result
  EX-->>GW: typed result without row data
  GW->>OPS: store result, state VERIFYING
  GW->>VF: verify with expected after values
  VF->>DB: read only check on a separate path
  VF-->>GW: passed or failed or inconclusive
  GW->>LG: commit result, verification and terminal events
  LG-->>GW: receipt
  GW->>OPS: state SUCCEEDED
```

## Diagram 6 — Single-use approval consumption

Source: document 3 §6. Two workers race. One wins.

```mermaid
sequenceDiagram
  autonumber
  participant W1 as Gateway worker 1
  participant W2 as Gateway worker 2
  participant ST as Approval store
  participant LG as VerbaLedger service
  W1->>ST: reserve claim for the operation key
  ST-->>W1: claim granted
  W2->>ST: reserve claim for the same key
  ST-->>W2: refused, unique index
  Note over W2: stops, BLOCKED duplicate operation
  W1->>LG: commit execution_intent and read back
  LG-->>W1: receipt
  W1->>ST: conditional update to consumed
  Note over ST: only if status approved and not expired and ledger decision present and digest equal and operation id and policy set version equal
  ST-->>W1: one row changed
  W1->>W1: issue grant
  W2->>ST: late attempt to consume
  ST-->>W2: zero rows, already consumed
```

## Diagram 7 — Independent verification

Source: document 6 §5 to §7.

```mermaid
flowchart TD
  R["Executor result"] --> E{"Committed or rolled back"}
  E -- "rolled back with a definite reason" --> F1["FAILED, nothing ran"]
  E -- "committed" --> V["Verifier on a separate identity and connection reads the keys"]
  E -- "no result or ambiguous" --> U1["UNCERTAIN interrupted"]
  V --> Q{"Verifier answer"}
  Q -- unavailable --> U2["UNCERTAIN verification_unavailable"]
  Q -- inconclusive --> U3["UNCERTAIN"]
  Q -- failed --> M{"Values equal the before image and commit unconfirmed"}
  M -- yes --> U4["UNCERTAIN, escalate"]
  M -- no --> U5["UNCERTAIN verification_mismatch"]
  Q -- passed --> I{"Verifier identity differs from executor identity"}
  I -- no --> U6["UNCERTAIN, independence broken"]
  I -- yes --> C{"Intent, result and verification committed with receipts"}
  C -- no --> U7["UNCERTAIN unrecorded_success"]
  C -- yes --> S["SUCCEEDED"]
```

## Diagram 8 — Uncertain execution handling

Source: document 6 §9. No automatic path leaves UNCERTAIN.

```mermaid
flowchart TD
  U["UNCERTAIN, claim uncertain, EV-20 and EV-22"] --> BAR["Target barrier: no new protected operation on this target"]
  U --> PROBE["Gateway may attach read only probes as evidence, no state change"]
  U --> NR["No automatic retry anywhere"]
  BAR --> H["Person with recovery:reconcile, not the requester, reviews evidence"]
  PROBE --> H
  H --> D{"Decision"}
  D -- "effect absent, evidence shows it" --> F["FAILED, EV-21"]
  D -- "effect present as expected" --> FV{"Fresh independent verification passed and recorded"}
  FV -- yes --> S["SUCCEEDED, EV-21"]
  FV -- no --> H
  D -- "different state found" --> F2["FAILED with note, correction is a new proposal"]
  F --> REL["Claim reconciled, barrier released"]
  S --> REL
  F2 --> REL
```

## Diagram 9 — VerbaLedger evidence lifecycle

Source: document 7 §4 to §6.

```mermaid
sequenceDiagram
  autonumber
  participant GW as Gateway and ApprovalService
  participant LP as Ledger port
  participant OB as Outbox in OperationsStore
  participant LG as VerbaLedger service
  GW->>LP: CP-1 commit proposal, risk, invariants, policy, authorisation
  LP->>LG: append and verify
  LG-->>LP: receipt
  GW->>LP: CP-2 commit approval request, decision, revalidation, claim
  LP-->>GW: receipts
  GW->>LP: CP-3 commit execution intent
  LP->>LG: append and read back
  alt commit failed
    LG-->>LP: failure
    LP-->>GW: failed before the effect
    Note over GW: BLOCKED, claim released, approval unspent
    GW->>OB: record ledger_degraded event
  else committed
    LG-->>LP: receipt
    Note over GW: now consume the approval and issue the grant
    GW->>LP: CP-4 commit result, verification, terminal
    alt commit failed after the effect
      LP-->>GW: failure
      GW->>OB: store result events
      Note over GW: UNCERTAIN unrecorded, ledger degraded
    else committed
      LP-->>GW: receipts
      Note over GW: state SUCCEEDED or FAILED
    end
  end
  GW->>LP: CP-5 reconciliation, suspension, ledger recovered
  OB->>LG: drain in order when healthy and verified
```

## Diagram 10 — Complete Phase 6 component architecture

Source: documents 1, 5 and 7. Enforcement flows left to right. Verba and the Explorer are read-only and outside the enforcement path. The existing recovery path is shown separately under D14.

```mermaid
flowchart LR
  subgraph MODEL["Model facing: no credentials that can write"]
    DA["DataOps Agent"]
    WMCP["dataops-writer MCP server: propose, status, cancel"]
    VA["Verba Agent: read only tools"]
  end
  subgraph CORE["Trusted backend"]
    API["Operation and Approval API"]
    GW["Governance Gateway"]
    CL["Risk classifier"]
    VSL["VSL gates, invariants, policy evaluator"]
    REG["Policy and environment registries"]
    APS["ApprovalService"]
    OPS[("OperationsStore")]
    APR[("Approval store")]
    LGS["VerbaLedger service"]
  end
  subgraph PRIV["Privileged and read only components"]
    WEX["WriterExecutor: writer Windows identity"]
    VER["Independent verifier: read only identity"]
  end
  subgraph DATA["Data"]
    SQL[("SQL Server non-production")]
    IMM[("immudb: intended authoritative, not installed")]
    JSX["Optional JSONL export"]
  end
  subgraph EXIST["Existing recovery path, unchanged D14"]
    RW["RecoveryWorkflow and RecoveryRunner on dataops_app"]
  end
  HUI["Human Approval Interface"] --> API
  DA --> WMCP
  WMCP --> API
  API --> GW
  GW --> CL
  GW --> VSL
  VSL --> REG
  GW --> APS
  APS --> APR
  GW --> OPS
  GW --> LGS
  APS --> LGS
  GW -->|"sealed single use grant"| WEX
  WEX --> SQL
  GW --> VER
  VER --> SQL
  LGS --> IMM
  LGS -.-> JSX
  API --> RW
  RW --> SQL
  VA --> API
  EXP["VerbaLedger Explorer"] --> API
  API -->|"read"| LGS
  DA -.-x IMM
  WMCP -.-x SQL
  WEX -.-x LGS
```

## Coverage

| Required diagram | Section | Source document |
|---|---|---|
| Human approval architecture | Diagram 1 | 1 |
| Operation proposal lifecycle | Diagram 2 | 4, 5 |
| Digest v2 generation and verification | Diagram 3 | 3 |
| Human approval and rejection sequence | Diagram 4 | 1, 2, 8 |
| Governed execution sequence | Diagram 5 | 5 |
| Single-use approval consumption | Diagram 6 | 3 |
| Independent verification | Diagram 7 | 6 |
| Uncertain execution handling | Diagram 8 | 6 |
| VerbaLedger evidence lifecycle | Diagram 9 | 7 |
| Complete Phase 6 component architecture | Diagram 10 | 1, 5, 7 |

**Acyclic check.** In Diagram 10 the enforcement edges are API → Gateway → {classifier, VSL, ApprovalService, OperationsStore, VerbaLedger service, executor, verifier} and VSL → registries, ApprovalService → approval store, ledger service → immudb. No edge returns to an earlier component. The dotted crossed edges (`-.-x`) are prohibitions: the agent has no path to immudb, the writer MCP server has none to SQL, the executor has none to the ledger.
