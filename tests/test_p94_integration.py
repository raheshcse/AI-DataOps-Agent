"""Phase 9.4: service integration failure handling and the non-destructive connectivity verification, offline.

* every way a run can fail has an understandable, fixed message, never repeats a one-shot authorisation, and never leaks;
* the connection verification (database, Windows login, original login, read-only, no dataops_sim access) refuses each violation
  with a distinct reason and sends no diagnostic statement.
The live equivalents are owner-run steps in docs/phase9-owner-actions.md; nothing here claims they have been done."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.assistant_gov import result_contract as rc
from app.ecommerce import diagnostics as dx
from app.ecommerce.guard import GuardRefusal
from app.ecommerce.service import EcommerceDiagnosticsService
from app.persistence.diagnostic_runs import ERROR_KINDS
from app.services import ecommerce_messages as msg
from tests.api_support import api, auth, build_api  # noqa: F401
from tests.ecommerce_support import READER, SqliteRaw, identity_row, make_db, permission_row, sqlite_connect
from tests.test_p93_api import admit, start, world  # noqa: F401
from tests.test_p93_invocation_auth import fixture_cap  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
SECRETS = ("hunter2", "PRIVATE KEY", "Server=", "PWD=", "Traceback", "evil.example")


# ------------------------------------------------------------------------------------------------------ messages
def test_every_run_error_kind_has_a_fixed_plain_language_explanation():
    assert set(msg.EXPLANATIONS) == set(ERROR_KINDS)
    for kind, text in msg.EXPLANATIONS.items():
        assert 30 < len(text) < 600 and "{" not in text and "%" not in text, kind
        assert not any(s in text for s in SECRETS)
        if kind not in {"cancelled", "expired", "interrupted"}:
            assert "new decision" in text                              # never suggests reusing a consumed authorisation


def test_the_certificate_mismatch_message_is_distinguishable_without_revealing_anything():
    text = msg.EXPLANATIONS["service_unavailable"]
    assert "certificate" in text and "pinned" in text and "owner" in text


def test_every_diagnostic_error_code_has_an_explanation_and_unknown_codes_get_none():
    for code in (dx.ECOM_GUARD_REFUSED, dx.ECOM_DB_ERROR, dx.ECOM_SCHEMA_MISMATCH, dx.ECOM_RULE_CONFIG, dx.ECOM_TIMEOUT, dx.ECOM_BUSY,
                 dx.ECOM_PARTIAL, "DIAG-INVALID-INPUT", "DIAG-INTERNAL"):
        assert msg.RESULT_CODE_EXPLANATIONS[code]
    assert msg.result_explanation({"error_code": "SOMETHING-ELSE"}) is None and msg.result_explanation("x") is None
    assert msg.result_explanation({"error_code": None}) is None


def test_the_guard_refusal_message_says_nothing_was_queried_and_cannot_be_bypassed():
    text = msg.RESULT_CODE_EXPLANATIONS["ECOM-GUARD-REFUSED"]
    assert "Nothing was queried" in text and "cannot be bypassed" in text


# ------------------------------------------------------------------------- run failures through the real API route
FAILURES = {                        # fake service mode -> the run error kind the API must record
    "timeout": "timeout", "down": "service_unavailable", "redirect": "tool_error", "http500": "service_unavailable",
    "busy": "busy", "ia": "authorisation_rejected", "wrong_decision": "identity_mismatch", "wrong_tool": "identity_mismatch",
    "wrong_invocation": "identity_mismatch", "bad_digest": "output_rejected", "bad_size": "output_rejected",
    "extra_field": "output_rejected", "sensitive": "output_rejected", "evidence_secret": "output_rejected",
}


@pytest.mark.parametrize("mode,kind", sorted(FAILURES.items()))
def test_each_failure_is_recorded_explained_never_retried_and_leaks_nothing(world, mode, kind):
    world.fake.mode = mode
    d = admit(world)
    r = start(world, d)
    assert r.status_code == 202, r.text
    run = world.api.get(f"/ecommerce/diagnostics/runs/{r.json()['run_id']}", "investigation_runner").json()
    assert run["status"] == "failed" and run["error_kind"] == kind and run["result"] is None
    assert run["error_message"] == msg.EXPLANATIONS[kind]
    assert len(world.fake.calls) == 1                                          # no retry inside the client or the worker
    assert not any(s in json.dumps(run) + r.text for s in SECRETS)
    assert world.gov._open[d].completed                                        # governance was told the run failed
    again = start(world, d)                                                    # the same decision cannot be run again
    assert again.status_code in (202, 403, 409) and len(world.fake.calls) == 1
    if again.status_code == 202:
        assert again.headers.get("idempotent-replay") == "true"                # the identical request replays the stored answer only


def test_a_completed_run_whose_diagnostic_reported_a_guard_refusal_is_explained(world, monkeypatch):
    refusal = {"diagnostic_name": "check_missing_values", "status": "error", "severity": "unknown",
               "summary": "The connection was refused by the read-only guard (identity_not_verified).", "evidence": [], "affected_records": [],
               "observed_value": None, "expected_value": None, "error_code": "ECOM-GUARD-REFUSED", "recommended_next_step": None,
               "parameters": {}, "notes": [], "evaluated_at": "2026-12-12T00:00:00+00:00"}
    rc.validate_result("check_missing_values", refusal)                        # the contract itself accepts an error result
    import tests.test_p93_api as t
    monkeypatch.setattr(t, "good_result", lambda tool: dict(refusal, diagnostic_name=tool))
    d = admit(world)
    run_id = start(world, d).json()["run_id"]
    run = world.api.get(f"/ecommerce/diagnostics/runs/{run_id}", "investigation_runner").json()
    assert run["status"] == "completed" and run["result"]["error_code"] == "ECOM-GUARD-REFUSED"
    assert run["diagnostic_message"] == msg.RESULT_CODE_EXPLANATIONS["ECOM-GUARD-REFUSED"] and "error_message" not in run


def test_invalid_tool_arguments_are_refused_at_admission_and_nothing_is_called(world):
    r = world.api.post("/assistant/invocations/admit", "investigation_runner",
                       json={"capability_id": "ecommerce.check_missing_values", "arguments": {"table": "x; DROP TABLE y"},
                             "registry_digest": __import__("app.assistant_gov.registry", fromlist=["x"]).APPROVED_REGISTRY_DIGEST})
    assert r.status_code == 200 and r.json()["allowed"] is False
    assert start(world, "agd-" + "1" * 32, args={"table": "x; DROP TABLE y"}).status_code == 403
    assert world.fake.calls == []


def test_the_client_has_no_retry_loop():
    text = (ROOT / "app/integrations/ecommerce_service_client.py").read_text(encoding="utf-8")
    assert text.count("self._http.post(") == 1 and not re.search(r"\b(retry|retries|backoff|attempt)\b", text, flags=re.I)
    code = (ROOT / "app/services/ecommerce_diagnostics.py").read_text(encoding="utf-8")
    assert code.count("self.client.call(") == 1


# ----------------------------------------------------------------- connectivity verification (4.4), offline
def connect_with(**raw):
    record: list = []
    return EcommerceDiagnosticsService(connect=sqlite_connect(make_db(), record=record, **raw)), record


def refusal_kind(**raw) -> tuple[str, list[str]]:
    svc, record = connect_with(**raw)
    result = svc.check_ecommerce_target()
    assert result.error_code == dx.ECOM_GUARD_REFUSED, result.summary
    ev = result.to_dict()["evidence"][0]
    assert not any("ecom_" in q for raw_ in record for q in raw_.executed)       # no diagnostic statement was sent
    return ev["reason"], ev["details"]


def test_a_verified_connection_proves_every_required_fact():
    svc, _ = connect_with()
    result = svc.check_ecommerce_target()
    v = result.to_dict()["evidence"][0]["verification"]
    assert result.status == "ok" and v["database"] == "dataops_ecommerce_demo" and v["authentication"] == "windows_integrated"
    assert v["expected_reader"] is True and v["impersonation"] is False and v["read_only_verified"] is True
    assert v["dataops_sim_accessible"] == 0 and v["writable_table_count"] == 0 and v["query_timeout_seconds"] == 30
    assert READER not in json.dumps(result.to_dict())                              # the account name itself is never reported


@pytest.mark.parametrize("raw,reason,detail", [
    ({"identity": identity_row(database_name="dataops_sim")}, "identity_not_verified", "database_mismatch"),
    ({"identity": identity_row(effective_login="FIXTUREPC\\someone", original_login="FIXTUREPC\\someone")}, "identity_not_verified", "unexpected_principal"),
    ({"identity": identity_row(original_login="FIXTUREPC\\admin")}, "identity_not_verified", "impersonation_detected"),
    ({"identity": identity_row(effective_login="sa", original_login="sa")}, "identity_not_verified", "not_a_windows_login"),
    ({"identity": identity_row(effective_login="OTHERPC\\dq_reader", original_login="OTHERPC\\dq_reader")}, "identity_not_verified",
     "unexpected_principal_domain"),
    ({"identity": None}, "identity_not_verified", "identity_row_missing"),
    ({"permissions": permission_row(can_access_dataops_sim=1)}, "dataops_sim_accessible", None),
    ({"permissions": permission_row(can_access_dataops_sim=None)}, "dataops_sim_accessible", None),
    ({"permissions": permission_row(writable_table_count=1)}, "read_only_not_verified", None),
    ({"permissions": None}, "read_only_not_verified", None),
])
def test_each_connectivity_violation_is_refused_with_its_own_reason_and_no_data_statement(raw, reason, detail):
    got, details = refusal_kind(**raw)
    assert got == reason and (detail is None or detail in details)


def test_every_write_capability_makes_the_read_only_check_fail():
    from tests.dq_support import WRITE_CAPABLE_FLAGS
    for flag in WRITE_CAPABLE_FLAGS:
        got, _ = refusal_kind(permissions=permission_row(**{flag: 1}))
        assert got == "read_only_not_verified", flag


def test_a_database_that_cannot_be_reached_is_a_guard_refusal_not_a_fallback():
    from tests.ecommerce_support import FakeEngine
    from contextlib import contextmanager
    from app.ecommerce.guard import verified_ecommerce_connection

    class S:
        db_server, db_auth_mode, db_login_timeout_seconds = "localhost\\SQLEXPRESS03", "windows", 5

    engine = FakeEngine(SqliteRaw(make_db()), connect_error=RuntimeError("Server=SECRET-HOST;PWD=hunter2"))
    with pytest.raises(GuardRefusal) as caught:
        with verified_ecommerce_connection(S(), engine_factory=lambda *a, **k: engine):
            pass
    assert caught.value.kind == "connection_failed" and "hunter2" not in str(caught.value) and "SECRET-HOST" not in str(caught.value)


@pytest.mark.parametrize("server,mode,kind", [("localhost\\SQLEXPRESS03", "sql", "windows_authentication_required"),
                                              ("prod-sql.example.com", "windows", "non_local_server")])
def test_sql_authentication_and_remote_servers_are_refused_before_any_engine_is_built(server, mode, kind):
    from app.ecommerce.guard import verified_ecommerce_connection

    class S:
        db_server, db_auth_mode, db_login_timeout_seconds = server, mode, 5

    built: list = []
    with pytest.raises(GuardRefusal) as caught:
        with verified_ecommerce_connection(S(), engine_factory=lambda *a, **k: built.append(1)):
            pass
    assert caught.value.kind == kind and built == []
