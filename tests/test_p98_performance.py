"""Phase 9.8: statement budgets, timeout behaviour, the reviewed index script (a comment-only file) and the benchmark tool."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.ecommerce import diagnostics as dx
from app.ecommerce import profiling as pf
from app.ecommerce import synthetic_scale as ss
from scripts import ecommerce_benchmark as bench
from tests.ecommerce_support import sqlite_connect
from tests.p95_support import NOW, dirty_db, profiling
from app.ecommerce.profiling_service import EcommerceProfilingService

ROOT = Path(__file__).resolve().parents[1]
SQL = (ROOT / "scripts" / "sql" / "ecommerce_index_recommendations.sql").read_text(encoding="utf-8")
SETUP = 3          # identity + permission + catalogue statements before the first diagnostic


# --------------------------------------------------------------------------------------------------- statement budgets
def statements(tool: str, *args) -> int:
    record: list = []
    svc = EcommerceProfilingService(connect=sqlite_connect(dirty_db(), record=record), clock=lambda: NOW)
    getattr(svc, tool)(*args)
    assert len(record) == 1                                              # one verified connection per tool call
    return len(record[0].executed) - SETUP


@pytest.mark.parametrize("tool,limit", [("check_product_categories", 8), ("check_order_payment_consistency", 14), ("check_entity_completeness", 10),
                                        ("check_geolocation_consistency", 10), ("check_timestamp_anomalies", 12), ("summarize_data_quality", 36)])
def test_each_profiling_tool_stays_inside_its_statement_budget(tool, limit):
    assert statements(tool) <= limit                                     # a regression that adds scans fails here


def test_every_rule_is_exactly_one_statement_with_no_application_side_row_processing():
    assert all(r.sql.count("SELECT COUNT_BIG(") >= 1 and ";" not in r.sql for r in pf.RULES)
    assert statements("summarize_data_quality") <= len(pf.RULES) + len({r.scope_table for r in pf.RULES}) + 3


def test_results_stay_small():
    for tool in pf.GROUP_TOOLS.values():
        assert len(json.dumps(getattr(profiling(), tool)().to_dict())) < 30_000
    assert len(json.dumps(profiling().summarize_data_quality().to_dict())) < 60_000


def test_a_statement_that_times_out_fails_only_its_own_rule():
    # the review-score statement exceeds the driver timeout; the other rules still run and the run is reported as partial
    result = profiling(budget=600, cost=0.01, slow={"review_score": 1000}).check_order_payment_consistency()
    ev = {e["rule_id"]: e for e in result.to_dict()["evidence"] if e["type"] == "business_rule"}
    assert ev["ECOM-DQ-REV-SCORE"]["status"] == "error" and ev["ECOM-DQ-ORD-STATUS"]["status"] == "failed"
    assert result.error_code == dx.ECOM_PARTIAL and any("INCOMPLETE" in n for n in result.notes)
    assert "SECRET-HOST" not in json.dumps(result.to_dict())


def test_budget_exhaustion_stops_further_statements():
    record: list = []
    svc = profiling(budget=4, cost=1.0, record=record)
    result = svc.summarize_data_quality()
    assert result.error_code == dx.ECOM_TIMEOUT and result.status == "error"
    assert len(record[0].executed) <= 4 + 2                              # the deadline refuses the next statement; nothing runs past it


# ----------------------------------------------------------------------------------------------- the index script
def test_the_index_script_is_comment_only_so_nothing_can_run_by_accident():
    for n, line in enumerate(SQL.splitlines(), 1):
        assert not line.strip() or line.lstrip().startswith("--"), f"line {n} is executable: {line!r}"
    assert not re.search(r"^\s*(CREATE|DROP|ALTER|USE|GRANT|EXEC)", SQL, flags=re.I | re.M)


def test_the_index_script_targets_only_the_ecommerce_database_and_says_what_it_does_not_prove():
    assert "dataops_ecommerce_demo" in SQL
    assert not re.search(r"USE \[dataops_sim", SQL) and "NO SQL Server execution plan or" in SQL and "dq_reader" in SQL
    assert "NOT unique" in SQL


def index_entries() -> set[tuple[str, str]]:
    return set(re.findall(r"CREATE NONCLUSTERED INDEX \w+ ON dbo\.\[(\w+)\] \(\[(\w+)\]\)", SQL))


def test_the_sql_script_and_the_benchmark_use_the_same_ten_indexes():
    sqlite = {(m.group(1), m.group(2)) for ddl in bench.SQLITE_INDEXES if (m := re.search(r"on (\w+)\((\w+)\)", ddl))}
    assert index_entries() == sqlite and len(sqlite) == 10


def test_every_index_is_on_a_real_ecommerce_column_and_serves_a_named_rule():
    from app.db.ecommerce_schema import TABLE_COLUMNS
    for table, column in index_entries():
        assert column in TABLE_COLUMNS[table]
    text = "".join(r.sql for r in pf.RULES) + "".join(str(r) for r in dx.MODULE_RULES.values())
    for table, column in index_entries():
        assert column in text, (table, column)                          # no index for a column no diagnostic uses


# ----------------------------------------------------------------------------------------------------- the benchmark
def test_the_benchmark_runs_offline_and_labels_what_it_does_not_measure(tmp_path, capsys):
    out = tmp_path / "bench"
    assert bench.main(["--scale", "small", "--with-indexes", "--out", str(out)]) == 0
    report = json.loads((out / "benchmark.json").read_text())
    assert "SQL Server" in report["environment"]["not_measured"] and "synthetic" in report["environment"]["measured"]
    run = report["runs"][0]
    assert run["total_rows"] == ss.plan_for_scale("small").total and run["no_indexes"]["checks"]["summarize_data_quality"]["status"] == "ok"
    assert run["with_indexes"]["checks"]["summarize_data_quality"]["status"] == "ok"
    with pytest.raises(FileExistsError):
        bench.main(["--scale", "small", "--out", str(out)])             # refuses to write into an existing directory
