"""Print (never run) the T-SQL that gives the restricted ``dq_reader`` account SELECT on the Ecommerce database only.

    python -m scripts.db_grants --machine MYPC > dq_reader.sql

Review the output and run it yourself as a SQL Server administrator. This script does not connect to SQL Server.
"""

from __future__ import annotations

import argparse
import os
import socket

from app.db.reader_grants import reader_grant_sql
from scripts._common import EXIT_ENV, EXIT_OK


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.db_grants", description=__doc__.splitlines()[0])
    parser.add_argument("--machine", default=os.environ.get("COMPUTERNAME") or socket.gethostname(),
                        help="machine (or domain) name that owns the dq_reader Windows account")
    args = parser.parse_args()
    try:
        print(reader_grant_sql(args.machine), end="")
    except ValueError as exc:
        print(f"Error: {exc}")
        return EXIT_ENV
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
