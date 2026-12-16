"""Read-only check of the data-quality rule file the Ecommerce diagnostics use. Makes NO database connection and runs no SQL.

    python -m scripts.ecommerce_config_check [--expect-sha256 <hex>]

The Ecommerce service reports every rule-file problem as the generic ``ECOM-RULE-CONFIG`` so a caller never sees file content. This operator tool runs the same
``_read_config`` validation the service runs and prints the SAFE ``DataQualityConfigError`` message (it names a rule or key, never a credential), whether the file
exists and is readable by the current account, its SHA-256, and the invariants the Ecommerce rules must keep. Exit 0 only when every check passes."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

from app.diagnostics.data_quality_engine import DEFAULT_CONFIG_PATH, REPO_ROOT, DataQualityConfigError
from app.ecommerce.diagnostics import _read_config


def _invariants(config: dict) -> list[tuple[str, bool]]:
    rules = {str(r.get("id")): r for r in config.get("rules", []) if isinstance(r, dict)}
    return [
        ("execution mode is read_only", (config.get("execution") or {}).get("mode") == "read_only"),
        ("OLIST-008 is a business_signal", rules.get("OLIST-008", {}).get("classification") == "business_signal"),
        ("OLIST-009 is present and disabled", "OLIST-009" in rules and rules["OLIST-009"].get("enabled") is False),
    ]


def run(path: Path = DEFAULT_CONFIG_PATH, expect_sha256: str | None = None) -> int:
    try:
        shown = path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        shown = path.name
    print(f"project root : {REPO_ROOT}")
    print(f"rule file    : {shown}")
    exists = path.is_file()
    readable = exists and os.access(path, os.R_OK)
    print(f"exists       : {'yes' if exists else 'NO'}")
    print(f"readable     : {'yes' if readable else 'NO'}")
    if not (exists and readable):
        print("RESULT: FAIL (the rule file is missing or not readable by this account)")
        return 1
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    print(f"sha256       : {digest}")
    ok = True
    if expect_sha256:
        match = digest.lower() == expect_sha256.lower().removeprefix("sha256:")
        print(f"expected hash: {'MATCH' if match else 'MISMATCH'}")
        ok = ok and match
    try:
        config, _ = _read_config(path)
    except DataQualityConfigError as exc:
        print(f"validation   : FAIL - {exc}")
        print("RESULT: FAIL")
        return 1
    print(f"validation   : ok (version {config.get('version')}, {len(config['rules'])} rules)")
    for label, passed in _invariants(config):
        print(f"invariant    : {'ok  ' if passed else 'FAIL'} {label}")
        ok = ok and passed
    print("RESULT: PASS" if ok else "RESULT: FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--expect-sha256", default=None, help="fail unless the rule file has this SHA-256")
    args = parser.parse_args(argv)
    return run(expect_sha256=args.expect_sha256)


if __name__ == "__main__":
    sys.exit(main())
