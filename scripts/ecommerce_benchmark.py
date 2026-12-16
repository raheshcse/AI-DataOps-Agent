"""Phase 9.8: offline measurements of the Ecommerce diagnostics on SYNTHETIC data in a disposable SQLite database.

What this measures: the Python diagnostic code, the real statement guard and the real rule SQL against SQLite on THIS machine.
What it does NOT measure: SQL Server. Execution plans, SQL Server timings and index benefit are NOT measured here and must not be
quoted as SQL Server results; the owner-run live steps are in docs/phase9-owner-actions.md.

    python -m scripts.ecommerce_benchmark --scale small medium --out <NEW directory outside the checkout>
    python -m scripts.ecommerce_benchmark --scale large --with-indexes      # also re-measure with the reviewed indexes (SQLite only)

Nothing here connects to SQL Server, reads .env or writes outside the new --out directory and a temporary SQLite file.
"""

from __future__ import annotations

import argparse
import json
import platform
import resource
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime
from pathlib import Path

from app.ecommerce import diagnostics as dx
from app.ecommerce import profiling as pf
from app.ecommerce import synthetic_scale as ss
from app.ecommerce.profiling_service import EcommerceProfilingService
from tests.ecommerce_support import sqlite_connect

CLOCK = lambda: datetime(2026, 1, 1, 12, 0, 0)  # noqa: E731
# The SAME reviewed indexes as scripts/sql/ecommerce_index_recommendations.sql, expressed for SQLite for the synthetic comparison.
SQLITE_INDEXES = (
    "create index ix_o_order on ecom_orders(order_id)", "create index ix_o_cust on ecom_orders(customer_id)",
    "create index ix_c_id on ecom_customers(customer_id)", "create index ix_p_id on ecom_products(product_id)",
    "create index ix_s_id on ecom_sellers(seller_id)", "create index ix_i_order on ecom_order_items(order_id)",
    "create index ix_pay_order on ecom_order_payments(order_id)", "create index ix_rev_order on ecom_order_reviews(order_id)",
    "create index ix_geo_zip on ecom_geolocation(geolocation_zip_code_prefix)", "create index ix_cat_name on ecom_category_translation(product_category_name)")


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # Linux: kilobytes


def measure_checks(conn, label: str) -> dict:
    out: dict = {"label": label, "checks": {}}
    record: list = []
    service = EcommerceProfilingService(connect=sqlite_connect(conn, record=record), clock=CLOCK, budget_seconds=3600)
    calls = {name: (lambda n=name: getattr(service, n)()) for name in (dx.TARGET_NAME, dx.INTEGRITY_NAME, dx.COMPLETENESS_NAME,
                                                                      dx.TIMELINE_NAME, dx.MISSING_NAME, dx.DUPLICATES_NAME,
                                                                      dx.TIMESTAMPS_NAME, *pf.GROUP_TOOLS.values(), pf.SUMMARY_TOOL)}
    t_all = time.perf_counter()
    for name, fn in calls.items():
        before = len(record)
        t0 = time.perf_counter()
        result = fn()
        seconds = time.perf_counter() - t0
        statements = sum(len(raw.executed) for raw in record[before:])
        out["checks"][name] = {"seconds": round(seconds, 3), "statements": statements, "status": result.status,
                               "result_bytes": len(json.dumps(result.to_dict())), "connections": len(record) - before}
    out["total_seconds"] = round(time.perf_counter() - t_all, 3)
    # one statement at a time, slowest first (rules only)
    slow = []
    raw = record[0]
    for rule in pf.RULES:
        t0 = time.perf_counter()
        params = {k: (v if v is not None else "2026-01-01T12:00:00") for k, v in rule.params.items()}
        conn.execute(rule.sql.replace("COUNT_BIG", "COUNT").replace("dbo.", ""), params).fetchall()
        slow.append((round(time.perf_counter() - t0, 4), rule.id))
    out["slowest_rules"] = [{"rule": r, "seconds": s} for s, r in sorted(slow, reverse=True)[:5]]
    return out


def plans(conn) -> dict[str, list[str]]:
    """SQLite EXPLAIN QUERY PLAN lines for each rule: SQLite's plan, NOT SQL Server's."""
    result = {}
    for rule in pf.RULES:
        params = {k: (v if v is not None else "2026-01-01T12:00:00") for k, v in rule.params.items()}
        rows = conn.execute("explain query plan " + rule.sql.replace("COUNT_BIG", "COUNT").replace("dbo.", ""), params).fetchall()
        result[rule.id] = [r[3] for r in rows]
    return result


def run_scale(name: str, with_indexes: bool, indexed_only: bool = False) -> dict:
    plan = ss.plan_for_scale(name)
    with tempfile.TemporaryDirectory(prefix="ecom-bench-") as tmp:
        target = Path(tmp) / f"{name}.sqlite3"
        tracemalloc.start()
        t0 = time.perf_counter()
        conn = ss.load_sqlite(target, plan)
        gen = time.perf_counter() - t0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        result = {"scale": name, "total_rows": plan.total, "tables": plan.counts, "generate_and_load_seconds": round(gen, 2),
                  "python_peak_alloc_mb_during_load": round(peak / 1e6, 1), "sqlite_file_mb": round(target.stat().st_size / 1e6, 1),
                  "process_max_rss_mb": round(rss_mb(), 1)}
        scans = {k: sum(1 for line in v if line.startswith("SCAN")) for k, v in plans(conn).items()}
        if indexed_only:   # the un-indexed sweep is quadratic on SQLite (correlated lookups scan the parent per child row): skipped, said so
            result["no_indexes"] = {"skipped": "--indexed-only: not measured at this scale", "sqlite_plan_scans": scans}
        else:
            result["no_indexes"] = measure_checks(conn, "no indexes (as the real tables are: no keys, no indexes)")
            result["no_indexes"]["sqlite_plan_scans"] = scans
        if with_indexes:
            t0 = time.perf_counter()
            for ddl in SQLITE_INDEXES:
                conn.execute(ddl)
            conn.execute("analyze")
            result["index_build_seconds"] = round(time.perf_counter() - t0, 2)
            result["with_indexes"] = measure_checks(conn, "with the reviewed indexes (SQLite, synthetic)")
        conn.close()
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scale", nargs="+", choices=list(ss.SCALES), default=["small"])
    ap.add_argument("--with-indexes", action="store_true")
    ap.add_argument("--indexed-only", action="store_true", help="measure only with the reviewed indexes (needs --with-indexes)")
    ap.add_argument("--out", type=Path, help="a NEW directory (outside the checkout) for benchmark.json")
    args = ap.parse_args(argv)
    if args.indexed_only and not args.with_indexes:
        ap.error("--indexed-only needs --with-indexes")
    report = {"environment": {"platform": platform.platform(), "python": sys.version.split()[0], "engine": f"SQLite {__import__('sqlite3').sqlite_version}",
                              "measured": "synthetic data, SQLite, this machine", "not_measured": "SQL Server timings, SQL Server plans, Windows"},
              "runs": [run_scale(s, args.with_indexes, args.indexed_only) for s in args.scale]}
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        (args.out / "benchmark.json").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
