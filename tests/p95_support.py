"""Full-schema SQLite oracle for the Phase 9.5 profiling tests. Every expected count in ``EXPECTED`` was derived BY HAND from the
rows below (not from the code under test). Identifiers and text contain SECRET markers so a test can prove they never leave."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from app.db.ecommerce_schema import TABLE_COLUMNS
from app.ecommerce.profiling_service import EcommerceProfilingService
from tests.ecommerce_support import FakeClock, sqlite_connect

NOW = datetime(2026, 1, 1, 12, 0, 0)


def full_schema(drop: tuple[str, str] | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    for table, columns in TABLE_COLUMNS.items():
        cols = [c for c in columns if (table, c) != drop]
        db.execute(f"create table {table}({', '.join(c + ' text collate nocase' if c == 'order_status' else c for c in cols)})")
    return db


def ins(db: sqlite3.Connection, table: str, **row) -> None:
    db.execute(f"insert into {table}({', '.join(row)}) values({', '.join('?' for _ in row)})", list(row.values()))


def dirty_db() -> sqlite3.Connection:
    db = full_schema()
    # products: p3 has no category and no attributes; p4/p5 have categories with no translation; p6 has weight 0
    good = dict(product_weight_g=100, product_length_cm=10, product_height_cm=10, product_width_cm=10)
    for pid, cat, extra in (("PROD-SECRET-1", "a", good), ("PROD-SECRET-2", "a", good), ("PROD-SECRET-3", None, {}),
                            ("PROD-SECRET-4", "zz", good), ("PROD-SECRET-5", "zz2", good),
                            ("PROD-SECRET-6", "a", {**good, "product_weight_g": 0})):
        ins(db, "ecom_products", product_id=pid, product_category_name=cat, **extra)
    for k, v in (("a", "A"), ("b", None), ("a", "A2")):          # 'b' has no English name; key 'a' occurs twice
        ins(db, "ecom_category_translation", product_category_name=k, product_category_name_english=v)
    # orders o1..o8
    base = dict(order_purchase_timestamp="2020-01-02T00:00:00", order_approved_at="2020-01-03T00:00:00",
                order_delivered_carrier_date="2020-01-04T00:00:00")
    orders = {
        1: dict(order_status="delivered", **base),
        2: dict(order_status="shipped", **{**base, "order_approved_at": "2020-01-01T00:00:00"}),   # approved before purchase
        3: dict(order_status="weird", **{**base, "order_delivered_carrier_date": "2020-01-02T00:00:00"}),   # carrier before approval
        4: dict(order_status=None, **{**base, "order_purchase_timestamp": "2999-01-01T00:00:00", "order_approved_at": None,
                                      "order_delivered_carrier_date": None}),                        # NULL status, future purchase
        5: dict(order_status="canceled", **base), 6: dict(order_status="delivered", **base),
        7: dict(order_status="delivered", **base), 8: dict(order_status="delivered", **base),
    }
    for n, row in orders.items():
        ins(db, "ecom_orders", order_id=f"ORD-SECRET-{n}", customer_id="CUST-SECRET-1", **row)
    for n, price, freight in ((1, 10, 2), (1, 5, 1), (2, -1, 1), (3, None, 1), (6, 10, 0), (7, 10, 0)):
        ins(db, "ecom_order_items", order_id=f"ORD-SECRET-{n}", order_item_id=1, product_id="PROD-SECRET-1", seller_id="SELL-SECRET-1",
            price=price, freight_value=freight)
    for n, value in ((1, 10), (1, 8), (2, 5), (3, None), (6, 10.5), (7, -3), (99, 1)):                  # 99 is an orphan payment
        ins(db, "ecom_order_payments", order_id=f"ORD-SECRET-{n}", payment_sequential=1, payment_value=value)
    for rid, score, created, answered in (("REV-SECRET-1", 5, "2020-02-01", "2020-02-02"), ("REV-SECRET-2", 0, "2020-02-01", "2020-02-02"),
                                          ("REV-SECRET-3", None, "2020-02-01", "2020-02-02"), ("REV-SECRET-4", 6, "2020-02-05", "2020-02-02")):
        ins(db, "ecom_order_reviews", review_id=rid, order_id="ORD-SECRET-1", review_score=score, review_creation_date=created,
            review_answer_timestamp=answered, review_comment_message="secret review text")
    for cid, zip_, city, state in (("CUST-SECRET-1", "z1", "SECRET-CITY", "SP"), ("CUST-SECRET-2", None, "SECRET-CITY", "SP"),
                                   ("CUST-SECRET-3", "z9", "SECRET-CITY", "SP"), ("CUST-SECRET-4", "z1", None, "SP")):
        ins(db, "ecom_customers", customer_id=cid, customer_unique_id=cid, customer_zip_code_prefix=zip_, customer_city=city,
            customer_state=state)
    for sid, zip_, state in (("SELL-SECRET-1", "z1", "SP"), ("SELL-SECRET-2", "zx", "SP"), ("SELL-SECRET-3", "z1", None)):
        ins(db, "ecom_sellers", seller_id=sid, seller_zip_code_prefix=zip_, seller_city="SECRET-CITY", seller_state=state)
    for zip_, lat, lng, state in (("z1", -23.5, -46.6, "SP"), ("z1", -23.5, -46.6, "SP"), ("z2", None, -46.0, "SP"),
                                  ("z3", 40.0, -46.0, "SP"), ("z4", -20.0, -40.0, "SP"), ("z4", -20.0, -40.0, "RJ")):
        ins(db, "ecom_geolocation", geolocation_zip_code_prefix=zip_, geolocation_lat=lat, geolocation_lng=lng, geolocation_city="SECRET-CITY",
            geolocation_state=state)
    return db


EXPECTED = {
    "ECOM-DQ-CAT-NULL": 1, "ECOM-DQ-CAT-UNMATCHED": 2, "ECOM-DQ-CAT-TRANSLATION": 1,
    "ECOM-DQ-ORD-STATUS": 2, "ECOM-DQ-REV-SCORE": 3, "ECOM-DQ-PAY-VALUE": 2, "ECOM-DQ-ITEM-AMOUNT": 2, "ECOM-DQ-PAY-MISSING": 3,
    "ECOM-DQ-ORD-NO-ITEMS": 3, "ECOM-DQ-PAY-MISMATCH": 2,
    "ECOM-DQ-PROD-ATTR": 2, "ECOM-DQ-CUST-LOC": 2, "ECOM-DQ-SELL-LOC": 1,
    "ECOM-DQ-GEO-CUST-ZIP": 1, "ECOM-DQ-GEO-SELL-ZIP": 1, "ECOM-DQ-GEO-COORD": 2, "ECOM-DQ-GEO-ZIP-STATE": 1,
    "ECOM-DQ-TS-APPROVED": 1, "ECOM-DQ-TS-CARRIER": 1, "ECOM-DQ-TS-FUTURE": 1, "ECOM-DQ-TS-REVIEW": 1,
}
SECRETS = ["ORD-SECRET", "CUST-SECRET", "PROD-SECRET", "SELL-SECRET", "REV-SECRET", "SECRET-CITY", "secret review text", "hunter2",
           "dq_reader", "FIXTUREPC"]


def profiling(db: sqlite3.Connection | None = None, *, budget: float | None = None, cost: float = 0.0, **raw) -> EcommerceProfilingService:
    """A profiling service over the oracle database, with the REAL verified-connection logic and the real statement guard."""
    database = db if db is not None else dirty_db()
    if budget is None:
        return EcommerceProfilingService(connect=sqlite_connect(database, **raw), clock=lambda: NOW)
    clock = FakeClock()
    return EcommerceProfilingService(connect=sqlite_connect(database, clock=clock, cost=cost, **raw), clock=lambda: NOW, monotonic=clock,
                                     budget_seconds=budget)


def affected(result) -> dict[str, int | None]:
    return {e["rule_id"]: e["affected_count"] for e in result.to_dict()["evidence"] if e["type"] == "business_rule"}
