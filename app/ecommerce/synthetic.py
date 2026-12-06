"""SYNTHETIC Ecommerce sample data (NOT the Olist dataset).

A tiny, deterministic, invented dataset with the same nine tables and columns as the Olist import, so a fresh clone can
create ``dataops_ecommerce_demo`` and exercise the Ecommerce diagnostics and the Database Explorer without downloading
anything. Every key starts with ``syn`` and every free-text value says "Synthetic", so it can never be mistaken for real
data. No Olist row, value or identifier is copied: values come from a seeded random generator.

The original Olist dataset (CC BY-NC-SA 4.0) is optional and is never bundled: see docs/ecommerce-data.md.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.db.ecommerce_schema import ECOMMERCE_TABLE_NAMES

SYNTHETIC_PREFIX = "syn"
SYNTHETIC_NOTICE = "SYNTHETIC SAMPLE DATA - invented for development; not the Olist dataset."
DEFAULT_SEED = 20260115
STATES = ("SP", "RJ", "MG", "RS", "BA")
CATEGORIES = (("synthetic_garden", "synthetic_garden_en"), ("synthetic_toys", "synthetic_toys_en"),
              ("synthetic_books", "synthetic_books_en"), ("synthetic_tools", "synthetic_tools_en"))
PAYMENT_TYPES = ("credit_card", "boleto", "voucher", "debit_card")
STATUSES = ("delivered", "delivered", "delivered", "shipped", "canceled")


def _id(kind: str, n: int) -> str:
    return f"{SYNTHETIC_PREFIX}_{kind}_{n:05d}"  # <= 32 characters, always starts with "syn"


def generate_synthetic(*, seed: int = DEFAULT_SEED, customers: int = 40, orders: int = 60, sellers: int = 6,
                       products: int = 12) -> dict[str, list[dict[str, Any]]]:
    """Return ``{table: [row, ...]}`` for the nine tables. Same arguments always give identical rows."""
    rng = random.Random(seed)
    base = datetime(2026, 1, 1, 9, 0, 0)
    zips = [f"{10000 + i * 111:05d}" for i in range(8)]
    out: dict[str, list[dict[str, Any]]] = {name: [] for name in ECOMMERCE_TABLE_NAMES}

    for i, z in enumerate(zips):
        out["ecom_geolocation"].append({"geolocation_zip_code_prefix": z, "geolocation_lat": Decimal(f"{-23.0 + i * 0.1:.7f}"),
                                        "geolocation_lng": Decimal(f"{-46.0 + i * 0.1:.7f}"),
                                        "geolocation_city": f"Synthetic City {i + 1}", "geolocation_state": STATES[i % len(STATES)]})
    for pt, en in CATEGORIES:
        out["ecom_category_translation"].append({"product_category_name": pt, "product_category_name_english": en})
    for n in range(1, customers + 1):
        z = zips[n % len(zips)]
        out["ecom_customers"].append({"customer_id": _id("cust", n), "customer_unique_id": _id("uniq", n),
                                      "customer_zip_code_prefix": z, "customer_city": f"Synthetic City {n % len(zips) + 1}",
                                      "customer_state": STATES[n % len(STATES)]})
    for n in range(1, sellers + 1):
        out["ecom_sellers"].append({"seller_id": _id("sell", n), "seller_zip_code_prefix": zips[n % len(zips)],
                                    "seller_city": f"Synthetic City {n % len(zips) + 1}", "seller_state": STATES[n % len(STATES)]})
    for n in range(1, products + 1):
        out["ecom_products"].append({"product_id": _id("prod", n), "product_category_name": CATEGORIES[n % len(CATEGORIES)][0],
                                     "product_name_lenght": rng.randint(20, 60), "product_description_lenght": rng.randint(100, 900),
                                     "product_photos_qty": rng.randint(1, 5), "product_weight_g": rng.randint(100, 5000),
                                     "product_length_cm": rng.randint(10, 60), "product_height_cm": rng.randint(5, 40),
                                     "product_width_cm": rng.randint(5, 40)})
    for n in range(1, orders + 1):
        oid, status = _id("ord", n), rng.choice(STATUSES)
        purchase = base + timedelta(hours=rng.randint(0, 24 * 90))
        approved = purchase + timedelta(hours=1)
        carrier = approved + timedelta(days=1) if status in ("delivered", "shipped") else None
        delivered = carrier + timedelta(days=rng.randint(2, 8)) if status == "delivered" else None
        out["ecom_orders"].append({"order_id": oid, "customer_id": _id("cust", rng.randint(1, customers)), "order_status": status,
                                   "order_purchase_timestamp": purchase, "order_approved_at": approved,
                                   "order_delivered_carrier_date": carrier, "order_delivered_customer_date": delivered,
                                   "order_estimated_delivery_date": purchase + timedelta(days=15)})
        total = Decimal("0.00")
        for line in range(1, rng.randint(1, 3) + 1):
            price, freight = Decimal(rng.randint(500, 20000)) / 100, Decimal(rng.randint(300, 2500)) / 100
            total += price + freight
            out["ecom_order_items"].append({"order_id": oid, "order_item_id": line, "product_id": _id("prod", rng.randint(1, products)),
                                            "seller_id": _id("sell", rng.randint(1, sellers)),
                                            "shipping_limit_date": purchase + timedelta(days=3), "price": price,
                                            "freight_value": freight})
        out["ecom_order_payments"].append({"order_id": oid, "payment_sequential": 1, "payment_type": rng.choice(PAYMENT_TYPES),
                                           "payment_installments": rng.randint(1, 6), "payment_value": total})
        if status == "delivered":
            out["ecom_order_reviews"].append({"review_id": _id("rev", n), "order_id": oid, "review_score": rng.randint(1, 5),
                                              "review_comment_title": "Synthetic review",
                                              "review_comment_message": "Synthetic review text, invented for development.",
                                              "review_creation_date": delivered + timedelta(days=1),
                                              "review_answer_timestamp": delivered + timedelta(days=2)})
    return out
