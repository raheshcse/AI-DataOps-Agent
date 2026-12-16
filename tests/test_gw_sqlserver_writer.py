"""The real restricted SQL Server write adapter, tested as PRODUCTION CODE against a fake DB-API connection.

Nothing here connects to a database. The fake (``tests.sqlserver_fake``) only understands the adapter's fixed statement shapes
and records every statement, so these tests prove what the adapter sends, what it refuses before redeeming the grant, and how
each failure ends.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.gateway.execution import ExecutionBudget, GrantRejected, GrantSigner, StatementPlan, WriterUnavailable
from app.gateway.environments import WriteTarget
from app.gateway.real import RealWritePrerequisites
from app.writer.sqlserver import SqlServerWriteAdapter
from tests.sqlserver_fake import VERIFIER, WRITER, FakeDriverError, FakeSql

DB, SCHEMA, TABLE, KEY = "dataops_gateway_test", "dbo", "customers", "customer_id"
TARGET = WriteTarget("sim-nonprod", DB, SCHEMA, TABLE, KEY, frozenset({"status", "tier"}))
SEED = {str(i): {"customer_id": i, "status": "on_hold", "tier": "bronze", "email_hash": f"h{i}"} for i in (1, 2, 3)}
SIGNER = GrantSigner(b"unit-test-grant-key-" + b"u" * 32)
PREREQ = RealWritePrerequisites(WRITER, "grants-ref", "infra-ref", 1)
NOW = datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc)


def params(keys=(1,), new=None, before=None, **over):
    new = {"status": "shipped"} if new is None else new
    before = before if before is not None else {str(k): {f: SEED[str(k)].get(f) for f in new} for k in keys}
    p = {"environment_id": "sim-nonprod", "database": DB, "db_schema": SCHEMA, "table": TABLE, "key_column": KEY,
         "key_values": list(keys), "new_values": new, "expected_before": before}
    p.update(over)
    return p


def grant_for(plan, *, signer=SIGNER, expires=NOW + timedelta(seconds=60), digest=None):
    g = {"grant_id": "grt-" + secrets.token_hex(16), "operation_id": "op-" + "0" * 32, "approval_request_id": "apr-x",
         "claim_ref": "exd-x", "binding_digest": "b" * 64, "plan_digest": digest or plan.digest, "nonce": secrets.token_hex(16),
         "key_id": signer.key_id, "issued_at": "2026-12-16T03:00:00.000000Z",
         "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%S.%fZ")}
    g["seal"] = signer.seal(g)
    return g


class Redeemer:
    def __init__(self):
        self.used: list[str] = []

    def __call__(self, grant_id: str) -> bool:
        if grant_id in self.used:
            return False
        self.used.append(grant_id)
        return True


def make(server: FakeSql | None = None, *, connect=None, prereq=PREREQ, activation="act-ref", targets=(TARGET,), **kw):
    server = server or FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
    adapter = SqlServerWriteAdapter(connect=connect or server.connector(WRITER), signer=SIGNER, targets=targets, prerequisites=prereq,
                                    activation=activation, clock=lambda: NOW, **kw)
    return server, adapter


def budget(total=30.0):
    return ExecutionBudget(total, 5.0)


def run(adapter, p=None, *, redeem=None, bud=None, **gk):
    plan = StatementPlan.from_parameters(p or params())
    return adapter.apply(grant_for(plan, **gk), plan, redeem=redeem or Redeemer(), budget=bud or budget())


# ------------------------------------------------------------------------------------------ readiness (fail closed)
def test_it_is_not_ready_until_every_prerequisite_is_present_and_then_refuses_before_connecting():
    for prereq, activation, connect, expect in (
            (RealWritePrerequisites("", "", "", 0), "", None, {"writer_identity_not_approved", "writer_sql_grants_not_approved",
                                                                "write_infrastructure_not_approved", "write_target_not_approved",
                                                                "writer_connection_not_configured", "real_writer_not_activated"}),
            (PREREQ, "", "x", {"real_writer_not_activated"}),
            (RealWritePrerequisites("TESTHOST\\dq_reader", "g", "i", 1), "act", "x", {"writer_identity_forbidden"}),
            (RealWritePrerequisites("dataops_app", "g", "i", 1), "act", "x", {"writer_identity_forbidden"}),
            (RealWritePrerequisites("TESTHOST\\Administrator", "g", "i", 1), "act", "x", {"writer_identity_forbidden"})):
        server = FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
        _, adapter = make(server, connect=(server.connector(WRITER) if connect else None), prereq=prereq, activation=activation)
        if connect is None:
            adapter.connect = None
        assert expect <= set(adapter.readiness()), adapter.readiness()
        with pytest.raises(WriterUnavailable):
            run(adapter)
        assert server.log == [] and server.writes() == []


def test_a_fully_configured_adapter_reports_ready():
    _, adapter = make()
    assert adapter.readiness() == ()


# ------------------------------------------------------------------------------------------ the happy path
def test_it_sends_only_the_fixed_parameterised_statements_and_changes_only_the_authorised_cell():
    server, adapter = make()
    before = server.snapshot()
    result = run(adapter)
    assert (result.status, result.rows_affected, result.reason, result.identity) == ("committed", 1, "ok", WRITER)
    after = server.snapshot()
    assert after["1"]["status"] == "shipped" and {k: v for k, v in after["1"].items() if k != "status"} == \
        {k: v for k, v in before["1"].items() if k != "status"}
    assert after["2"] == before["2"] and after["3"] == before["3"]
    sent = [s for _, s, _ in server.log]
    assert sent[1:3] == ["SET XACT_ABORT ON", "SET LOCK_TIMEOUT 5000"]
    assert sent[3] == "SELECT [status] FROM [dbo].[customers] WITH (UPDLOCK, ROWLOCK, HOLDLOCK) WHERE [customer_id] = ?"
    assert sent[4] == "UPDATE [dbo].[customers] SET [status] = ? WHERE [customer_id] = ? AND [status] = ?"
    params_sent = [p for _, s, p in server.log if s.startswith("UPDATE")][0]
    assert params_sent == ("shipped", "1", "on_hold")          # every value is a bound parameter
    assert not any("shipped" in s or "on_hold" in s for s in sent)
    assert server.commits == 1 and server.rollbacks == 1       # the single rollback ends the read-only identity check


def test_several_keys_and_columns_and_a_null_expectation_use_the_fixed_shape():
    rows = {"1": {"customer_id": 1, "status": "a", "tier": None, "x": 1}, "2": {"customer_id": 2, "status": "a", "tier": "s", "x": 2}}
    server = FakeSql(DB, SCHEMA, TABLE, KEY, rows)
    _, adapter = make(server)
    p = params((1, 2), {"status": "b", "tier": "gold"}, {"1": {"status": "a", "tier": None}, "2": {"status": "a", "tier": "s"}})
    assert run(adapter, p).rows_affected == 2
    updates = [s for s in server.statements() if s.startswith("UPDATE")]
    assert updates == ["UPDATE [dbo].[customers] SET [status] = ?, [tier] = ? WHERE [customer_id] = ? AND [status] = ? AND [tier] IS NULL",
                       "UPDATE [dbo].[customers] SET [status] = ?, [tier] = ? WHERE [customer_id] = ? AND [status] = ? AND [tier] = ?"]
    assert server.rows["1"]["tier"] == "gold" and server.rows["2"]["x"] == 2


# ------------------------------------------------------------------------------------------ refused BEFORE the grant is spent
@pytest.mark.parametrize("case", ["seal", "digest", "expired", "template", "database", "protected", "table", "key_in_fields",
                                  "field_not_permitted", "too_many_keys", "before_incomplete"])
def test_the_adapter_refuses_before_connecting_or_redeeming(case):
    server, adapter = make()
    redeem = Redeemer()
    p = params()
    gk: dict = {}
    if case == "seal":
        plan = StatementPlan.from_parameters(p)
        g = grant_for(plan)
        g["nonce"] = "tampered"
        with pytest.raises(GrantRejected) as exc:
            adapter.apply(g, plan, redeem=redeem, budget=budget())
        assert exc.value.code == "grant_seal_invalid"
        assert redeem.used == [] and server.log == []
        return
    if case == "digest":
        gk["digest"] = "0" * 64
    elif case == "expired":
        gk["expires"] = NOW - timedelta(seconds=1)
    elif case == "database":
        p = params(database="dataops_other_test")
    elif case == "protected":
        p = params(database="dataops_ecommerce_demo")
    elif case == "table":
        p = params(table="orders")
    elif case == "key_in_fields":
        p = params(new={"customer_id": 5}, before={"1": {"customer_id": 1}})
    elif case == "field_not_permitted":
        p = params(new={"email_hash": "z"}, before={"1": {"email_hash": "h1"}})
    elif case == "too_many_keys":
        p = params(tuple(range(1, 27)), before={str(k): {"status": "on_hold"} for k in range(1, 27)})
    elif case == "template":
        plan = StatementPlan.from_parameters(p)
        object.__setattr__(plan, "template_id", "other_template")
        with pytest.raises(GrantRejected):
            adapter.apply(grant_for(plan), plan, redeem=redeem, budget=budget())
        assert redeem.used == [] and server.log == []
        return
    elif case == "before_incomplete":
        plan = StatementPlan.from_parameters(p)
        object.__setattr__(plan, "expected_before", {})
        with pytest.raises(GrantRejected):
            adapter.apply(grant_for(plan), plan, redeem=redeem, budget=budget())
        assert redeem.used == [] and server.log == []
        return
    with pytest.raises(GrantRejected):
        run(adapter, p, redeem=redeem, **gk)
    assert redeem.used == [] and server.log == [] and server.snapshot() == FakeSql(DB, SCHEMA, TABLE, KEY, SEED).snapshot()


@pytest.mark.parametrize("kw,code", [
    ({"login": "TESTHOST\\someone_else"}, "login_mismatch"),
    ({"effective": "TESTHOST\\impersonated"}, "impersonation_detected"),
    ({"sysadmin": 1}, "login_too_privileged"),
    ({"owner": 1}, "login_too_privileged"),
    ({"table_update": 1}, "writer_has_table_level_update"),
    ({"table_insert": 1}, "login_has_insert_or_delete"),
    ({"table_delete": 1}, "login_has_insert_or_delete"),
    ({"db": "dataops_sim"}, "live_target_mismatch"),
])
def test_a_connection_that_is_not_the_approved_least_privilege_writer_is_refused_before_redeeming(kw, code):
    server = FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
    kw = dict(kw)
    login = kw.pop("login", WRITER)
    _, adapter = make(server, connect=server.connector(login, **kw))
    redeem = Redeemer()
    with pytest.raises(GrantRejected) as exc:
        run(adapter, redeem=redeem)
    assert exc.value.code == code and redeem.used == [] and server.writes() == []


def test_the_read_only_login_dq_reader_can_never_write():
    server = FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
    prereq = RealWritePrerequisites("TESTHOST\\dq_reader", "g", "i", 1)
    _, adapter = make(server, prereq=prereq, connect=server.connector("TESTHOST\\dq_reader"))
    assert "writer_identity_forbidden" in adapter.readiness()
    with pytest.raises(WriterUnavailable):
        run(adapter)
    assert server.log == []


def test_a_connection_failure_is_unavailable_and_never_leaks_driver_details():
    server = FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
    server.connect_raises = True
    _, adapter = make(server)
    redeem = Redeemer()
    with pytest.raises(WriterUnavailable) as exc:
        run(adapter, redeem=redeem)
    assert exc.value.code == "writer_connection_failed" and "hunter2" not in repr(exc.value) and redeem.used == []


# ------------------------------------------------------------------------------------------ single use
def test_a_replayed_grant_is_refused_and_nothing_is_written_twice():
    server, adapter = make()
    plan = StatementPlan.from_parameters(params())
    g, redeem = grant_for(plan), Redeemer()
    assert adapter.apply(g, plan, redeem=redeem, budget=budget()).status == "committed"
    with pytest.raises(GrantRejected) as exc:
        adapter.apply(g, plan, redeem=redeem, budget=budget())
    assert exc.value.code == "grant_not_redeemable" and server.commits == 1 and len(server.writes()) == 1


# ------------------------------------------------------------------------------------------ rollback paths
def test_expected_before_mismatch_rolls_everything_back():
    server, adapter = make()
    server.rows["2"]["status"] = "changed_by_someone"
    p = params((1, 2), {"status": "shipped"}, {"1": {"status": "on_hold"}, "2": {"status": "on_hold"}})
    result = run(adapter, p)
    assert (result.status, result.rows_affected, result.reason) == ("rolled_back", 0, "expected_before_mismatch")
    assert server.rows["1"]["status"] == "on_hold" and server.commits == 0 and server.writes() == []


def test_a_missing_or_duplicated_key_rolls_back():
    server, adapter = make()
    assert run(adapter, params((9,), before={"9": {"status": "on_hold"}})).reason == "key_not_unique_or_missing"
    server.duplicates.add("1")
    assert run(adapter, params()).reason == "key_not_unique_or_missing"
    assert server.commits == 0 and server.writes() == []


def test_a_wrong_row_count_rolls_back_every_key():
    server, adapter = make()
    server.update_affects = 2
    result = run(adapter, params((1, 2), before={"1": {"status": "on_hold"}, "2": {"status": "on_hold"}}))
    assert (result.status, result.reason) == ("rolled_back", "row_count_mismatch")
    assert server.commits == 0 and server.rows["1"]["status"] == "on_hold" and server.rows["2"]["status"] == "on_hold"


def test_a_statement_error_rolls_back_with_a_closed_code_and_no_driver_text():
    server, adapter = make()
    server.fail_update = True
    result = run(adapter)
    assert (result.status, result.reason) == ("rolled_back", "statement_error")
    assert "secret" not in result.as_json() and server.commits == 0 and server.rows["1"]["status"] == "on_hold"


def test_if_the_rollback_itself_fails_the_outcome_is_unknown_not_failed():
    server, adapter = make()
    server.update_affects = 0
    server.rollback_raises = True
    # the identity check's own rollback is not part of the write transaction; make only the write rollback fail
    plan = StatementPlan.from_parameters(params())
    conn_rollback = server.connector(WRITER)
    calls = {"n": 0}

    def connect(db):
        conn = conn_rollback(db)
        real = conn.rollback

        def rb():
            calls["n"] += 1
            if calls["n"] == 1:
                server.rollback_raises = False
                return real()
            server.rollback_raises = True
            return real()
        conn.rollback = rb
        return conn

    _, adapter = make(server, connect=connect)
    with pytest.raises(RuntimeError):
        adapter.apply(grant_for(plan), plan, redeem=Redeemer(), budget=budget())


# ------------------------------------------------------------------------------------------ late-commit fencing and unknown outcomes
def test_a_cancelled_execution_does_not_commit():
    server, adapter = make()
    bud = budget()
    bud.cancel.set()                         # the Gateway has already given up on this execution
    result = run(adapter, bud=bud)
    assert (result.status, result.reason) == ("rolled_back", "fenced_after_timeout")
    assert server.commits == 0 and server.rows["1"]["status"] == "on_hold"


def test_a_spent_budget_does_not_commit():
    server = FakeSql(DB, SCHEMA, TABLE, KEY, SEED)
    ticks = iter([0.0, 100.0, 100.0, 100.0, 100.0])
    _, adapter = make(server, monotonic=lambda: next(ticks))
    result = run(adapter, bud=budget(30.0))
    assert (result.status, result.reason) == ("rolled_back", "budget_exceeded_before_commit")
    assert server.commits == 0 and server.rows["1"]["status"] == "on_hold"


def test_an_error_during_commit_is_raised_as_unknown_never_reported():
    server, adapter = make()
    server.commit_applies_then_raises = True            # the change was committed and the answer was lost
    with pytest.raises(FakeDriverError):
        run(adapter)
    assert server.rows["1"]["status"] == "shipped"      # the adapter could not know; the Gateway must settle it as UNCERTAIN


# ------------------------------------------------------------------------------------------ static guarantees
def test_the_adapter_source_has_no_arbitrary_sql_path_and_no_credentials():
    src = (Path(__file__).resolve().parents[1] / "app" / "writer" / "sqlserver.py").read_text(encoding="utf-8")
    assert "Trusted_Connection=yes" in src and "TrustServerCertificate=no" in src and "Encrypt=yes" in src
    for banned in ("PWD=", "UID=", "TrustServerCertificate=yes", "executemany", "exec(", "eval(", "DELETE FROM", "INSERT INTO",
                   "DROP ", "ALTER ", "GRANT ", "CREATE ", "os.system", "shell=True"):
        assert banned not in src, banned
    # the only statements that are ever built contain identifiers from the validated plan, never a value
    assert len(re.findall(r"cur\.execute\(", src)) >= 6
    assert not re.search(r"environ\.get\(\"[A-Z_]*(PASSWORD|SECRET|TOKEN|KEY)", src)
