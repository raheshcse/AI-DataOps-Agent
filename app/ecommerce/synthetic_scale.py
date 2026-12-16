"""Phase 9.7: deterministic, privacy-safe, scalable SYNTHETIC Ecommerce data for disposable SQLite databases.

Size definition (explicit): a scale is a target for the TOTAL number of rows across all nine tables, not a per-table size. The
plan derives every table's count from the number of orders with fixed ratios, so the realised total is within a few percent of
the target and is reported exactly (``Plan.total``).

Safety
* Nothing here imports SQLAlchemy, pyodbc or the database layer; the only loader writes to a NEW SQLite file (or ``:memory:``)
  and refuses an existing path. ``dataops_ecommerce_demo`` and every SQL Server database are unreachable from this module.
* No real data is read or copied. Every identifier starts with ``syn_`` and every text value says "Synthetic".
* Same ``(total, seed, anomalies)`` always gives identical rows. Rows stream through generators, so memory does not grow with size.

Quality: the BASELINE dataset is clean: every ``ECOM-DQ-*`` rule, every key rule and every referential rule finds zero violations.
``anomalies`` injects an exact number of deliberate defects (the first k eligible rows), so a profiling run has a known answer.
"""

from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Mapping

from app.db.ecommerce_schema import TABLE_COLUMNS
from app.ecommerce.synthetic import SYNTHETIC_PREFIX

SCALES = {"small": 1_000, "medium": 10_000, "large": 100_000, "stress": 1_000_000}   # TOTAL rows across the nine tables
DEFAULT_SEED = 20260213
BASE_TIME = datetime(2024, 1, 1, 9, 0, 0)
CATEGORIES = tuple((f"synthetic_category_{i:02d}", f"synthetic_category_{i:02d}_en") for i in range(12))
STATES = ("SP", "RJ", "MG", "RS", "BA", "PR", "SC", "PE")
PAYMENT_TYPES = ("credit_card", "boleto", "voucher", "debit_card")
ROWS_PER_ORDER = 5.42                                   # measured ratio used to size the plan from a total

# Every supported anomaly, the rule that counts it, and the unit. The injected number is the exact expected count.
ANOMALIES = {
    "null_category": "ECOM-DQ-CAT-NULL",
    "unmatched_category": "ECOM-DQ-CAT-UNMATCHED",
    "bad_status": "ECOM-DQ-ORD-STATUS",
    "invalid_review_score": "ECOM-DQ-REV-SCORE",
    "negative_payment": "ECOM-DQ-PAY-VALUE",
    "payment_mismatch": "ECOM-DQ-PAY-MISMATCH",
    "future_purchase": "ECOM-DQ-TS-FUTURE",
    "missing_geo_zip": "ECOM-DQ-GEO-CUST-ZIP",
    "incomplete_customer": "ECOM-DQ-CUST-LOC",
    "orphan_payment": "ECOM-FK-PAYMENTS-ORDERS",
    "duplicate_order": "ECOM-UQ-ORDERS",
}

_TYPES = {"order_item_id": "integer", "payment_sequential": "integer", "payment_installments": "integer", "review_score": "integer",
          "product_name_lenght": "integer", "product_description_lenght": "integer", "product_photos_qty": "integer",
          "product_weight_g": "integer", "product_length_cm": "integer", "product_height_cm": "integer", "product_width_cm": "integer",
          "geolocation_lat": "real", "geolocation_lng": "real", "price": "real", "freight_value": "real", "payment_value": "real"}


class SyntheticSafetyError(ValueError):
    """The request would write somewhere that is not a new, disposable SQLite database, or the parameters are invalid."""


@dataclass(frozen=True)
class Plan:
    orders: int
    customers: int
    sellers: int
    products: int
    geo: int
    categories: int

    @property
    def items(self) -> int:
        return self.orders + self.orders // 2                  # 1 or 2 items per order, alternating

    @property
    def payments(self) -> int:
        return self.orders

    @property
    def delivered(self) -> int:
        return (self.orders // 10) * 7 + min(self.orders % 10, 7)

    @property
    def reviews(self) -> int:
        return self.delivered

    @property
    def counts(self) -> dict[str, int]:
        return {"ecom_category_translation": self.categories, "ecom_customers": self.customers, "ecom_geolocation": self.geo,
                "ecom_order_items": self.items, "ecom_order_payments": self.payments, "ecom_order_reviews": self.reviews,
                "ecom_orders": self.orders, "ecom_products": self.products, "ecom_sellers": self.sellers}

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def plan_for_total(total: int) -> Plan:
    if isinstance(total, bool) or not isinstance(total, int) or total < 100 or total > 5_000_000:
        raise SyntheticSafetyError("total must be a whole number of rows between 100 and 5,000,000")
    orders = max(10, round((total - len(CATEGORIES)) / ROWS_PER_ORDER))
    return Plan(orders=orders, customers=max(2, orders * 9 // 10), sellers=max(2, orders // 50), products=max(3, orders // 4),
                geo=max(5, orders // 20), categories=len(CATEGORIES))


def plan_for_scale(name: str) -> Plan:
    if name not in SCALES:
        raise SyntheticSafetyError(f"scale must be one of: {', '.join(SCALES)}")
    return plan_for_total(SCALES[name])


def _id(kind: str, n: int) -> str:
    return f"{SYNTHETIC_PREFIX}_{kind}_{n:07d}"             # at most 17 characters, never a real identifier shape


def _zip(i: int, geo: int) -> str:
    return f"{10000 + (i % geo):05d}"


def _check_anomalies(plan: Plan, anomalies: Mapping[str, int] | None) -> dict[str, int]:
    given = dict(anomalies or {})
    unknown = set(given) - set(ANOMALIES)
    if unknown:
        raise SyntheticSafetyError(f"unknown anomaly: {', '.join(sorted(unknown))}")
    limits = {"null_category": plan.products // 2, "unmatched_category": plan.products // 2, "bad_status": plan.orders // 4,
              "invalid_review_score": plan.reviews, "negative_payment": plan.orders // 4, "payment_mismatch": plan.orders // 4,
              "future_purchase": plan.orders // 4, "missing_geo_zip": plan.customers // 2, "incomplete_customer": plan.customers // 4,
              "orphan_payment": plan.orders, "duplicate_order": plan.orders // 4}
    for key, value in given.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > limits[key]:
            raise SyntheticSafetyError(f"anomaly {key} must be a whole number from 0 to {limits[key]} for this scale")
    # anomalies that would land on the same orders would double count in a rule; keep order-level ones on disjoint windows
    order_level = ("bad_status", "negative_payment", "payment_mismatch", "future_purchase")
    if sum(given.get(k, 0) for k in order_level) > plan.orders // 2:
        raise SyntheticSafetyError("the order-level anomalies together may touch at most half of the orders")
    return given


def _order_windows(given: Mapping[str, int]) -> dict[str, range]:
    start, windows = 0, {}
    for key in ("bad_status", "negative_payment", "payment_mismatch", "future_purchase"):
        windows[key] = range(start, start + given.get(key, 0))
        start += given.get(key, 0)
    return windows


def expected_counts(anomalies: Mapping[str, int] | None) -> dict[str, int]:
    """The exact count each rule must report for ``anomalies`` (everything else is zero)."""
    counts = {ANOMALIES[k]: v for k, v in (anomalies or {}).items() if v}
    if (anomalies or {}).get("negative_payment"):          # a negative payment also differs from the billed total by more than the tolerance
        counts["ECOM-DQ-PAY-MISMATCH"] = counts.get("ECOM-DQ-PAY-MISMATCH", 0) + anomalies["negative_payment"]
    return counts


# ------------------------------------------------------------------------------------------------------- the generators
def _statuses(i: int) -> str:
    m = i % 10
    return "delivered" if m < 7 else "shipped" if m < 9 else "canceled"


def rows(plan: Plan, *, seed: int = DEFAULT_SEED, anomalies: Mapping[str, int] | None = None) -> Iterator[tuple[str, tuple]]:
    """Yield ``(table, row_tuple)`` lazily, columns in ``TABLE_COLUMNS`` order. Deterministic for the same arguments."""
    given = _check_anomalies(plan, anomalies)
    rng = random.Random(seed)
    windows = _order_windows(given)
    for i in range(plan.geo):
        yield "ecom_geolocation", (_zip(i, plan.geo), round(-30.0 + (i % 200) * 0.05, 7), round(-60.0 + (i % 300) * 0.04, 7),
                                   f"Synthetic City {i % 50}", STATES[i % len(STATES)])
    for portuguese, english in CATEGORIES:
        yield "ecom_category_translation", (portuguese, english)
    for i in range(plan.customers):
        zipcode = f"{90000 + i:05d}" if i < given.get("missing_geo_zip", 0) else _zip(i, plan.geo)
        incomplete = i >= plan.customers - given.get("incomplete_customer", 0)
        yield "ecom_customers", (_id("cust", i), _id("uniq", i), zipcode, None if incomplete else f"Synthetic City {i % 50}",
                                 STATES[i % len(STATES)])
    for i in range(plan.sellers):
        yield "ecom_sellers", (_id("sell", i), _zip(i, plan.geo), f"Synthetic City {i % 50}", STATES[i % len(STATES)])
    nulls, unmatched = given.get("null_category", 0), given.get("unmatched_category", 0)
    for i in range(plan.products):
        category = None if i < nulls else f"synthetic_unmapped_{i}" if i < nulls + unmatched else CATEGORIES[i % len(CATEGORIES)][0]
        yield "ecom_products", (_id("prod", i), category, 30 + i % 30, 200 + i % 500, 1 + i % 5, 100 + (i * 37) % 4000,
                                10 + i % 40, 5 + i % 30, 5 + i % 30)
    totals: dict[int, float] = {}
    def order_row(i: int, status: str | None = None, future: bool = False) -> tuple:
        purchase = BASE_TIME + timedelta(hours=(i * 7) % (24 * 400))
        state = status or _statuses(i)
        approved, carrier = purchase + timedelta(hours=1), purchase + timedelta(days=1)
        delivered = carrier + timedelta(days=2 + i % 8) if state == "delivered" else None
        if future:
            shift = timedelta(days=36_500)
            purchase, approved, carrier = purchase + shift, approved + shift, carrier + shift
            delivered = delivered + shift if delivered else None
        return (_id("ord", i), _id("cust", i % plan.customers), state, purchase.isoformat(), approved.isoformat(), carrier.isoformat(),
                delivered.isoformat() if delivered else None, (purchase + timedelta(days=30)).isoformat())

    for i in range(plan.orders):
        yield "ecom_orders", order_row(i, "bogus_status" if i in windows["bad_status"] else None, i in windows["future_purchase"])
    for i in range(plan.orders - given.get("duplicate_order", 0), plan.orders):      # an exact second copy of the LAST k orders
        yield "ecom_orders", order_row(i)
    for i in range(plan.orders):
        shipping = (BASE_TIME + timedelta(hours=(i * 7) % (24 * 400)) + timedelta(days=3)).isoformat()
        total = 0.0
        for line in range(1 + i % 2):
            price, freight = 10 + rng.randint(0, 9000) / 100, 1 + rng.randint(0, 1500) / 100
            total += round(price + freight, 2)
            yield "ecom_order_items", (_id("ord", i), line + 1, _id("prod", (i + line) % plan.products), _id("sell", i % plan.sellers),
                                       shipping, round(price, 2), round(freight, 2))
        totals[i] = round(total, 2)
        paid = totals[i]
        if i in windows["negative_payment"]:
            paid = -abs(paid)
        elif i in windows["payment_mismatch"]:
            paid = round(paid + 50.0, 2)
        yield "ecom_order_payments", (_id("ord", i), 1, PAYMENT_TYPES[i % len(PAYMENT_TYPES)], 1 + i % 6, paid)
        totals.pop(i)
    for k in range(given.get("orphan_payment", 0)):
        yield "ecom_order_payments", (_id("ord", plan.orders + k), 1, "voucher", 1, 5.0)
    review = 0
    bad_scores = given.get("invalid_review_score", 0)
    for i in range(plan.orders):
        if _statuses(i) != "delivered":
            continue
        created = BASE_TIME + timedelta(hours=(i * 7) % (24 * 400)) + timedelta(days=12)
        yield "ecom_order_reviews", (_id("rev", review), _id("ord", i), 9 if review < bad_scores else 1 + review % 5,
                                     "Synthetic review", "Synthetic review text, invented for development.", created.isoformat(),
                                     (created + timedelta(days=1)).isoformat())
        review += 1


def table_columns(table: str) -> tuple[str, ...]:
    return tuple(TABLE_COLUMNS[table])


def create_schema(conn: sqlite3.Connection) -> None:
    for table, columns in TABLE_COLUMNS.items():
        defs = ", ".join(f"{c} {_TYPES.get(c, 'text')}{' collate nocase' if c == 'order_status' else ''}" for c in columns)
        conn.execute(f"create table {table}({defs})")


def load_sqlite(target: str | Path, plan: Plan, *, seed: int = DEFAULT_SEED, anomalies: Mapping[str, int] | None = None,
                batch: int = 20_000) -> sqlite3.Connection:
    """Create a NEW disposable SQLite database and fill it. Refuses an existing file; never touches any other database."""
    if str(target) != ":memory:":
        path = Path(target)
        if path.suffix.lower() not in {".sqlite", ".sqlite3", ".db"} or path.exists():
            raise SyntheticSafetyError("the target must be a NEW .sqlite/.sqlite3/.db file or ':memory:'")
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    create_schema(conn)
    buffers: dict[str, list[tuple]] = {t: [] for t in TABLE_COLUMNS}

    def flush(table: str) -> None:
        if buffers[table]:
            marks = ",".join("?" for _ in TABLE_COLUMNS[table])
            conn.executemany(f"insert into {table} values({marks})", buffers[table])
            buffers[table] = []

    for table, row in rows(plan, seed=seed, anomalies=anomalies):
        buffers[table].append(row)
        if len(buffers[table]) >= batch:
            flush(table)
    for table in buffers:
        flush(table)
    conn.commit()
    return conn


def describe(plan: Plan, anomalies: Mapping[str, int] | None = None) -> dict[str, Any]:
    return {"scale_definition": "total rows across all nine tables", "total_rows": plan.total, "orders": plan.orders,
            "tables": plan.counts, "anomalies": dict(anomalies or {}), "expected_rule_counts": expected_counts(anomalies),
            "identifier_prefix": SYNTHETIC_PREFIX}
