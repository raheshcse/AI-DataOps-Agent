"""Local demonstration of the governed remediation workflow. NOT a test (not collected) and NOT production.

    python -m tests.demo_governed_remediation

Serves the REAL API application on 127.0.0.1 (loopback, development authentication, temporary non-production stores) and drives it
over HTTP. The Gateway, VSL gates, approval service, operation store, worker, ledger, Ed25519 grant signing, the separate writer
executor protocol, the PRODUCTION SQL Server write adapter and the read-only verifier are all real. The test doubles are the database
driver (``tests.sqlserver_fake``: three clearly synthetic rows in memory, shaped like the sim-test scenario SCN-02) and the OS process
boundary (a thread on pipes). No SQL Server is contacted and no real database is changed. Scenario B is therefore SIMULATED.
DEMO-ONLY: the operator role is granted ``operation:propose`` in this process only; no role holds it in the shipped code.
"""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
import tempfile
import threading
import time
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path

import httpx
import uvicorn

from app.api.v1 import create_api_app
from app.api.v1 import permissions as perm
from app.recovery.auth import token_digest
from app.services.container import build_services
from app.writer.sqlserver import SqlServerVerifier
from app.agent.models import EvidenceItem
from tests.executor_support import ThreadProc
from tests.gateway_support import report
from tests.sqlserver_fake import VERIFIER, WRITER, FakeSql

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
ALLOW = "sim-test:dataops_sim_test.dbo.orders:order_id:total_amount"
# SYNTHETIC rows in memory only (shape of SCN-02: each total is 10.00 above its line items). Not the real database rows.
SYNTHETIC = {str(i): {"order_id": i, "source_event_id": f"SYN-{i}", "total_amount": Decimal(t), "scenario_id": "synthetic-demo"}
             for i, t in ((9001, "110.00"), (9002, "220.50"), (9003, "330.00"))}
ITEMS = {"9001": "100.00", "9002": "210.50", "9003": "320.00"}


class _Clock:
    now = datetime.now(timezone.utc)


def main() -> int:
    tokens = {r: secrets.token_urlsafe(32) for r in ("operator", "admin", "viewer")}
    roles = {"operator": "operator", "admin": "recovery_admin", "viewer": "viewer"}
    tmp = Path(tempfile.mkdtemp(prefix="dataops-demo-"))
    fake = FakeSql("dataops_sim_test", "dbo", "orders", "order_id", SYNTHETIC)
    seed = tmp / "grant-signing-seed.b64"                  # a throwaway demo key in a temp dir; never printed
    seed.write_bytes(base64.b64encode(secrets.token_bytes(32)))
    env = {"DATABASE_URL": f"sqlite:///{(tmp / 'o.sqlite3').as_posix()}", "APP_ENV": "development", "APPROVAL_AUTH_MODE": "dev_static",
           "APPROVAL_DEV_CREDENTIALS": json.dumps([{"subject": f"{r}.demo", "token_sha256": token_digest(t), "roles": [roles[r]]}
                                                   for r, t in tokens.items()]),
           "APPROVAL_SIGNING_KEY": "demo-signing-" + "s" * 32, "GOVERNANCE_LEDGER_PATH": str(tmp / "ledger.jsonl"),
           "APPROVAL_STORE_PATH": str(tmp / "approvals.sqlite3"),
           "GATEWAY_SQL_SERVER": "localhost", "WRITE_TARGET_ALLOWLIST": ALLOW, "WRITER_IDENTITY": WRITER,
           "WRITER_SQL_GRANTS_APPROVAL": "DEMO-TEST-DOUBLE", "WRITE_INFRASTRUCTURE_APPROVAL": "DEMO-TEST-DOUBLE",
           "WRITER_ACTIVATION_APPROVAL": "DEMO-TEST-DOUBLE", "EXECUTION_GRANT_SIGNING_KEY_FILE": str(seed),
           "GATEWAY_WRITER_EXECUTOR_COMMAND": json.dumps(["python", "-m", "app.writer.executor"])}
    s = build_services(env)
    writer_connect = fake.connector(WRITER)
    s.gateway.execution.writer._spawn = lambda cmd, **kw: ThreadProc(kw["env"], writer_connect)   # the process boundary double
    s.gateway.execution.verification.verifier = SqlServerVerifier(
        connect=fake.connector(VERIFIER), targets=s.gateway.registry.write_targets, identity=VERIFIER, writer_identity=WRITER,
        approval="DEMO-TEST-DOUBLE")
    perm.API_PERMISSIONS["operator"] = perm.API_PERMISSIONS["operator"] | {"operation:propose"}   # DEMO-ONLY
    incident, _ = s.store.create_incident(title="Order status wrong", description="One order shows a stale status.",
                                          incident_type="data_quality", severity="high", created_by="operator.demo",
                                          external_ref=None, idempotency_key=None)
    inv = s.store.create_investigation(incident_id=incident["incident_id"], mode="offline", requested_by="operator.demo")
    rep = report(_Clock(), investigation=inv["investigation_id"])
    rows = [{"order_id": int(k), "source_event_id": f"SYN-{k}", "total_amount": str(v["total_amount"]), "items_total": ITEMS[k],
             "difference": str(v["total_amount"] - Decimal(ITEMS[k]))} for k, v in SYNTHETIC.items()]
    evidence = EvidenceItem(evidence_id="E1", call_id="c1", tool="diagnose_data_quality", status="issue_detected", severity="high",
                            summary="order totals differ from their line items", collected_at=_Clock.now.isoformat(),
                            digest={"evidence": [{"type": "rule_result", "rule_name": "order_total_matches_line_items", "outcome": "fail",
                                                  "rows": rows, "rows_total": len(rows), "rows_truncated": False}]})
    rep = rep.model_copy(update={"evidence": [evidence, rep.evidence[1]]})
    s.store.complete_investigation(inv["investigation_id"], report=rep.model_dump(), report_status=rep.status, summary="s",
                                   evidence_refs=["E1", "E2"])

    server = uvicorn.Server(uvicorn.Config(create_api_app(lambda: s), host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    hdr = lambda role, key=None: {"Authorization": f"Bearer {tokens[role]}", **({"Idempotency-Key": key} if key else {})}
    http = httpx.Client(base_url=BASE, timeout=20)
    out: dict = {"base_url": BASE, "health": http.get("/health").json()}
    ids = {"incident_id": incident["incident_id"], "investigation_id": inv["investigation_id"], "evidence_refs": ["E1"]}
    found = http.get(f"/incidents/{incident['incident_id']}/remediation-findings", headers=hdr("viewer")).json()
    finding = found["findings"][0]
    out["detect"] = {"findings_from_stored_evidence": [(f["record_key"], f["observed_value"], f["expected_value"]) for f in found["findings"]]}
    try:
        # ---------------------------------------------------------------- Scenario A: prohibited target (NEGATIVE)
        before = fake.snapshot()
        planner = http.post("/operations/remediation", json={**finding, "target_id": "dataops_ecommerce_demo/orders"},
                            headers=hdr("operator", "demo-a-planner-0123456789"))
        blocked = http.post("/operations", headers=hdr("operator", "demo-a-gateway-0123456789"), json={
            "action_type": "apply_database_update", "reason": "Correct the total.", **ids,
            "parameters": {"environment_id": "sim-test", "database": "dataops_ecommerce_demo", "db_schema": "dbo", "table": "orders",
                           "key_column": "order_id", "key_values": [9001], "new_values": {"total_amount": "100.00"},
                           "expected_before": {"9001": {"total_amount": "110.00"}}}}).json()
        ev = http.get(f"/operations/{blocked['operation_id']}/evidence", headers=hdr("viewer")).json()
        out["scenario_A"] = {
            "planner_response": {"status": planner.status_code, "error": planner.json()["error"]["details"]},
            "gateway_decision": {k: blocked.get(k) for k in ("outcome", "state", "risk_class", "reasons", "approval_request_id")},
            "approval_requests": len(s.approvals.store.list()), "grant_issued": ev.get("grant"),
            "worker_executed": len(asyncio.run(s.gateway.execution.run_approved())),
            "database_statements_sent": len(fake.log), "database_changed": fake.snapshot() != before,
            "ledger_events": [e["event"] for e in ev["ledger_entries"] if e.get("event")], "audit_status": ev.get("audit_status")}

        # ---------------------------------------------------------------- Scenario B: approved lifecycle (SIMULATED)
        before = fake.snapshot()
        prev = http.post("/operations/remediation/preview", json=finding, headers=hdr("viewer")).json()
        sub = http.post("/operations/remediation", json=finding, headers=hdr("operator", "demo-b-submit-0123456789")).json()
        idle = len(asyncio.run(s.gateway.execution.run_approved()))
        dec = http.post(f"/approvals/{sub['approval_request_id']}/decision", json={"decision": "approve", "reason": "Checked the exact change."},
                        headers=hdr("admin", "demo-b-decide-0123456789")).json()
        ran = asyncio.run(s.gateway.execution.run_approved())
        again = asyncio.run(s.gateway.execution.run_approved())
        ev = http.get(f"/operations/{sub['operation_id']}/evidence", headers=hdr("viewer")).json()
        after = fake.snapshot()
        out["scenario_B"] = {
            "label": "SIMULATED: real governance and adapters over a test-double database driver; no SQL Server was touched",
            "preview": prev["proposal"]["changes"], "submitted": {k: sub.get(k) for k in ("outcome", "state", "risk_class")},
            "worker_before_approval_executed": idle, "approved_state": dec["operation"]["state"],
            "worker_outcome": [{"state": o.state, "verification": o.verification_status, "audit": o.audit_status} for o in ran],
            "second_worker_pass_executed": len(again),
            "changed_cells": [f"{k}.{c}: {before[k][c]} -> {after[k][c]}" for k in after for c in after[k] if before[k][c] != after[k][c]],
            "update_statements": [(who, sql) for who, sql, _ in fake.log if sql.startswith("UPDATE")], "commits": fake.commits,
            "verifier_login_reads": sorted({who for who, sql, _ in fake.log if sql.startswith("SELECT *")}),
            "ledger_events": [e["event"] for e in ev["ledger_entries"] if e.get("event")], "audit_status": ev.get("audit_status"),
            "final_state": ev["state"], "verification": ev["verification_status"]}
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
