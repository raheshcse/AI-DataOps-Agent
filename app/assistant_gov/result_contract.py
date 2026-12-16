"""The counts-only result contract for Ecommerce diagnostics (Phase 9.3).

Only counts, rule ids, table tags and approved timestamp aggregates may leave the Ecommerce Diagnostics Service. This module is
used TWICE, independently: by the service before it answers, and by the API before it stores anything. A result that does not
fit is rejected whole with the fixed code ``output_rejected``; nothing is repaired, truncated or partly stored.

Stdlib only (it is part of the service release). It never reports the offending VALUE, only a fixed reason code.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Mapping

MAX_RESULT_BYTES = 64 * 1024
MAX_DEPTH = 8
MAX_NODES = 4000
MAX_STRING = 600

STATUSES = frozenset({"ok", "issue_detected", "warning", "error"})
SEVERITIES = frozenset({"info", "low", "medium", "high", "critical", "unknown"})
RESULT_KEYS = frozenset({"diagnostic_name", "status", "severity", "summary", "evidence", "affected_records", "observed_value",
                         "expected_value", "error_code", "recommended_next_step", "parameters", "notes", "evaluated_at"})
REPORT_KEYS = frozenset({"overall_status", "highest_severity", "counts", "evaluated_at", "results", "ecommerce_summary"})
ROLLUP_TOOL = "run_ecommerce_diagnostics"

# The ONLY columns whose minimum and maximum may be reported (mirrors ``app.ecommerce.diagnostics.TIMESTAMP_COLUMNS``; a test pins equality).
APPROVED_TIMESTAMP_COLUMNS: dict[str, frozenset[str]] = {
    "ecom_orders": frozenset({"order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date",
                              "order_delivered_customer_date", "order_estimated_delivery_date"}),
    "ecom_order_items": frozenset({"shipping_limit_date"}),
    "ecom_order_reviews": frozenset({"review_creation_date", "review_answer_timestamp"}),
}

_KEY = re.compile(r"^[A-Za-z0-9_.:>\- ]{1,80}$")
_FORBIDDEN_KEYS = frozenset({"password", "pwd", "secret", "token", "connection_string", "dsn", "email", "raw_rows", "rows", "row", "values"})
# Column NAMES legitimately appear as keys of count maps ("columns_with_nulls": {name: count}); under such a key only a number may appear.
_SENSITIVE_COLUMNS = frozenset({"customer_id", "customer_unique_id", "seller_id", "order_id", "product_id", "review_id", "customer_city",
                                "customer_state", "seller_city", "seller_state", "customer_zip_code_prefix", "seller_zip_code_prefix",
                                "geolocation_lat", "geolocation_lng", "geolocation_zip_code_prefix", "geolocation_city", "geolocation_state",
                                "review_comment_title", "review_comment_message"})
_TABLE_TAG = re.compile(r"^table:ecom_[a-z_]{1,50}$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})?$")
_HEX_RUN = re.compile(r"[0-9a-fA-F]{24,}")                     # the dataset's customer, order, product and seller ids are 32-hex strings
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_CRED = re.compile(r"(?i)\b(password|pwd|uid|user id|server|driver|trusted_connection|authentication|dsn)\s*=")
_ERROR_CODE = re.compile(r"^[A-Z][A-Z0-9-]{1,40}$")


class ResultRejected(Exception):
    """``code`` is always ``output_rejected``; ``reason`` is a fixed token naming the rule that failed (never a value)."""

    code = "output_rejected"

    def __init__(self, reason: str) -> None:
        super().__init__(f"output_rejected:{reason}")
        self.reason = reason


def canonical_bytes(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def result_digest(payload: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(payload)).hexdigest()


def _scan(value: Any, depth: int, budget: list[int]) -> None:
    budget[0] += 1
    if budget[0] > MAX_NODES:
        raise ResultRejected("too_many_nodes")
    if depth > MAX_DEPTH:
        raise ResultRejected("too_deep")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        if abs(value) > 2 ** 53:
            raise ResultRejected("number_out_of_range")
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ResultRejected("number_not_finite")
        return
    if isinstance(value, str):
        if len(value) > MAX_STRING or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ResultRejected("string_invalid")
        if _HEX_RUN.search(value) or _EMAIL.search(value) or _CRED.search(value) or "://" in value or "\\" in value:
            raise ResultRejected("sensitive_string")
        return
    if isinstance(value, list):
        for item in value:
            _scan(item, depth + 1, budget)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and k.endswith("_sha256") and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v):
                continue                                             # a content hash of a fixed rules file, not a data identifier
            if not isinstance(k, str) or not _KEY.match(k) or k.lower() in _FORBIDDEN_KEYS or k.lower().endswith(("_password", "_secret")):
                raise ResultRejected("key_invalid")
            if k.lower() in _SENSITIVE_COLUMNS and not (v is None or isinstance(v, (bool, int, float))):
                raise ResultRejected("sensitive_column_value")
            if k in ("min", "max", "min_v", "max_v") and not (isinstance(value.get("type"), str) and value["type"] == "timestamp_range"):
                raise ResultRejected("aggregate_outside_timestamp_profile")
            _scan(v, depth + 1, budget)
        return
    raise ResultRejected("type_invalid")


def _check_timestamp_range(item: Mapping[str, Any]) -> None:
    table, column = item.get("table"), item.get("column")
    if not (isinstance(table, str) and isinstance(column, str) and column in APPROVED_TIMESTAMP_COLUMNS.get(table, frozenset())):
        raise ResultRejected("timestamp_column_not_approved")
    if set(item) != {"type", "table", "column", "min", "max"}:
        raise ResultRejected("timestamp_profile_shape")
    for key in ("min", "max"):
        if item[key] is not None and not (isinstance(item[key], str) and _ISO.match(item[key])):
            raise ResultRejected("aggregate_not_a_timestamp")


def _check_result(result: Any) -> None:
    if not isinstance(result, dict) or set(result) != RESULT_KEYS:
        raise ResultRejected("result_shape")
    if result["status"] not in STATUSES or result["severity"] not in SEVERITIES:
        raise ResultRejected("result_enum")
    if not isinstance(result["diagnostic_name"], str) or not re.fullmatch(r"[a-z_]{1,64}", result["diagnostic_name"]):
        raise ResultRejected("result_name")
    if not isinstance(result["summary"], str) or not isinstance(result["evidence"], list) or not isinstance(result["notes"], list) \
            or not isinstance(result["parameters"], dict):
        raise ResultRejected("result_shape")
    if result["error_code"] is not None and not (isinstance(result["error_code"], str) and _ERROR_CODE.match(result["error_code"])):
        raise ResultRejected("error_code_invalid")
    records = result["affected_records"]
    if not isinstance(records, list) or not all(isinstance(r, str) and _TABLE_TAG.match(r) for r in records):
        raise ResultRejected("affected_records_not_table_tags")
    for item in result["evidence"]:
        if not isinstance(item, dict):
            raise ResultRejected("evidence_shape")
        if item.get("type") == "timestamp_range":
            _check_timestamp_range(item)


def validate_result(tool: str, payload: Any) -> None:
    """Raise ``ResultRejected`` unless ``payload`` is a counts-only result of ``tool`` that fits ``MAX_RESULT_BYTES``."""
    if not isinstance(payload, dict):
        raise ResultRejected("not_an_object")
    try:
        size = len(canonical_bytes(payload))
    except (TypeError, ValueError):
        raise ResultRejected("not_serialisable") from None
    if size > MAX_RESULT_BYTES:
        raise ResultRejected("too_large")
    _scan(payload, 0, [0])
    if tool == ROLLUP_TOOL:
        if set(payload) != REPORT_KEYS or not isinstance(payload["results"], list) or not 1 <= len(payload["results"]) <= 20:
            raise ResultRejected("report_shape")
        if payload["overall_status"] not in STATUSES or payload["highest_severity"] not in SEVERITIES:
            raise ResultRejected("report_enum")
        counts = payload["counts"]
        if not isinstance(counts, dict) or not all(isinstance(v, int) and not isinstance(v, bool) for v in counts.values()):
            raise ResultRejected("counts_shape")
        for r in payload["results"]:
            _check_result(r)
    else:
        _check_result(payload)
