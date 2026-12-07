# Phase 5 — Architecture diagrams

**Project:** VSL-Governed DataOps Platform · **Phase:** 5 of 10 · **Document 10 of 12** · **Status:** DESIGN ONLY. Nothing here is implemented, configured or enabled · **Date:** 2026-12-06

**Package:** [1. Governance overview](PHASE-5-GOVERNANCE-OVERVIEW.md) · [2. Governance rule catalogue](PHASE-5-GOVERNANCE-RULE-CATALOGUE.md) · [3. Mandatory invariants](PHASE-5-MANDATORY-INVARIANTS.md) · [4. Configurable policy specification](PHASE-5-CONFIGURABLE-POLICY-SPECIFICATION.md) · [5. Risk and authorisation matrix](PHASE-5-RISK-AND-AUTHORISATION-MATRIX.md) · [6. Governed execution lifecycle](PHASE-5-GOVERNED-EXECUTION-LIFECYCLE.md) · [7. Terminal state model](PHASE-5-TERMINAL-STATE-MODEL.md) · [8. VerbaLedger assurance specification](PHASE-5-VERBALEDGER-ASSURANCE-SPECIFICATION.md) · [9. Failure and suspension model](PHASE-5-FAILURE-AND-SUSPENSION-MODEL.md) · **10. Architecture diagrams** · [11. Decision register](PHASE-5-DECISION-REGISTER.md) · [12. Completion report](PHASE-5-COMPLETION-REPORT.md)

**Labels used in all documents.** **Existing** = present in the repository and read during Phase 5. **Approved** = decided by the project owner (D10 to D26). **Proposed** = Phase 5 design, not implemented. **Future** = needs a separate decision. **Unverified** = depends on something not proven.

**Purpose.** The seven required architecture diagrams. Each diagram shows the written specification and nothing else. Labels say whether a part exists today.

---

## Diagram 1 — Two-layer governance model

Source: document 1 §1, documents 3 and 4. Invariants are evaluated first and cannot be overridden. Policies decide only inside the invariant ceilings.

```mermaid
flowchart TB
  OP["Typed operation proposal"] --> L1
  subgraph L1["Layer 1: mandatory invariants. Code. Cannot be configured"]
    I1["INV-001 to INV-027 evaluated first"]
  end
  L1 -- "any failure" --> BLK["BLOCKED"]
  L1 -- "all pass" --> L2
  subgraph L2["Layer 2: configurable policies. Versioned and approved"]
    P1["CPOL-001 to CPOL-016 evaluated inside the ceilings"]
  end
  L2 -- "BLOCK" --> BLK
  L2 -- "REQUIRE_APPROVAL" --> HUM["Human approval"]
  L2 -- "ALLOW_AUTONOMOUS" --> POL["Policy authorisation for LOW or auto-permitted MODERATE"]
  CEIL["Invariant ceilings"] -. "bound every policy value" .-> L2
  REG["Policy registry with two-person change control"] -. "supplies the active policy set version" .-> L2
```

## Diagram 2 — VSL authorisation flow

Source: document 6 steps 3 to 12 and document 5 §2.

```mermaid
flowchart TD
  A["Proposal"] --> B{"Schema valid and typed"}
  B -- no --> X1["BLOCKED: UNKNOWN or validation failure"]
  B -- yes --> C["Classify risk"]
  C --> D{"Class"}
  D -- "CRITICAL or UNKNOWN" --> X2["BLOCKED, no approval request"]
  D -- "LOW, MODERATE or HIGH" --> E{"Target in approved non-production scope"}
  E -- no --> X3["BLOCKED as CRITICAL"]
  E -- yes --> F{"PreNode and invariants pass"}
  F -- no --> X4["BLOCKED"]
  F -- yes --> G{"Policy outcome"}
  G -- "BLOCK" --> X5["BLOCKED"]
  G -- "ALLOW_AUTONOMOUS" --> H["Policy principal authorises: AUTHORISED"]
  G -- "REQUIRE_APPROVAL" --> I["PENDING_APPROVAL"]
  I --> J{"A person decides"}
  J -- "reject" --> R["REJECTED"]
  J -- "approve, not the requester" --> K["APPROVED"]
  J -- "no decision before expiry" --> EX["EXPIRED"]
  H --> L["Revalidate, claim, commit intent"]
  K --> L
  L --> M["EXECUTING"]
```

## Diagram 3 — Protected-operation lifecycle

Source: document 6 §2, the nineteen steps. Step 18 is continuous and is shown as a side channel.

```mermaid
flowchart LR
  S1["1 Investigation with evidence"] --> S2["2 Typed proposal"] --> S3["3 Schema validation"] --> S4["4 Risk classification"] --> S5["5 Target and permission validation"] --> S6["6 VSL PreNode"] --> S7["7 Invariants"] --> S8["8 Policy evaluation"] --> S9["9 VSL authorisation"]
  S9 --> S10["10 Approval request if required"] --> S11["11 Approve or reject"] --> S12["12 Integrity and expiry check"] --> S13["13 Revalidation"] --> S14["14 Atomic single-use claim"] --> S15["15 Governed execution"] --> S16["16 Transaction and concurrency checks"] --> S17["17 Independent verification"] --> S19["19 Terminal state"]
  S18["18 VerbaLedger evidence, continuous"] -. "commit points CP-1 to CP-5" .-> S9
  S18 -.-> S14
  S18 -.-> S15
  S18 -.-> S19
```

## Diagram 4 — Approval and execution sequence

Source: document 6 §3 and §4, document 8 §4. The ledger commits before the effect.

```mermaid
sequenceDiagram
  autonumber
  participant AG as DataOps Agent
  participant GW as Governance Gateway
  participant CP as Classifier and policy evaluator
  participant VS as VSL gates
  participant AP as ApprovalService
  participant HU as Human approver
  participant EX as Executor
  participant VF as Read-only verifier
  participant LG as VerbaLedger service
  AG->>GW: typed proposal only
  GW->>LG: commit operation_proposed
  GW->>CP: validate, classify, evaluate policy
  CP-->>GW: risk class and policy outcome
  GW->>VS: PreNode and invariants
  VS-->>GW: authorisation decision
  GW->>LG: commit decision events CP-1
  GW->>AP: create request bound to digest v2
  AP-->>HU: exact operation, class, policy version, expiry
  HU->>AP: approve as a different person
  AP-->>GW: sealed approval
  GW->>GW: revalidate identity, policy version, target, evidence
  GW->>AP: atomic single-use claim
  GW->>LG: commit execution_intent CP-3
  LG-->>GW: receipt read back
  GW->>EX: sealed single-use grant
  EX->>EX: one transaction with expected-before and rowcount checks
  EX-->>GW: result
  GW->>VF: verify on a separate read path
  VF-->>GW: pass or fail
  GW->>LG: commit result, verification, terminal state CP-4
  LG-->>GW: receipt
  AG->>GW: poll get_operation_status
  GW-->>AG: stored state and reason code
```

## Diagram 5 — Terminal-state transitions

Source: document 7 §3. Labels are the rule that governs each transition.

```mermaid
stateDiagram-v2
  PROPOSED --> VALIDATING : EXEC-001
  PROPOSED --> CANCELLED : LIFE-006
  VALIDATING --> AUTHORISED : RISK-007
  VALIDATING --> PENDING_APPROVAL : RISK-005
  VALIDATING --> BLOCKED : FAIL-001
  VALIDATING --> CANCELLED : LIFE-006
  AUTHORISED --> EXECUTING : EXEC-006
  AUTHORISED --> EXPIRED : EXEC-004
  AUTHORISED --> BLOCKED : INV-010
  AUTHORISED --> CANCELLED : LIFE-006
  PENDING_APPROVAL --> APPROVED : HUM-001
  PENDING_APPROVAL --> REJECTED : HUM-005
  PENDING_APPROVAL --> EXPIRED : EXEC-004
  PENDING_APPROVAL --> BLOCKED : PADM-007
  PENDING_APPROVAL --> CANCELLED : LIFE-006
  APPROVED --> EXECUTING : EXEC-006
  APPROVED --> EXPIRED : EXEC-004
  APPROVED --> BLOCKED : INV-010
  APPROVED --> CANCELLED : LIFE-006
  EXECUTING --> VERIFYING : INV-017
  EXECUTING --> FAILED : DATA-004
  EXECUTING --> UNCERTAIN : INV-016
  VERIFYING --> SUCCEEDED : LIFE-004
  VERIFYING --> FAILED : LIFE-004
  VERIFYING --> UNCERTAIN : ASSUR-004
  UNCERTAIN --> FAILED : HUM-006
  UNCERTAIN --> SUCCEEDED : HUM-006
  [*] --> PROPOSED
  REJECTED --> [*]
  BLOCKED --> [*]
  SUCCEEDED --> [*]
  FAILED --> [*]
  EXPIRED --> [*]
  CANCELLED --> [*]
```

UNCERTAIN leaves only through human reconciliation (HUM-006). Every other pair is prohibited (INV-023).

## Diagram 6 — Governance and VerbaLedger integration

Source: document 8. Only the VerbaLedger service touches immudb.

```mermaid
flowchart LR
  subgraph AGS["Agents and frontend: no immudb access"]
    DA["DataOps Agent"]
    VA["Verba Agent read-only tools"]
    UI["Streamlit: display only"]
  end
  subgraph BE["Backend, single instance"]
    GW["Governance Gateway"]
    VSL["VSL gates and invariants"]
    POLR["Policy registry"]
    APS["ApprovalService"]
    EXE["Runner and WriterExecutor"]
    VER["Verifiers"]
    LGS["VerbaLedger service: only immudb client"]
    API["Ledger API: ledger:read, GET only"]
  end
  OPS[("SQLite OperationsStore: state, approvals, outbox")]
  IMM[("immudb: authoritative, Proposed")]
  SQL[("SQL Server: business data")]
  JSX["Optional JSONL export: not authoritative"]
  DA --> GW
  GW --> VSL
  GW --> POLR
  GW --> APS
  GW --> EXE
  EXE --> SQL
  EXE --> VER
  VER --> SQL
  GW --> OPS
  APS --> OPS
  GW -- "commit before execute" --> LGS
  VSL --> LGS
  POLR --> LGS
  EXE --> LGS
  VER --> LGS
  LGS -- "append principal, verified write, receipt" --> IMM
  LGS -- "read principal, verified read" --> IMM
  LGS -. "export from immudb" .-> JSX
  VA --> API
  UI --> API
  API --> LGS
  DA -.-x IMM
  VA -.-x IMM
  UI -.-x IMM
```

## Diagram 7 — Failure and suspension flow

Source: document 9.

```mermaid
flowchart TD
  F["Failure or signal"] --> Q{"Before the effect"}
  Q -- yes --> B["BLOCKED, approval unspent, record if possible"]
  Q -- no --> U{"Effect known and recorded"}
  U -- "rolled back and recorded" --> FA["FAILED"]
  U -- "applied, verified, recorded" --> OK["SUCCEEDED"]
  U -- "unknown or not recorded" --> UN["UNCERTAIN: escalate, never retry"]
  B --> S{"Governance or ledger dependency failed"}
  UN --> RB["Target barrier until a human reconciles"]
  S -- yes --> SP["Suspend protected execution, reads continue"]
  S -- no --> CT["Other operations continue"]
  SP --> HR["Human investigation"]
  RB --> HR
  HR --> RC["Reconcile or re-enable, recorded"]
  RC --> RES["Protected execution resumes only after verification"]
```

## Coverage

| Required diagram | Section above | Source document |
|---|---|---|
| Two-layer governance model | Diagram 1 | 1, 3, 4 |
| VSL authorisation flow | Diagram 2 | 5, 6 |
| Protected-operation lifecycle | Diagram 3 | 6 |
| Approval and execution sequence | Diagram 4 | 6, 8 |
| Terminal-state transition diagram | Diagram 5 | 7 |
| Governance and VerbaLedger integration | Diagram 6 | 8 |
| Failure and suspension flow | Diagram 7 | 9 |
