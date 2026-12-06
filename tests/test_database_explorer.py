"""Multi-database explorer: the shared manager, the /api/v1/databases routes and the dashboard page.

Everything runs offline against throw-away SQLite files, one per database name, so each source really is a separate
database. NOTHING here proves a connection to the Windows SQL Server: that has to be run on that machine (see
docs/database-explorer.md). What is proved here is the logic: separation, read-only statements, validation, independent
failure, the reader-only rule for the Ecommerce source, and that no governance setting is touched."""

from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from streamlit.testing.v1 import AppTest

from app.config import Settings
from app.db import explorer as ex
from app.db.explorer import SPECS, DatabaseExplorer, ExplorerError, spec_for
from dashboard import runtime
from dashboard.ops_client import OpsClient
from tests.api_support import API_TOKENS, api  # noqa: F401  (api is a fixture)
from tests.test_phase10_dashboard_app import APP, go, text_of

SECRET_VALUE = "hunter2-secret-value"


def settings(**kw):
    base = dict(db_server="localhost\\SQLEXPRESS03", db_name="dataops_sim", db_auth_mode="windows")
    return Settings(_env_file=None, **{**base, **kw})


@pytest.fixture
def dbs(tmp_path):
    """One SQLite file per database name, each with different tables and data."""
    def make(name, ddl, rows):
        path = tmp_path / f"{name}.db"
        con = sqlite3.connect(path)
        for stmt in ddl:
            con.execute(stmt)
        for stmt, params in rows:
            con.execute(stmt, params)
        con.commit()
        con.close()
        return path

    paths = {
        "dataops_sim": make("dataops_sim", ["CREATE TABLE incident_records (incident_id TEXT PRIMARY KEY, title TEXT)",
                                            "CREATE TABLE pipeline_runs (run_id INTEGER PRIMARY KEY, status TEXT, api_token TEXT, blob BLOB)"],
                            [("INSERT INTO incident_records VALUES (?, ?)", (f"INC-{i:04d}", f"sim incident {i}")) for i in range(1, 8)]
                            + [("INSERT INTO pipeline_runs VALUES (?, ?, ?, ?)", (1, "success", SECRET_VALUE, b"\x00\x01"))]),
        "dataops_sim_test": make("dataops_sim_test", ["CREATE TABLE incident_records (incident_id TEXT PRIMARY KEY, title TEXT)"],
                                 [("INSERT INTO incident_records VALUES (?, ?)", ("INC-9001", "TEST ONLY incident"))]),
        "dataops_demo_test": make("dataops_demo_test", ["CREATE TABLE empty_table (id INTEGER PRIMARY KEY)"], []),
        "dataops_ecommerce_demo": make("dataops_ecommerce_demo", ["CREATE TABLE ecom_orders (order_id TEXT PRIMARY KEY, status TEXT)"],
                                       [("INSERT INTO ecom_orders VALUES (?, ?)", ("o1", "delivered"))]),
    }
    return paths


def explorer(dbs, *, identity=None, opened=None, down=(), **kw):
    def factory(_settings, spec):
        if opened is not None:
            opened.append(spec.name)
        if spec.name in down:
            raise OperationalError("connect", {}, Exception("login failed for server DEVBOX pw=hunter2"))
        return create_engine(f"sqlite:///{dbs[spec.name]}")

    ok = {"database_name": "dataops_ecommerce_demo", "effective_login": "DEVBOX\\dq_reader",
          "original_login": "DEVBOX\\dq_reader", "machine_name": "DEVBOX"}
    return DatabaseExplorer(settings(**kw), engine_factory=factory, identity_reader=lambda conn, spec: identity if identity is not None else ok)


# --------------------------------------------------------------------------------------------- sources and separation
def test_exactly_the_four_databases_are_sources_and_only_ecommerce_is_reader_only():
    assert [s.name for s in SPECS] == ["dataops_sim", "dataops_sim_test", "dataops_demo_test", "dataops_ecommerce_demo"]
    assert [s.key for s in SPECS if s.reader_only] == ["ecommerce"]
    with pytest.raises(ExplorerError) as exc:
        spec_for("master")
    assert exc.value.code == "unknown_database"


def test_each_source_returns_only_its_own_data_and_names_itself(dbs):
    e = explorer(dbs)
    sim = e.rows("sim", "main", "incident_records")
    test = e.rows("sim_test", "main", "incident_records")
    assert sim["source"]["database"] == "dataops_sim" and test["source"]["database"] == "dataops_sim_test"
    assert sim["total"] == 7 and test["total"] == 1
    assert {r["incident_id"] for r in test["rows"]} == {"INC-9001"}
    assert not {r["incident_id"] for r in sim["rows"]} & {"INC-9001"}  # test data never leaks into the simulator view
    assert [t["table"] for t in e.tables("demo_test")["items"]] == ["empty_table"]


def test_the_recovery_allowlist_is_reported_but_never_changed(dbs):
    s = settings(recovery_target_allowlist="dataops_demo_test")
    e = DatabaseExplorer(s, engine_factory=explorer(dbs)._engine_factory, identity_reader=explorer(dbs)._identity)
    flags = {x["key"]: (x["recovery_allowlisted"], x["recovery_eligible"]) for x in (e.source(sp) for sp in SPECS)}
    assert flags == {"sim": (False, False), "sim_test": (False, False), "demo_test": (True, True), "ecommerce": (False, False)}
    assert s.recovery_target_allowlist == "dataops_demo_test" and s.recovery_targets() == frozenset({"dataops_demo_test"})


# --------------------------------------------------------------------------------------------- health and failure isolation
def test_health_checks_every_database_and_one_failure_does_not_affect_the_others(dbs):
    items = {i["key"]: i for i in explorer(dbs, down=("dataops_sim_test",)).health_all()}
    assert {k: v["status"] for k, v in items.items()} == {"sim": "ok", "sim_test": "unavailable", "demo_test": "ok", "ecommerce": "ok"}
    blob = repr(items)
    assert "hunter2" not in blob and "DEVBOX" not in blob and "login failed" not in blob  # no driver text or secrets


def test_an_unavailable_database_is_a_clean_error_for_tables_and_rows(dbs):
    e = explorer(dbs, down=("dataops_sim",))
    with pytest.raises(ExplorerError) as exc:
        e.tables("sim")
    assert exc.value.code == "unavailable" and "hunter2" not in exc.value.message
    assert e.tables("sim_test")["table_count"] == 1  # the other database still works


def test_connections_are_short_lived_and_nothing_is_kept_open(dbs):
    engines = []
    real = create_engine

    def factory(_s, spec):
        eng = real(f"sqlite:///{dbs[spec.name]}")
        engines.append(eng)
        return eng

    e = DatabaseExplorer(settings(), engine_factory=factory)
    e.tables("sim")
    e.rows("sim", "main", "incident_records")
    assert len(engines) == 2  # a fresh engine per call ...
    assert not hasattr(e, "_engines") and not hasattr(e, "_pool")  # ... and the manager keeps none


# --------------------------------------------------------------------------------------------- tables and paging
def test_tables_have_schema_column_and_record_counts(dbs):
    items = {(t["schema"], t["table"]): t for t in explorer(dbs).tables("sim")["items"]}
    assert items[("main", "incident_records")]["rows"] == 7 and items[("main", "incident_records")]["columns"] == 2
    assert items[("main", "pipeline_runs")]["rows"] == 1


def test_pages_are_ordered_do_not_overlap_and_report_totals(dbs):
    e = explorer(dbs)
    p1, p2, p3 = (e.rows("sim", "main", "incident_records", page=n, page_size=3) for n in (1, 2, 3))
    ids = [r["incident_id"] for p in (p1, p2, p3) for r in p["rows"]]
    assert ids == [f"INC-{i:04d}" for i in range(1, 8)]
    assert p1["total"] == 7 and p1["page_count"] == 3 and p1["order_by"] == ["incident_id"] and len(p3["rows"]) == 1
    assert e.rows("sim", "main", "incident_records", page=9, page_size=3)["rows"] == []  # past the end: empty, not an error


def test_empty_tables_are_honest_and_secrets_and_binary_values_are_not_shown(dbs):
    assert explorer(dbs).rows("demo_test", "main", "empty_table")["rows"] == []
    row = explorer(dbs).rows("sim", "main", "pipeline_runs")["rows"][0]
    assert row["api_token"] == "[hidden]" and SECRET_VALUE not in repr(row) and row["blob"] == "<binary 2 bytes>"


@pytest.mark.parametrize("schema,table", [("main", "x; DROP TABLE incident_records"), ("main", "nope"), ("other", "incident_records"),
                                          ("main", "incident_records--"), ("main", "incident_records]"), ("", "incident_records")])
def test_only_names_the_server_listed_are_ever_used_and_sql_cannot_be_supplied(dbs, schema, table):
    with pytest.raises(ExplorerError) as exc:
        explorer(dbs).rows("sim", schema, table)
    assert exc.value.code in ("invalid_name", "table_not_found")


@pytest.mark.parametrize("page,size", [(0, 10), (1, 0), (1, 101), (-1, 10), (100001, 10), ("1", 10)])
def test_page_numbers_are_bounded(dbs, page, size):
    with pytest.raises(ExplorerError) as exc:
        explorer(dbs).rows("sim", "main", "incident_records", page=page, page_size=size)
    assert exc.value.code == "invalid_page"


def test_every_statement_is_a_read(dbs):
    seen: list[str] = []

    def factory(_s, spec):
        eng = create_engine(f"sqlite:///{dbs[spec.name]}")
        event.listen(eng, "before_cursor_execute", lambda c, cur, stmt, *a: seen.append(stmt.strip().split()[0].upper()))
        return eng

    e = DatabaseExplorer(settings(), engine_factory=factory)
    e.health("sim"), e.tables("sim"), e.rows("sim", "main", "incident_records", page=2, page_size=2)
    assert seen and set(seen) <= {"SELECT", "PRAGMA"}


# --------------------------------------------------------------------------------------------- the reader-only source
def test_ecommerce_is_shown_only_to_the_dq_reader_identity(dbs):
    assert explorer(dbs).rows("ecommerce", "main", "ecom_orders")["total"] == 1
    other = {"database_name": "dataops_ecommerce_demo", "effective_login": "DEVBOX\\devuser", "original_login": "DEVBOX\\devuser",
             "machine_name": "DEVBOX"}
    e = explorer(dbs, identity=other)
    assert e.health("ecommerce")["status"] == "refused"
    for call in (lambda: e.tables("ecommerce"), lambda: e.rows("ecommerce", "main", "ecom_orders")):
        with pytest.raises(ExplorerError) as exc:
            call()
        assert exc.value.code == "refused" and "devuser" not in exc.value.message  # never falls back, never names the login
    assert e.health("sim")["status"] == "ok"  # the other sources do not need that identity


def test_an_impersonated_or_unknown_identity_is_refused(dbs):
    spoof = {"database_name": "dataops_ecommerce_demo", "effective_login": "DEVBOX\\dq_reader",
             "original_login": "DEVBOX\\devuser", "machine_name": "DEVBOX"}
    assert explorer(dbs, identity=spoof).health("ecommerce")["status"] == "refused"
    assert explorer(dbs, identity={}).health("ecommerce")["status"] == "refused"


def test_ecommerce_needs_windows_auth_and_a_local_server_and_never_even_connects_otherwise(dbs):
    for kw in ({"db_auth_mode": "sql", "db_user": "u", "db_password": "p"}, {"db_server": "otherhost\\SQLEXPRESS03"}):
        opened: list[str] = []
        e = explorer(dbs, opened=opened, **kw)
        assert e.health("ecommerce")["status"] == "refused" and "dataops_ecommerce_demo" not in opened


def test_the_default_identity_reader_fails_closed_without_sql_server(dbs):
    e = DatabaseExplorer(settings(), engine_factory=lambda s, sp: create_engine(f"sqlite:///{dbs[sp.name]}"))
    assert e.health("ecommerce")["status"] == "refused"  # SQLite cannot prove it is dq_reader, so it is not shown
    assert e.health("sim")["status"] == "ok"


def test_the_odbc_string_uses_the_shared_builder_with_windows_auth_and_no_secrets():
    from app.db.connection import build_odbc_connection_string
    for spec in SPECS:
        cs = build_odbc_connection_string(settings(), database=spec.name)
        assert f"DATABASE={spec.name};" in cs and "Trusted_Connection=yes" in cs and "PWD" not in cs and "UID" not in cs
    captured = {}
    real = ex.create_engine
    ex.create_engine = lambda url, **kw: captured.update(kw, url=url)  # the ODBC runtime is not needed to inspect the call
    try:
        ex._default_engine(settings(), SPECS[0])
    finally:
        ex.create_engine = real
    assert captured["poolclass"].__name__ == "NullPool" and captured["connect_args"] == {"timeout": 5}


# --------------------------------------------------------------------------------------------- HTTP API
def sub_app(e):
    return next(r.app for r in e.client.app.routes if getattr(r, "path", "") == "/api/v1")


@pytest.fixture
def env(api, dbs):  # noqa: F811
    e = api()
    sub_app(e).state.database_explorer_factory = lambda: explorer(dbs, down=("dataops_demo_test",))
    return e


def test_api_lists_all_four_with_independent_status(env):
    r = env.get("/databases", role="viewer")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert {i["key"]: i["status"] for i in r.json()["items"]} == {"sim": "ok", "sim_test": "ok", "demo_test": "unavailable", "ecommerce": "ok"}
    assert "never combined" in r.json()["note"]


def test_api_tables_rows_and_errors(env):
    assert env.get("/databases/sim/tables", role="viewer").json()["items"][0]["schema"] == "main"
    r = env.get("/databases/sim/tables/main/incident_records?page=2&page_size=3", role="viewer").json()
    assert r["source"]["database"] == "dataops_sim" and [x["incident_id"] for x in r["rows"]] == ["INC-0004", "INC-0005", "INC-0006"]
    assert env.get("/databases/nope/tables", role="viewer").status_code == 404
    assert env.get("/databases/sim/tables/main/missing", role="viewer").status_code == 404
    assert env.get("/databases/sim/tables/main/incident_records?page_size=101", role="viewer").status_code == 422
    down = env.get("/databases/demo_test/tables", role="viewer")
    assert down.status_code == 503 and down.json()["error"]["code"] == "database_unavailable" and "hunter2" not in down.text


def test_api_requires_authentication_and_is_get_only(env):
    assert env.get("/databases").status_code == 401
    assert env.get("/databases/sim/tables", role=None, headers={"Authorization": "Bearer wrong-token-0123456789abcdef"}).status_code == 401
    assert env.client.post("/api/v1/databases", headers={"Authorization": f"Bearer {API_TOKENS['viewer']}"}).status_code in (404, 405)
    assert env.client.delete("/api/v1/databases/sim/tables/main/incident_records",
                             headers={"Authorization": f"Bearer {API_TOKENS['viewer']}"}).status_code in (404, 405)


def test_the_permission_is_read_only_and_is_not_a_governance_permission():
    from app.api.v1.permissions import API_PERMISSIONS
    holders = {r for r, p in API_PERMISSIONS.items() if "database:read" in p}
    assert "governance_authority" not in holders and "viewer" in holders
    assert not any(p.startswith("database:") and p != "database:read" for perms in API_PERMISSIONS.values() for p in perms)


# --------------------------------------------------------------------------------------------- dashboard
def test_dashboard_page_shows_each_source_separately_with_real_rows(env):
    runtime.set_override("ops", OpsClient("http://testserver/api/v1", API_TOKENS["viewer"], http=env.client))
    try:
        at = AppTest.from_file(APP, default_timeout=30)
        at = go(at, "Database Explorer")
        text = text_of(at)
        assert "never combined" in text and "dataops_sim" in text and "dataops_sim_test" in text and "dataops_demo_test" in text
        assert "dataops_ecommerce_demo" in text and "incident_records" in text
        at.selectbox(key="dbx_key").set_value("sim_test")
        at.run()
        assert not at.exception
        text = text_of(at)
        assert "Source: Simulator test copy" in text and "dataops_sim_test" in text
        at.selectbox(key="dbx_key").set_value("demo_test")
        at.run()
        assert not at.exception and "is not available (unavailable)" in text_of(at)  # honest, per-source, no invented data
    finally:
        runtime.set_override("ops", None)
