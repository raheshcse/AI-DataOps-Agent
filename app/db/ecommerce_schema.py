"""The nine Ecommerce tables, exactly as ``scripts/import_olist_dataset.py`` creates them.

This is the single source of the Ecommerce table structure. It was moved here VERBATIM from the importer (same table
names, column names, SQL types and nullability) so that the synthetic sample loader and the importer produce the same
tables. As before there are **no primary keys, foreign keys, indexes or constraints**: ``pandas.DataFrame.to_sql`` never
created any. A future schema improvement must be proposed as a separate, versioned migration; it is not made here.

Column types come from the original dtype maps; every column is nullable (the ``to_sql`` default).
"""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Integer, MetaData, Numeric, SmallInteger, Table, Unicode
from sqlalchemy.dialects.mssql import NVARCHAR

# Each CSV file name -> (destination table, {column: SQL type}).
FILES = {
    "olist_customers_dataset.csv": ("ecom_customers", {
        "customer_id": NVARCHAR(32),
        "customer_unique_id": NVARCHAR(32),
        "customer_zip_code_prefix": NVARCHAR(10),
        "customer_city": Unicode(100),
        "customer_state": NVARCHAR(2),
    }),
    "olist_geolocation_dataset.csv": ("ecom_geolocation", {
        "geolocation_zip_code_prefix": NVARCHAR(10),
        "geolocation_lat": Numeric(10, 7),
        "geolocation_lng": Numeric(10, 7),
        "geolocation_city": Unicode(100),
        "geolocation_state": NVARCHAR(2),
    }),
    "olist_orders_dataset.csv": ("ecom_orders", {
        "order_id": NVARCHAR(32),
        "customer_id": NVARCHAR(32),
        "order_status": NVARCHAR(30),
        "order_purchase_timestamp": DateTime(),
        "order_approved_at": DateTime(),
        "order_delivered_carrier_date": DateTime(),
        "order_delivered_customer_date": DateTime(),
        "order_estimated_delivery_date": DateTime(),
    }),
    "olist_order_items_dataset.csv": ("ecom_order_items", {
        "order_id": NVARCHAR(32),
        "order_item_id": Integer(),
        "product_id": NVARCHAR(32),
        "seller_id": NVARCHAR(32),
        "shipping_limit_date": DateTime(),
        "price": Numeric(12, 2),
        "freight_value": Numeric(12, 2),
    }),
    "olist_order_payments_dataset.csv": ("ecom_order_payments", {
        "order_id": NVARCHAR(32),
        "payment_sequential": Integer(),
        "payment_type": NVARCHAR(30),
        "payment_installments": Integer(),
        "payment_value": Numeric(12, 2),
    }),
    "olist_order_reviews_dataset.csv": ("ecom_order_reviews", {
        "review_id": NVARCHAR(32),
        "order_id": NVARCHAR(32),
        "review_score": SmallInteger(),
        "review_comment_title": Unicode(2000),
        "review_comment_message": Unicode(4000),
        "review_creation_date": DateTime(),
        "review_answer_timestamp": DateTime(),
    }),
    "olist_products_dataset.csv": ("ecom_products", {
        "product_id": NVARCHAR(32),
        "product_category_name": Unicode(100),
        "product_name_lenght": Integer(),
        "product_description_lenght": Integer(),
        "product_photos_qty": Integer(),
        "product_weight_g": Integer(),
        "product_length_cm": Integer(),
        "product_height_cm": Integer(),
        "product_width_cm": Integer(),
    }),
    "olist_sellers_dataset.csv": ("ecom_sellers", {
        "seller_id": NVARCHAR(32),
        "seller_zip_code_prefix": NVARCHAR(10),
        "seller_city": Unicode(100),
        "seller_state": NVARCHAR(2),
    }),
    "product_category_name_translation.csv": (
        "ecom_category_translation", {
            "product_category_name": Unicode(100),
            "product_category_name_english": Unicode(100),
        }
    ),
}


TABLE_COLUMNS: dict[str, dict] = {table: columns for table, columns in FILES.values()}
ECOMMERCE_TABLE_NAMES = tuple(TABLE_COLUMNS)

ecommerce_metadata = MetaData()  # deliberately no naming convention: no constraints or indexes exist to name
ecommerce_tables: dict[str, Table] = {
    name: Table(name, ecommerce_metadata, *[Column(col, type_, nullable=True) for col, type_ in columns.items()])
    for name, columns in TABLE_COLUMNS.items()
}
