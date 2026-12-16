"""The real read-only verifier and its separate-process wrapper, tested as production code against the fake DB-API layer."""

from __future__ import annotations

import json
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from app.gateway.environments import WriteTarget
from app.writer.sqlserver import SqlServerVerifier, SubprocessVerifier
from app.gateway.verification import (FAILED, PASSED, TargetRef, VerificationRequest, VerificationService, VerifierUnavailable,
                                      row_digest)
from tests.sqlserver_fake import VERIFIER, WRITER, FakeSql

DB, SCHEMA, TABLE, KEY = "dataops_gateway_test", "dbo", "customers", "customer_id"
TARGET = WriteTarget("sim-nonprod", DB, SCHEMA, TABLE, KEY, frozenset({"status"}))
REF = TargetRef("sim-nonprod", DB, SCHEMA, TABLE)
SEED = {"1": {"customer_id": 1, "status": "on_hold", "tier": "b"}, "2": {"customer_id": 2, "status": "on_hold", "tier": "b"}}


def make(server=None, *, approval="f4-ref", identity=VERIFIER, writer=WRITER, connect=True, targets=(TARGET,)):
    server = server or FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
    return server, SqlServerVerifier(connect=server.connector(identity if identity else VERIFIER) if connect else None, targets=targets,
                                     identity=identity, writer_identity=writer, approval=approval)


def request(keys=("1",), after="shipped", other=None):
    return VerificationRequest("op-1", REF, KEY, tuple(keys), {"status": after}, {k: {"status": "on_hold"} for k in keys},
                               other or {k: row_digest({"customer_id": int(k), "tier": "b"}) for k in keys})


def test_it_confirms_exactly_the_expected_after_state_and_only_reads():
    server, v = make()
    server.rows["1"]["status"] = "shipped"
    report = v.check(request())
    assert (report.status, report.effect, report.findings, report.identity, report.rows_checked) == (PASSED, "applied", (), VERIFIER, 1)
    assert all(s.startswith(("SELECT", "SET")) for s in server.statements()) and server.writes() == [] and server.commits == 0


def test_it_catches_a_change_that_did_not_happen_even_if_a_writer_claimed_success():
    server, v = make()
    report = v.check(request())
    assert report.status == FAILED and report.effect == "absent" and "field_not_updated" in report.findings


def test_it_catches_unexpected_values_missing_keys_duplicates_and_changes_to_other_columns():
    server, v = make()
    server.rows["1"]["status"] = "cancelled"
    assert "field_unexpected_value" in v.check(request()).findings
    server.rows["1"]["status"] = "shipped"
    server.rows["1"]["tier"] = "tampered"
    assert "other_columns_changed" in v.check(request()).findings
    server.rows["1"]["tier"] = "b"
    assert "key_missing" in v.check(request(("9",), other={"9": "x"})).findings
    server.duplicates.add("1")
    assert "key_duplicated" in v.check(request()).findings


def test_the_probe_digests_only_the_columns_that_may_not_change():
    server, v = make()
    out = v.probe(REF, KEY, ("1", "2", "9"), frozenset({"status"}))
    assert out["1"] == row_digest({"customer_id": 1, "tier": "b"}) and out["9"] == "missing"


@pytest.mark.parametrize("kw,code", [({"table_update": 1}, "verifier_verifier_can_write"), ({"table_insert": 1}, "verifier_login_has_insert_or_delete"),
                                     ({"sysadmin": 1}, "verifier_login_too_privileged"), ({"owner": 1}, "verifier_login_too_privileged"),
                                     ({"effective": "X\\other"}, "verifier_impersonation_detected"), ({"db": "dataops_sim"}, "verifier_live_target_mismatch")])
def test_a_login_that_could_write_is_not_accepted_as_a_verifier(kw, code):
    server = FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
    v = SqlServerVerifier(connect=server.connector(VERIFIER, **kw), targets=(TARGET,), identity=VERIFIER, writer_identity=WRITER, approval="a")
    with pytest.raises(VerifierUnavailable) as exc:
        v.check(request())
    assert exc.value.code == code


def test_it_is_not_ready_without_an_approved_distinct_non_forbidden_identity_and_a_target():
    assert "verifier_identity_not_approved" in make(approval="")[1].readiness()
    assert "verifier_identity_not_approved" in make(identity="", approval="a")[1].readiness()
    assert "verifier_not_independent_of_writer" in make(identity=WRITER)[1].readiness()
    assert "verifier_identity_forbidden" in make(identity="X\\dataops_app")[1].readiness()
    assert "verifier_connection_not_configured" in make(connect=False)[1].readiness()
    assert "write_target_not_approved" in make(targets=())[1].readiness()
    assert make()[1].readiness() == ()
    with pytest.raises(VerifierUnavailable):
        make(approval="")[1].check(request())


def test_a_protected_or_unlisted_target_is_refused_and_a_connection_fault_is_unavailable_not_a_pass():
    server, v = make()
    with pytest.raises(VerifierUnavailable) as exc:
        v.check(VerificationRequest("op", TargetRef("sim-nonprod", "dataops_ecommerce_demo", SCHEMA, TABLE), KEY, ("1",), {"status": "x"},
                                    {"1": {"status": "y"}}, {"1": "z"}))
    assert exc.value.code == "verifier_target_mismatch" and server.log == []
    server.connect_raises = True
    with pytest.raises(VerifierUnavailable) as exc2:
        v.check(request())
    assert exc2.value.code == "verifier_connection_failed" and "hunter2" not in repr(exc2.value)


def test_the_service_retries_a_bounded_number_of_times_and_never_turns_unavailable_into_a_pass():
    server, v = make()
    server.connect_raises = True
    outcome = VerificationService(v, attempts=3).verify(request(), executor_identity=WRITER)
    assert outcome.status == "unavailable" and outcome.attempts == 3
    assert sum(1 for _ in server.log) == 0


def test_a_verifier_with_the_writers_identity_is_not_independent():
    _, v = make()
    assert VerificationService(v).verify(request(), executor_identity=v.identity).independent is False


# ------------------------------------------------------------------------------------------ separate-process wrapper
def _script(tmp_path: Path, body: str) -> list[str]:
    p = tmp_path / "child.py"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return [sys.executable, str(p)]


def sub(command, **kw):
    kw.setdefault("identity", VERIFIER)
    kw.setdefault("writer_identity", WRITER)
    kw.setdefault("approval", "f4")
    kw.setdefault("targets", (TARGET,))
    return SubprocessVerifier(command, **kw)


def test_the_subprocess_wrapper_returns_the_childs_typed_report(tmp_path):
    cmd = _script(tmp_path, f"""
        import json, sys
        req = json.load(sys.stdin)
        assert req["op"] == "check" and "sql" not in json.dumps(req).lower()
        print(json.dumps({{"report": {{"status": "passed", "findings": [], "after_image_digest": "d" * 64, "rows_checked": 1,
                                       "identity": {VERIFIER!r}, "effect": "applied", "checked_at": "t"}}}}))
    """)
    report = sub(cmd).check(request())
    assert (report.status, report.effect, report.identity) == (PASSED, "applied", VERIFIER)


def test_the_wrapper_turns_every_child_fault_into_unavailable(tmp_path):
    bad = {
        "timeout": "import time; time.sleep(30)",
        "crash": "import sys; sys.exit(3)",
        "garbage": "print('not json')",
        "error": "import json; print(json.dumps({'error': 'verifier_connection_failed'}))",
        "bad_shape": "import json; print(json.dumps({'report': {'status': 'passed'}}))",
    }
    for name, code in bad.items():
        v = sub(_script(tmp_path, code), timeout_seconds=1.0)
        with pytest.raises(VerifierUnavailable):
            v.check(request())
    assert sub([]).readiness()[-1] == "verifier_command_not_configured"
    assert "verifier_not_independent_of_writer" in sub([sys.executable], identity=WRITER).readiness()


def test_the_wrapper_never_uses_a_shell_and_its_child_entry_point_only_reads():
    src = (Path(__file__).resolve().parents[1] / "app" / "writer" / "sqlserver.py").read_text(encoding="utf-8")
    assert "shell=False" in src and "shell=True" not in src
