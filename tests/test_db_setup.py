"""Open-source readiness: reproducible, non-destructive database provisioning.

Runs offline against SQLite files (one per database name). It proves the planning, repeat-safety, separation, seeding and
configuration logic. It does NOT prove CREATE DATABASE, real T-SQL types, Windows authentication or the dq_reader identity on
a real SQL Server: those need the setup run on a machine with SQL Server (docs/database-setup.md)."""

from __future__ import annotations

import ast
import re
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.dialects import mssql
from sqlalchemy.schema import CreateTable

import app.db.provision as prov
from app.config import Settings
from app.db.connection import build_odbc_connection_string, connection_safety_problems
from app.db.ecommerce_schema import ECOMMERCE_TABLE_NAMES, FILES, TABLE_COLUMNS, ecommerce_tables
from app.db.explorer import SPECS, DatabaseExplorer, spec_for
from app.db.provision import apply_all, assert_provisioning_allowed, plan_all
from app.db.reader_grants import reader_grant_sql
from app.db.safety import UnsafeTarget
from app.db.schema import TABLE_NAMES
from app.ecommerce.synthetic import SYNTHETIC_PREFIX, generate_synthetic
from app.ecommerce.target import ECOMMERCE_TABLES
from app.simulation.generator import generate_baseline

ROOT = Path(__file__).resolve().parents[1]
ALL = ["sim", "sim_test", "demo_test", "ecommerce"]


def settings(**kw):
    base = dict(db_server="localhost", db_name="dataops_sim", db_auth_mode="windows", app_env="test", db_trust_server_certificate=False)
    return Settings(_env_file=None, **{**base, **kw})


class SqliteProvisioner:
    """Stand-in for SQL Server: a database 'exists' when its file exists. Records every statement that runs."""

    def __init__(self, folder: Path):
        self.folder, self.statements = folder, []

    def _path(self, name):
        return self.folder / f"{name}.db"

    def database_exists(self, name):
        return self._path(name).exists()

    def create_database(self, name):
        assert name in {s.name for s in SPECS}, "only the four fixed names may ever be created"
        sqlite3.connect(self._path(name)).close()

    def engine(self, name):
        eng = create_engine(f"sqlite:///{self._path(name)}")
        event.listen(eng, "before_cursor_execute", lambda c, cur, stmt, *a: self.statements.append(stmt.strip()))
        return eng


@pytest.fixture
def prov_env(tmp_path):
    return SqliteProvisioner(tmp_path), tmp_path / "logs"


def counts(p, name):
    eng = p.engine(name)
    try:
        insp = inspect(eng)
        with eng.connect() as conn:
            from sqlalchemy import func, select, table
            return {t: conn.execute(select(func.count()).select_from(table(t))).scalar() for t in sorted(insp.get_table_names())}
    finally:
        eng.dispose()


# --------------------------------------------------------------------------------------------- synthetic data
def test_synthetic_data_is_deterministic_labelled_small_and_matches_the_schema():
    a, b = generate_synthetic(), generate_synthetic()
    assert a == b and generate_synthetic(seed=1) != a
    assert set(a) == set(ECOMMERCE_TABLE_NAMES) and 100 < sum(len(v) for v in a.values()) < 1000
    for table, rows in a.items():
        assert rows and all(set(r) == set(TABLE_COLUMNS[table]) for r in rows)
    assert all(r["customer_id"].startswith(SYNTHETIC_PREFIX) for r in a["ecom_customers"])
    assert all(r["order_id"].startswith(SYNTHETIC_PREFIX) for r in a["ecom_orders"])
    assert all("Synthetic" in r["geolocation_city"] for r in a["ecom_geolocation"])


def test_synthetic_rows_are_internally_consistent_even_though_the_tables_have_no_foreign_keys():
    d = generate_synthetic()
    orders, customers = {r["order_id"] for r in d["ecom_orders"]}, {r["customer_id"] for r in d["ecom_customers"]}
    assert {r["customer_id"] for r in d["ecom_orders"]} <= customers
    assert {r["order_id"] for r in d["ecom_order_items"]} == orders == {r["order_id"] for r in d["ecom_order_payments"]}
    assert {r["product_id"] for r in d["ecom_order_items"]} <= {r["product_id"] for r in d["ecom_products"]}
    assert {r["order_id"] for r in d["ecom_order_reviews"]} <= orders


# --------------------------------------------------------------------------------------------- the Ecommerce schema is preserved
def test_the_importer_and_the_provisioner_share_one_structure_and_nothing_was_added():
    import scripts.import_olist_dataset as importer
    assert importer.FILES is FILES  # moved, not copied
    assert set(ECOMMERCE_TABLE_NAMES) == set(ECOMMERCE_TABLES) and len(ECOMMERCE_TABLE_NAMES) == 9
    for name, table in ecommerce_tables.items():
        assert table.primary_key.columns.keys() == [] and not table.foreign_keys and not table.indexes
        assert all(c.nullable for c in table.columns)
        ddl = str(CreateTable(table).compile(dialect=mssql.dialect()))
        assert not re.search(r"PRIMARY KEY|FOREIGN KEY|CONSTRAINT|UNIQUE|CHECK|IDENTITY", ddl), name
    assert "order_purchase_timestamp DATETIME NULL" in str(CreateTable(ecommerce_tables["ecom_orders"]).compile(dialect=mssql.dialect()))
    assert "review_comment_message NVARCHAR(4000) NULL" in str(CreateTable(ecommerce_tables["ecom_order_reviews"]).compile(dialect=mssql.dialect()))


# --------------------------------------------------------------------------------------------- planning and applying
def test_planning_is_read_only_and_reports_everything_missing(prov_env):
    p, _ = prov_env
    plans = plan_all(p)
    assert [x.key for x in plans] == ALL and all(not x.exists and "create database" in x.actions for x in plans)
    assert not list(p.folder.glob("*.db")) and p.statements == []  # nothing created, nothing executed


def test_apply_creates_four_separate_databases_and_a_second_run_changes_nothing(prov_env):
    p, logs = prov_env
    first = apply_all(p, settings(), log_dir=logs)
    assert [x.status for x in first] == ["applied"] * 4
    sim = counts(p, "dataops_sim")
    assert set(TABLE_NAMES) <= set(sim) and sim == counts(p, "dataops_sim") and sim["orders"] > 0
    assert sim["customers"] == generate_baseline().expected_counts()["customers"]
    eco = counts(p, "dataops_ecommerce_demo")
    assert set(eco) == set(ECOMMERCE_TABLE_NAMES) and eco["ecom_orders"] == len(generate_synthetic()["ecom_orders"])
    before = {n: counts(p, n) for n in (s.name for s in SPECS)}
    again = apply_all(p, settings(), log_dir=logs)
    assert [x.status for x in again] == ["up_to_date"] * 4 and all(not x.actions for x in again)
    assert {n: counts(p, n) for n in before} == before  # repeatable: identical state
    assert [x.status for x in plan_all(p)] == ["up_to_date"] * 4


def test_the_four_databases_stay_separate(prov_env):
    p, logs = prov_env
    apply_all(p, settings(), ["sim_test"], log_dir=logs)
    assert [f.name for f in p.folder.glob("*.db")] == ["dataops_sim_test.db"]  # nothing else was created
    apply_all(p, settings(), log_dir=logs)
    assert not any(t.startswith("ecom_") for t in counts(p, "dataops_sim")) and not set(TABLE_NAMES) & set(counts(p, "dataops_ecommerce_demo"))
    assert not set(counts(p, "dataops_sim_test")) & set(ECOMMERCE_TABLE_NAMES)
    assert plan_all(p, ["not_a_database"]) == []
    with pytest.raises(Exception):
        spec_for("master")


def test_existing_data_is_never_overwritten_or_reseeded(prov_env):
    p, logs = prov_env
    apply_all(p, settings(), log_dir=logs)
    eng = p.engine("dataops_sim")
    with eng.begin() as c:
        c.exec_driver_sql("UPDATE customers SET full_name = 'LOCAL EDIT' WHERE customer_id = 1")
    eco = p.engine("dataops_ecommerce_demo")
    with eco.begin() as c:
        c.exec_driver_sql("DELETE FROM ecom_orders")  # a developer emptied one table on purpose
    apply_all(p, settings(), log_dir=logs)
    with eng.connect() as c:
        assert c.exec_driver_sql("SELECT full_name FROM customers WHERE customer_id = 1").scalar() == "LOCAL EDIT"
    assert counts(p, "dataops_ecommerce_demo")["ecom_orders"] == 0  # other tables still hold data, so nothing was re-loaded


def test_data_without_a_baseline_marker_is_a_conflict_and_is_not_seeded_over(prov_env):
    p, logs = prov_env
    p.create_database("dataops_sim_test")
    from app.db.schema import metadata
    eng = p.engine("dataops_sim_test")
    metadata.create_all(eng)
    with eng.begin() as c:
        c.exec_driver_sql("INSERT INTO products (product_id, sku, name, category, unit_price, is_active) VALUES (1,'X','x','c',1,1)")
    result = apply_all(p, settings(), ["sim_test"], log_dir=logs)[0]
    assert result.status == "conflict" and counts(p, "dataops_sim_test")["products"] == 1 and counts(p, "dataops_sim_test")["customers"] == 0


def test_no_destructive_statement_is_ever_issued(prov_env):
    p, logs = prov_env
    apply_all(p, settings(), log_dir=logs)
    apply_all(p, settings(), log_dir=logs)
    verbs = {s.split()[0].upper() for s in p.statements if s}
    assert verbs <= {"SELECT", "INSERT", "CREATE", "PRAGMA", "BEGIN", "COMMIT", "ROLLBACK", "WITH"}, verbs
    assert not any(re.search(r"\b(DROP|TRUNCATE|DELETE|ALTER)\b", s.upper()) for s in p.statements)


def test_olist_mode_creates_only_an_empty_database_and_never_loads_synthetic_rows(prov_env):
    p, logs = prov_env
    r = apply_all(p, settings(), ["ecommerce"], ecommerce_data="olist", log_dir=logs)[0]
    assert r.status == "applied" and counts(p, "dataops_ecommerce_demo") == {}  # the importer creates the tables
    other = SqliteProvisioner(p.folder / "none_mode")
    (p.folder / "none_mode").mkdir()
    none_mode = apply_all(other, settings(), ["ecommerce"], ecommerce_data="none", log_dir=logs)[0]
    eco = counts(other, "dataops_ecommerce_demo")
    assert none_mode.status == "applied" and set(eco) == set(ECOMMERCE_TABLE_NAMES) and sum(eco.values()) == 0  # tables, no rows


# --------------------------------------------------------------------------------------------- configuration safety
@pytest.mark.parametrize("kw,expected", [
    ({"db_server": "localhost", "db_trust_server_certificate": True}, 0),
    ({"db_server": "localhost\\SQLEXPRESS", "db_trust_server_certificate": True}, 0),
    ({"db_server": "sql.example.org,1433", "db_trust_server_certificate": True}, 1),
    ({"db_server": "sql.example.org", "db_encrypt": False}, 1),
    ({"db_server": "localhost", "db_trust_server_certificate": True, "app_env": "production"}, 1),
    ({"db_server": "sql.example.org", "db_trust_server_certificate": False, "db_encrypt": True}, 0),
])
def test_unsafe_tls_combinations_are_reported(kw, expected):
    assert len(connection_safety_problems(settings(**kw))) == expected


def test_provisioning_refuses_production_and_unsafe_remote_settings():
    assert_provisioning_allowed(settings())
    for kw in ({"app_env": "production"}, {"db_server": "sql.example.org", "db_trust_server_certificate": True}):
        with pytest.raises(UnsafeTarget):
            assert_provisioning_allowed(settings(**kw))


def test_authentication_modes(monkeypatch):
    sql = settings(db_auth_mode="sql", db_user="svc_user", db_password="s3cret-value")
    assert "UID={svc_user}" in build_odbc_connection_string(sql) and "s3cret-value" not in build_odbc_connection_string(sql, mask=True)
    assert "Trusted_Connection=yes" in build_odbc_connection_string(settings())
    seen = []
    monkeypatch.setattr(prov, "make_engine", lambda s, **kw: seen.append(kw) or create_engine("sqlite://"))
    prov.SqlServerProvisioner(sql).engine("dataops_sim")
    prov.SqlServerProvisioner(sql, use_configured_auth=True).engine("dataops_sim")
    assert [k["admin"] for k in seen] == [True, False]  # default setup = Windows auth; configured auth is explicit opt-in


def test_the_create_database_statement_only_accepts_a_plain_name(monkeypatch):
    s = prov.SqlServerProvisioner(settings())
    with pytest.raises(UnsafeTarget):
        s.create_database("x]; DROP DATABASE master; --")


# --------------------------------------------------------------------------------------------- dq_reader grants
def test_reader_grants_are_select_only_on_the_ecommerce_tables_in_the_ecommerce_database_only():
    sql = reader_grant_sql("DEVBOX")
    grants = re.findall(r"^GRANT .*$", sql, re.M)
    assert len(grants) == 9 and all(g.startswith("GRANT SELECT ON OBJECT::[dbo].[ecom_") and g.endswith("TO [dq_reader];") for g in grants)
    statements = "\n".join(l for l in sql.splitlines() if not l.startswith("--"))  # executable lines only (comments excluded)
    assert not re.search(r"db_owner|sysadmin|db_datawriter|db_datareader|INSERT|UPDATE|DELETE|EXECUTE|CONTROL|ALTER|IMPERSONATE|ROLE|sp_addsrvrolemember", statements)
    assert re.findall(r"^USE \[(.*?)\];", sql, re.M) == ["master", "dataops_ecommerce_demo"]
    assert "DEVBOX\\dq_reader" in sql and "dataops_sim]" not in sql
    for bad in ("x]; DROP LOGIN sa; --", "", "a b", "x'y"):
        with pytest.raises(ValueError):
            reader_grant_sql(bad)


def test_the_grants_script_prints_and_connects_to_nothing(capsys, monkeypatch):
    import scripts.db_grants as g
    monkeypatch.setattr("sys.argv", ["db_grants", "--machine", "DEVBOX"])
    assert g.main() == 0 and "GRANT SELECT" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["db_grants", "--machine", "bad]name"])
    assert g.main() != 0


# --------------------------------------------------------------------------------------------- Database Explorer compatibility
def test_the_explorer_reads_each_recreated_database_independently(prov_env):
    p, logs = prov_env
    apply_all(p, settings(), log_dir=logs)
    ok = {"database_name": "dataops_ecommerce_demo", "effective_login": "DEVBOX\\dq_reader", "original_login": "DEVBOX\\dq_reader",
          "machine_name": "DEVBOX"}
    ex = DatabaseExplorer(settings(), engine_factory=lambda s, spec: p.engine(spec.name), identity_reader=lambda c, spec: ok)
    assert {h["key"]: h["status"] for h in ex.health_all()} == dict.fromkeys(ALL, "ok")
    sim = {t["table"]: t["rows"] for t in ex.tables("sim")["items"]}
    eco = {t["table"]: t["rows"] for t in ex.tables("ecommerce")["items"]}
    assert sim["customers"] > 0 and eco["ecom_orders"] > 0 and not set(sim) & set(eco)
    page = ex.rows("ecommerce", "main", "ecom_customers", page=1, page_size=5)
    assert page["total"] == 40 and all(r["customer_id"].startswith("syn") for r in page["rows"])
    # a database that was never created is unavailable on its own; the others are unaffected
    (p.folder / "dataops_demo_test.db").unlink()
    other = DatabaseExplorer(settings(), engine_factory=lambda s, spec: p.engine(spec.name) if p.database_exists(spec.name) else
                             (_ for _ in ()).throw(OSError("missing")), identity_reader=lambda c, spec: ok)
    assert {h["key"]: h["status"] for h in other.health_all()}["demo_test"] == "unavailable"
    assert {h["key"]: h["status"] for h in other.health_all()}["sim"] == "ok"


def test_the_ecommerce_source_is_still_refused_for_any_other_login(prov_env):
    p, logs = prov_env
    apply_all(p, settings(), log_dir=logs)
    other = {"database_name": "dataops_ecommerce_demo", "effective_login": "DEVBOX\\devuser", "original_login": "DEVBOX\\devuser",
             "machine_name": "DEVBOX"}
    ex = DatabaseExplorer(settings(), engine_factory=lambda s, spec: p.engine(spec.name), identity_reader=lambda c, spec: other)
    assert ex.health("ecommerce")["status"] == "refused" and ex.health("sim")["status"] == "ok"


# --------------------------------------------------------------------------------------------- the command line
def run_cli(monkeypatch, capsys, argv, provisioner, **cfg):
    import scripts.db_setup as cli
    monkeypatch.setattr(cli, "load_settings", lambda: settings(**cfg))
    monkeypatch.setattr(cli, "SqlServerProvisioner", lambda s, use_configured_auth=False: provisioner)
    monkeypatch.setattr("sys.argv", ["db_setup", *argv])
    code = cli.main()
    return code, capsys.readouterr().out


def test_cli_plans_by_default_and_applies_only_when_asked(monkeypatch, capsys, prov_env, tmp_path):
    p, _ = prov_env
    monkeypatch.chdir(tmp_path)
    code, out = run_cli(monkeypatch, capsys, [], p)
    assert code == 0 and "read-only" in out and "To apply" in out and not list(p.folder.glob("*.db"))
    code, out = run_cli(monkeypatch, capsys, ["--apply"], p)
    assert code == 0 and "SETUP REPORT" in out and len(list(p.folder.glob("*.db"))) == 4
    code, out = run_cli(monkeypatch, capsys, ["--apply"], p)
    assert code == 0 and out.count("UP_TO_DATE") == 4


def test_cli_refuses_unknown_keys_production_and_missing_olist_files(monkeypatch, capsys, prov_env, tmp_path):
    p, _ = prov_env
    with pytest.raises(UnsafeTarget):
        run_cli(monkeypatch, capsys, ["--only", "master"], p)
    with pytest.raises(UnsafeTarget):
        run_cli(monkeypatch, capsys, ["--apply"], p, app_env="production")
    code, out = run_cli(monkeypatch, capsys, ["--apply", "--ecommerce-data", "olist", "--olist-dir", str(tmp_path)], p)
    assert code == 1 and "never bundled" in out and not list(p.folder.glob("*.db"))


# --------------------------------------------------------------------------------------------- recovery and governance are untouched
def test_provisioning_never_imports_or_changes_recovery_governance_or_the_allowlist(prov_env):
    imported = set()
    for module in ("app/db/provision.py", "app/db/reader_grants.py", "app/db/ecommerce_schema.py", "scripts/db_setup.py", "scripts/db_grants.py"):
        for node in ast.walk(ast.parse((ROOT / module).read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
    assert not [m for m in imported if m.startswith(("app.recovery", "app.governance", "vsl_core", "vsl_langgraph"))]
    p, logs = prov_env
    s = settings(recovery_target_allowlist="")
    apply_all(p, s, log_dir=logs)
    assert s.recovery_targets() == frozenset() and s.recovery_target_allowlist == ""
    assert not re.search(r"^RECOVERY_TARGET_ALLOWLIST=", (ROOT / ".env.example").read_text(encoding="utf-8"), re.M)


# --------------------------------------------------------------------------------------------- repository hygiene
def test_env_example_has_neutral_placeholders_and_safe_defaults():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    env = dict(line.split("=", 1) for line in text.splitlines() if re.match(r"^[A-Z_]+=", line))
    assert env["DB_SERVER"] == "YOUR_SQL_SERVER_HOST\\YOUR_INSTANCE"
    assert env["DB_TRUST_SERVER_CERTIFICATE"] == "false" and env["DB_ENCRYPT"] == "true" and env["DB_AUTH_MODE"] == "windows"
    assert env["DB_NAME"] == "dataops_sim" and env["DB_USER"] == "" and env["DB_PASSWORD"] == ""
    for example in ("SQLEXPRESS", "localhost", "database.windows.net"):
        assert example in text


def test_no_personal_names_paths_or_secrets_in_the_repository():
    needles = [re.compile("Rahesh" + "Laptop"), re.compile(r"C:\\+" + "Rahesh"), re.compile(r"\\\\" + r"rahes\b"),
               re.compile("SQLEXPRESS" + "03", re.I)]
    skip_dirs = {".venv", ".venv-v2", ".git", "__pycache__", ".pytest_cache", "data", ".dev", "logs", "node_modules", ".streamlit"}
    hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or skip_dirs & set(path.relative_to(ROOT).parts) or path.suffix not in {".py", ".md", ".yml", ".yaml", ".txt", ".example", ".toml", ".ini", ""}:
            continue
        if path.name == ".env" or path.name.startswith(".env.") and path.name != ".env.example":
            continue
        if path.parent.name == "tests":
            continue  # test fixtures may keep neutral instance names; machine and user names are checked separately below
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        hits += [f"{path.relative_to(ROOT)}: {n.pattern}" for n in needles if n.search(text)]
    assert not hits, hits


def test_no_machine_or_user_names_in_tests():
    bad = [p.name for p in (ROOT / "tests").rglob("*.py") if re.search("Rahesh" + "Laptop|" + r"\\\\" + r"rahes\b", p.read_text(encoding="utf-8"))]
    assert not bad, bad


def test_gitignore_covers_secrets_environments_database_files_and_olist_data():
    rules = {l.strip() for l in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for needed in (".env", ".venv/", ".venv*/", "*.bak", "*.bacpac", "*.mdf", "*.ldf", "olist*.csv", "olist_data/", "docs/E-Commerce Dataset/",
                   "*.sqlite3", "data/", "!tests/data/", ".dev/"):
        assert needed in rules, needed
    assert not [p for p in ROOT.glob("*.csv")]
