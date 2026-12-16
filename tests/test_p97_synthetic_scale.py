"""Phase 9.7: deterministic scalable synthetic data. Clean baseline, exact injected anomalies, disposable targets only."""

from __future__ import annotations

import ast
import collections
import hashlib
import re
import tracemalloc
from pathlib import Path

import pytest

from app.ecommerce import diagnostics as dx
from app.ecommerce import profiling as pf
from app.ecommerce import synthetic_scale as ss
from app.ecommerce.profiling_service import EcommerceProfilingService
from tests.ecommerce_support import sqlite_connect
from tests.p95_support import NOW

ROOT = Path(__file__).resolve().parents[1]


def service(conn):
    return EcommerceProfilingService(connect=sqlite_connect(conn), clock=lambda: NOW)


def digest(plan, **kw) -> str:
    h = hashlib.sha256()
    for table, row in ss.rows(plan, **kw):
        h.update(repr((table, row)).encode())
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------------------ sizes
@pytest.mark.parametrize("scale,target", sorted(ss.SCALES.items()))
def test_the_realised_total_is_within_one_percent_of_the_target(scale, target):
    plan = ss.plan_for_scale(scale)
    assert abs(plan.total - target) / target < 0.01 and plan.total == sum(plan.counts.values())


@pytest.mark.parametrize("scale", ["small", "medium"])
def test_generated_row_counts_equal_the_plan_exactly(scale):
    plan = ss.plan_for_scale(scale)
    generated = collections.Counter(t for t, _ in ss.rows(plan))
    assert dict(generated) == plan.counts


def test_the_scale_is_defined_as_a_total_across_all_tables():
    d = ss.describe(ss.plan_for_scale("small"))
    assert d["scale_definition"] == "total rows across all nine tables" and d["total_rows"] == sum(d["tables"].values())


@pytest.mark.parametrize("bad", [0, 99, 5_000_001, True, "1000", 1.5, None])
def test_invalid_totals_are_rejected(bad):
    with pytest.raises(ss.SyntheticSafetyError):
        ss.plan_for_total(bad)


# ------------------------------------------------------------------------------------------------------ determinism
def test_the_same_seed_gives_identical_rows_and_another_seed_differs():
    plan = ss.plan_for_scale("small")
    assert digest(plan) == digest(plan) == digest(plan, seed=ss.DEFAULT_SEED)
    assert digest(plan, seed=1) != digest(plan, seed=2)


def test_anomalies_change_the_data_deterministically():
    plan = ss.plan_for_scale("small")
    a = digest(plan, anomalies={"null_category": 3})
    assert a == digest(plan, anomalies={"null_category": 3}) != digest(plan)


# ---------------------------------------------------------------------------------------------------- privacy / safety
def test_every_identifier_is_synthetic_and_no_real_shaped_value_appears():
    plan = ss.plan_for_scale("small")
    id_columns = {"customer_id", "customer_unique_id", "order_id", "product_id", "seller_id", "review_id"}
    for table, row in ss.rows(plan):
        for col, value in zip(ss.table_columns(table), row):
            if col in id_columns:
                assert value.startswith("syn_") and len(value) <= 32, (table, col, value)
                assert not re.fullmatch(r"[0-9a-f]{32}", value)                       # an Olist identifier is a 32-character hex string
            if col in {"review_comment_title", "review_comment_message"}:
                assert "ynthetic" in value
            if col.endswith("_city"):
                assert value is None or value.startswith("Synthetic")


def test_the_module_cannot_reach_sql_server_or_the_application_database_layer():
    tree = ast.parse((ROOT / "app/ecommerce/synthetic_scale.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not imported & {"sqlalchemy", "pyodbc", "app.db.connection", "app.config", "requests", "httpx", "socket"}, imported
    docstrings = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef))
                  and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    literals = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]
    assert not [v for v in literals if "dataops_" in v or "localhost" in v or "SQLEXPRESS" in v]      # no database name in any code literal


def test_the_loader_refuses_existing_files_wrong_suffixes_and_accepts_new_disposable_targets(tmp_path):
    plan = ss.plan_for_scale("small")
    existing = tmp_path / "real.sqlite3"
    existing.write_text("not yours")
    for bad in (existing, tmp_path / "x.mdf", tmp_path / "x.csv", tmp_path / "x"):
        with pytest.raises(ss.SyntheticSafetyError):
            ss.load_sqlite(bad, plan)
    assert existing.read_text() == "not yours"
    conn = ss.load_sqlite(tmp_path / "new" / "synthetic.sqlite3", plan)
    assert conn.execute("select count(*) from ecom_orders").fetchone()[0] == plan.orders
    conn.close()
    ss.load_sqlite(":memory:", plan).close()


def test_unknown_or_out_of_range_anomalies_are_rejected():
    plan = ss.plan_for_scale("small")
    for bad in ({"sql_injection": 1}, {"null_category": -1}, {"null_category": 10**6}, {"bad_status": True}, {"bad_status": "3"},
                {"bad_status": 40, "negative_payment": 40, "payment_mismatch": 40, "future_purchase": 40}):
        with pytest.raises(ss.SyntheticSafetyError):
            list(ss.rows(plan, anomalies=bad))


# ----------------------------------------------------------------------------------------- quality and relationships
def test_the_baseline_is_clean_for_every_rule_key_and_relationship():
    conn = ss.load_sqlite(":memory:", ss.plan_for_scale("small"))
    s = service(conn)
    summary = s.summarize_data_quality()
    assert summary.status == "ok" and set(pf_affected(summary).values()) == {0}
    sweep = s.run_all().to_dict()
    assert sweep["overall_status"] == "ok", [(r["diagnostic_name"], r["status"], r["summary"]) for r in sweep["results"] if r["status"] != "ok"]


def pf_affected(result):
    return {e["rule_id"]: e["affected_count"] for e in result.to_dict()["evidence"] if e["type"] == "business_rule"}


ANOMALY_SET = {"null_category": 4, "unmatched_category": 3, "bad_status": 5, "invalid_review_score": 6, "negative_payment": 2,
               "payment_mismatch": 7, "future_purchase": 3, "missing_geo_zip": 4, "incomplete_customer": 5}


def test_injected_anomalies_are_found_with_the_exact_counts_by_the_profiling_rules():
    plan = ss.plan_for_scale("small")
    conn = ss.load_sqlite(":memory:", plan, anomalies=ANOMALY_SET)
    found = pf_affected(service(conn).summarize_data_quality())
    expected = {rid: 0 for rid in found} | ss.expected_counts(ANOMALY_SET)
    assert found == expected


def test_injected_orphans_and_duplicates_are_found_by_the_existing_integrity_and_key_checks():
    plan = ss.plan_for_scale("small")
    conn = ss.load_sqlite(":memory:", plan, anomalies={"orphan_payment": 5, "duplicate_order": 4})
    s = EcommerceProfilingService(connect=sqlite_connect(conn), clock=lambda: NOW)
    integrity = {e["rule_id"]: e["violations"] for e in s.check_referential_integrity().to_dict()["evidence"] if e["type"] == "rule_result"}
    keys = {e["rule_id"]: e["violations"] for e in s.check_duplicate_keys().to_dict()["evidence"] if e["type"] == "rule_result"}
    assert integrity["ECOM-FK-PAYMENTS-ORDERS"] == 5 and sum(v for k, v in integrity.items() if k != "ECOM-FK-PAYMENTS-ORDERS") == 0
    assert keys["ECOM-UQ-ORDERS"] == 4 and sum(v for k, v in keys.items() if k != "ECOM-UQ-ORDERS") == 0


def test_every_supported_anomaly_has_a_rule_and_an_exact_expectation():
    assert set(ss.ANOMALIES.values()) <= set(pf.RULES_BY_ID) | set(dx.MODULE_RULES)
    assert ss.expected_counts({"negative_payment": 2})["ECOM-DQ-PAY-MISMATCH"] == 2         # a negative payment is also a mismatch
    assert ss.expected_counts({}) == {}


def test_medium_scale_loads_relationally_clean_and_profiles():
    plan = ss.plan_for_scale("medium")
    conn = ss.load_sqlite(":memory:", plan)
    assert conn.execute("select count(*) from ecom_orders o left join ecom_customers c on c.customer_id = o.customer_id where c.customer_id is null").fetchone()[0] == 0
    assert conn.execute("select count(*) from ecom_order_items i left join ecom_orders o on o.order_id = i.order_id where o.order_id is null").fetchone()[0] == 0
    assert set(pf_affected(service(conn).summarize_data_quality()).values()) == {0}


def test_streaming_generation_memory_does_not_grow_with_size():
    def peak(total: int) -> int:
        tracemalloc.start()
        n = sum(1 for _ in ss.rows(ss.plan_for_total(total)))
        _, top = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert n > 0
        return top
    small, large = peak(2_000), peak(40_000)
    assert large < 3_000_000 and large < small * 8        # 20x the rows, nowhere near 20x the memory (the row list is never built)
