from pathlib import Path
import argparse
import sys

import pandas as pd
from sqlalchemy import (
    BigInteger,
    DateTime,
    Integer,
    Numeric,
    SmallInteger,
    Unicode,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.dialects.mssql import NVARCHAR
from sqlalchemy.types import Float

from app.config import get_settings
from app.db.connection import make_engine


DATA_DIR = Path("docs") / "E-Commerce Dataset"
TARGET_DB = "dataops_ecommerce_demo"
CHUNK_SIZE = 10_000

from app.db.ecommerce_schema import FILES  # noqa: E402  (the table structure lives in one place)


def main() -> int:
    parser = argparse.ArgumentParser(description="Import the Olist CSV dataset.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate CSV files and destination without writing to SQL Server.",
    )
    parser.add_argument("--data-dir", type=Path, default=None,
                        help="Folder holding the original Olist CSV files (default: docs/E-Commerce Dataset).")
    args = parser.parse_args()
    data_dir = args.data_dir or DATA_DIR

    missing = [
        filename for filename in FILES
        if not (data_dir / filename).is_file()
    ]
    if missing:
        print("Missing CSV files:")
        for filename in missing:
            print(f"  - {filename}")
        return 1

    settings = get_settings()

    # Connect to the dedicated database, not the configured simulator DB.
    engine = make_engine(
        settings, database=TARGET_DB, admin=False
    )

    try:
        inspector = inspect(engine)
        existing = set(inspector.get_table_names())

        target_tables = {table for table, _ in FILES.values()}
        collisions = sorted(existing & target_tables)
        if collisions:
            print("Import stopped: destination tables already exist:")
            for table in collisions:
                print(f"  - {table}")
            print("No tables were overwritten. Inspect the existing tables first.")
            return 2

        print(f"Target database: {TARGET_DB}")
        print(f"CSV directory: {data_dir.resolve()}")
        print(f"Batch size: {CHUNK_SIZE:,}")
        print("Preflight passed: none of the target tables exist.")

        if args.dry_run:
            print("\\nDRY RUN: validating CSV data in batches; no database writes.")
            for filename, (table, schema) in FILES.items():
                total = 0
                for chunk in pd.read_csv(
                    data_dir / filename,
                    chunksize=CHUNK_SIZE,
                    dtype={
                        column: "string"
                        for column in schema
                        if isinstance(schema[column], NVARCHAR)
                        or isinstance(schema[column], Unicode)
                    },
                ):
                    for column, sql_type in schema.items():
                        if isinstance(sql_type, DateTime):
                            raw = chunk[column]
                            parsed = pd.to_datetime(raw, errors="coerce")
                            invalid = raw.notna() & parsed.isna()
                            if invalid.any():
                                raise ValueError(
                                    f"{filename}: {invalid.sum()} invalid "
                                    f"timestamp(s) in {column}"
                                )
                            chunk[column] = parsed

                    total += len(chunk)

                print(f"  VALID: {filename} -> {table} ({total:,} rows)")

            print("\\nDRY RUN PASSED: no tables or rows were written.")
            return 0

        for filename, (table, schema) in FILES.items():
            path = data_dir / filename
            print(f"\nImporting {filename} -> {table}")

            total = 0
            first_batch = True

            try:
                reader = pd.read_csv(
                    path,
                    chunksize=CHUNK_SIZE,
                    dtype={
                        column: "string"
                        for column in schema
                        if isinstance(schema[column], NVARCHAR)
                        or isinstance(schema[column], Unicode)
                    },
                )

                for chunk in reader:
                    # Convert known timestamp columns; invalid non-empty
                    # values fail rather than silently becoming missing.
                    for column, sql_type in schema.items():
                        if isinstance(sql_type, DateTime):
                            raw = chunk[column]
                            parsed = pd.to_datetime(raw, errors="coerce")
                            invalid = raw.notna() & parsed.isna()
                            if invalid.any():
                                raise ValueError(
                                    f"{filename}: {invalid.sum()} invalid "
                                    f"timestamp(s) in {column}"
                                )
                            chunk[column] = parsed

                    chunk.to_sql(
                        name=table,
                        con=engine,
                        if_exists="fail" if first_batch else "append",
                        index=False,
                        chunksize=1000,
                        dtype=schema,
                        method=None,
                    )
                    total += len(chunk)
                    first_batch = False

                print(f"  Imported rows: {total:,}")

            except Exception:
                print(
                    f"ERROR while importing {filename}. "
                    "Some tables may already have been imported. "
                    "Do not rerun blindly; inspect the destination first."
                )
                raise

        print("\nImport finished. Verifying destination row counts...")
        with engine.connect() as conn:
            for table, _ in FILES.values():
                count = conn.execute(
                    text(f"SELECT COUNT_BIG(*) FROM dbo.[{table}]")
                ).scalar_one()
                print(f"  {table}: {count:,}")

        print("\nImport completed. Compare these counts with source CSV row counts.")
        return 0

    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
