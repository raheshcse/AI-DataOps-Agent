# Phase 9 to Phase 10 handover

## Phase 9 status (independent classification; engineering evidence only where stated)
| Area | Status | Basis |
|---|---|---|
| Filesystem security | PASS (owner-reported) | checkout deny + inheritance; not re-run by engineering |
| PKI access control | PASS for the content-access, pin and public-certificate checks; the independent descriptor inspection of the two denied private keys is MANUAL (neither PASS nor FAIL); `service-key.pem` DACL owner-reported; the active PKI directory is `PKI-99a7ba6e61f34d3db45e5b78c95d55c1` (owner-supplied identification, not an ACL or security sign-off) | |
| Release integrity | PASS (owner-reported, elevated `-Role Admin`: 40/40, 0 failed); the API role correctly reports MANUAL | the service account could not open the release (write-deny includes SYNCHRONIZE); corrected and applied, then re-verified as the service account on Windows: PASS |
| Acceptance script | PASS on the non-elevated API run (14 PASS, 0 FAIL); the later elevation-hint wording in the companion is not run on Windows | |
| Service health | PASS (16 Dec raw runner: B:39 `/healthz` 200; loopback-only listener) | docs/phase9-final-acceptance-reconciliation.md |
| Mutual TLS | PASS live (raw runner B:35-B:39, 16 Dec); offline-tested | no client certificate and TLS 1.2 refused, wrong pin rejected, pinned certificates, TLS 1.3 accepted |
| IA admission | BLOCKED (owner decision) | |
| Replay protection | BLOCKED live (offline-tested) | |
| Governed tools | BLOCKED live (offline-tested) | |
| Governance evidence | BLOCKED | |
| Workflow (LangGraph) | BLOCKED live (offline-tested through the real API route) | |
| Cancellation / failure | BLOCKED live (offline-tested) | |

**Verdict (updated 16 Dec): Phase 9 is NOT complete. Engineering implementation COMPLETE; live infrastructure and security baseline VERIFIED (loopback-only service, five mTLS probe checks and /healthz 200, pin, ACLs, release, live SQL), with one MANUAL item (descriptor inspection of the two denied private keys) and several owner-supplied results; full Phase 9 acceptance INCOMPLETE (governed path owner-blocked, 17 owner decisions open); production NOT READY; Phase 10 entry NOT READY. See docs/phase9-final-acceptance-reconciliation.md.** It must not be reported as complete or production-ready.

## What "Phase 10" means in this repository
* The repository documents Phase 10 as the Operations Dashboard, VerbaLedger Explorer and expanded MCP tools (`docs/phase10-operations-dashboard-verbaledger-mcp.md`): implemented, awaiting owner review, with items marked "not run" (Docker, CI, SQL Server integration, Windows 3.10.11); production readiness is Phase 11.
* Separately, the owner's chat prompts define "Phase 10.1 LLM integration" and "Phase 10.2 React migration", which are **not** in the repository's roadmap files. Their gate (Phase 9 accepted) is not met; an offline assessment exists at `docs/phase10-1-llm-architecture-assessment.md`.
* These two definitions disagree. Per the instruction not to invent scope, no Phase 10 implementation was started; the owner must say which scope is authoritative (owner decision 8).

## Execution plan once Phase 9 is accepted (for the owner-chosen scope)
1. Dependencies on Phase 9: governed investigation route (9.9), registry/event-code decisions, running service.
2. First practical task: complete the Phase 9 live acceptance (below), then review the documented Phase 10 dashboard work or begin the 10.1 provider-neutral foundation per the assessment.
3. Acceptance criteria: those in the chosen scope's document plus a green fresh suite on 3.10 and 3.12.
4. Risks: the older planner's direct Ecommerce MCP path (bypass concern); unverified Windows behaviour of the scripts; spend/data-retention decisions for any live model.

## Exact next practical actions for the owner
1. As the API account, rerun the API acceptance (command in the final report); this already ran (14 PASS, 0 FAIL).
2. Release ACL and integrity are done (applied, and verified as the service account). Release integrity was also verified through the elevated Admin route. Still open: run it once as the service account (copy outside the checkout, `-Role Service -ServiceAccount '<MACHINE>\dq_reader' -Run`), because that is the account that must read the release at start.
3. From an elevated console display the three key DACLs (display only) and send the output.
4. Make owner decisions 1-4 (registry, digest, event codes, enablement), then start the service and run items 8-15.

## Phase 10 entry checklist (Phase 9.12)

| Entry condition | Status | Evidence |
|---|---|---|
| Phase 9 backend architecture stable | OFFLINE-TESTED | full suite green on Python 3.10 and 3.12 (docs/testing-and-verification.md); no service source changed in 9.11 or 9.12 |
| Diagnostics service securely deployable | NOT VERIFIED on Windows | release ACL and integrity WINDOWS-VERIFIED; start/stop/status scripts rewritten, static-tested only; the service was never run end to end |
| Mutual TLS works | OFFLINE-TESTED (real sockets, tests A-H, OpenSSL 3.0 and 3.5); live PASS (16 Dec raw runner) | `tests/test_p911_mtls_network.py`, `scripts/ecommerce_mtls_probe.py` |
| Database permissions verified | PASS (OWNER-SUPPLIED, LIVE-SQL-VERIFIED, 15 Dec) | read-only reader, no writable table, simulation denied, 9 of 9 tables, 8 of 8 tools; original JSON not archived by engineering |
| VSL governance integration tested | OFFLINE-TESTED (fixture registry) | production registry digest unchanged; proposed digest and EV-A01..EV-A06 unratified: OWNER-BLOCKED |
| Investigation workflow integrated | OFFLINE-TESTED | ten-stage LangGraph route through the real API; live BLOCKED |
| Audit evidence verified | OFFLINE-TESTED; live BLOCKED | needs ratified event codes |
| Regression tests pass | PASS | see docs/testing-and-verification.md |
| Release reproducible | PARTLY | builder is deterministic here (two Python/zlib builds, same hash); the deployed wheel differs and the cause is NOT DETERMINED until the manifest comparison is run |
| Open owner decisions documented | DONE | docs/phase9-owner-decisions.md (eleven decisions, none made) |

**Entry decision: NOT READY for Phase 10.** Updated 16 Dec (docs/phase9-final-acceptance-reconciliation.md, outcome NOT READY — OWNER APPROVALS REMAIN): engineering COMPLETE, live baseline VERIFIED, full acceptance INCOMPLETE, production NOT READY, Phase 10 entry NOT READY.
Phase 10 implementation has not been started.