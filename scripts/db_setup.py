"""Create the four DataOps databases on YOUR SQL Server (idempotent, non-destructive).

    python -m scripts.db_setup                       # PLAN only: shows what exists and what would be created
    python -m scripts.db_setup --apply               # create only what is missing
    python -m scripts.db_setup --apply --only sim_test,ecommerce
    python -m scripts.db_setup --apply --ecommerce-data none        # Ecommerce tables, no sample rows
    python -m scripts.db_setup --apply --ecommerce-data olist --olist-dir <folder with the Olist CSV files>

Never drops, truncates or overwrites. A database or table that exists is left as it is; data is loaded only into a database
that has none. Needs an account that may CREATE DATABASE (by default your Windows account; add --use-configured-auth to use
DB_AUTH_MODE / DB_USER / DB_PASSWORD instead). The Ecommerce data defaults to SYNTHETIC sample data. The original Olist
dataset is optional and is imported by scripts.import_olist_dataset (see docs/ecommerce-data.md); this script only checks
the CSV files are present and creates the empty database.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from app.db.connection import describe_target
from app.db.ecommerce_schema import FILES
from app.db.explorer import SPECS
from app.db.provision import ECOMMERCE_MODES, SqlServerProvisioner, apply_all, assert_provisioning_allowed, plan_all, render
from app.db.safety import UnsafeTarget
from scripts._common import EXIT_CHECK_FAILED, EXIT_OK, load_settings, log_dir, print_target, run_cli


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.db_setup", description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="create what is missing (default: plan only)")
    parser.add_argument("--only", default="", help="comma-separated subset of: " + ", ".join(s.key for s in SPECS))
    parser.add_argument("--ecommerce-data", choices=ECOMMERCE_MODES, default="synthetic")
    parser.add_argument("--olist-dir", type=Path, default=None, help="folder with the original Olist CSV files (olist mode)")
    parser.add_argument("--use-configured-auth", action="store_true", help="use DB_AUTH_MODE instead of Windows authentication")
    args = parser.parse_args()
    keys = [k.strip() for k in args.only.split(",") if k.strip()]
    unknown = [k for k in keys if k not in {s.key for s in SPECS}]
    if unknown:
        raise UnsafeTarget(f"Refusing: unknown database key(s): {', '.join(unknown)}.")
    settings = load_settings()
    t = describe_target(settings, admin=not args.use_configured_auth)
    print(f"Server={t['server']}  auth={t['auth']}  driver={t['driver']}  encrypt={t['encrypt']}  trust_cert={t['trust_server_certificate']}")
    assert_provisioning_allowed(settings)
    if args.ecommerce_data == "olist" and (not keys or "ecommerce" in keys):
        folder = args.olist_dir
        missing = [f for f in FILES if folder is None or not (folder / f).is_file()]
        if missing:
            print("The original Olist CSV files are not available (they are never bundled). Missing: " + ", ".join(missing))
            print("See docs/ecommerce-data.md, or use the default --ecommerce-data synthetic.")
            return EXIT_CHECK_FAILED
    provisioner = SqlServerProvisioner(settings, use_configured_auth=args.use_configured_auth)
    if args.apply:
        plans = apply_all(provisioner, settings, keys or None, ecommerce_data=args.ecommerce_data, log_dir=log_dir(settings))
    else:
        plans = plan_all(provisioner, keys or None, ecommerce_data=args.ecommerce_data)
    print(render(plans, applied=args.apply))
    if args.apply and args.ecommerce_data == "olist":
        print(f"\nNext: python -m scripts.import_olist_dataset --data-dir \"{args.olist_dir}\"")
    bad = [p for p in plans if p.status in ("error", "conflict")]
    return EXIT_CHECK_FAILED if bad else EXIT_OK


if __name__ == "__main__":
    run_cli(main)
