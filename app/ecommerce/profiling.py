"""Phase 9.5: reusable, deterministic, counts-only data-quality profiling for ``dataops_ecommerce_demo``.

Every rule is a fixed, explainable definition: identifier, name, description, severity, tables, detection, expected condition,
recommendation and a remediation CLASSIFICATION (advice only: nothing here repairs data). The only SQL is one aggregate
``SELECT COUNT_BIG(...)`` per rule, written below as a fixed string with bound parameters for every value; it has to pass the
existing statement guard (``check_statement``), which a test checks for every rule. The language model never supplies a rule, a
column, a threshold or a table. Results hold rule ids, table names, counts and aggregate dates; never a customer, order,
product, seller, review or location value.

Nothing assumes that SQL Server declares foreign keys. A NULL reference is not an unmatched reference; the existing referential
checks (``check_referential_integrity``) own the orphan counts and the candidate-key checks own the duplicate counts, so those
are referenced here and not repeated.

Observations that the owner made by hand about the real data (for example how many products have no category) are NOT encoded
anywhere. The live count is calculated on every call.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy import text

from app.diagnostics.models import (
    STATUS_ERROR,
    STATUS_ISSUE,
    STATUS_OK,
    STATUS_WARNING,
    DiagnosticResult,
    InvalidInput,
    worst_severity,
)
from app.ecommerce import diagnostics as dx
from app.ecommerce.guard import GuardRefusal

# ------------------------------------------------------------------------------------------------ closed vocabularies
GROUPS = ("categories", "orders_payments", "completeness", "geolocation", "timestamps")
CLASSIFICATIONS = ("integrity", "quality", "business_signal")
REMEDIATIONS = ("none", "source_data_review", "reference_data_update", "pipeline_investigation", "human_review")
SEVERITIES = ("high", "medium", "low")

VALID_ORDER_STATUSES = ("approved", "canceled", "created", "delivered", "invoiced", "processing", "shipped", "unavailable")
REVIEW_SCORE_RANGE = (1, 5)
PAYMENT_TOLERANCE = 1.0               # currency units: a difference up to this between paid and billed is rounding, not a finding
BRAZIL_LAT = (-34.0, 6.0)             # a coarse bounding box: a point outside it cannot be a Brazilian postcode centroid
BRAZIL_LNG = (-74.5, -33.5)
MAX_DISTRIBUTION_BUCKETS = 36         # monthly buckets, one aggregate statement

GROUP_TOOLS = {
    "categories": "check_product_categories",
    "orders_payments": "check_order_payment_consistency",
    "completeness": "check_entity_completeness",
    "geolocation": "check_geolocation_consistency",
    "timestamps": "check_timestamp_anomalies",
}
SUMMARY_TOOL = "summarize_data_quality"
PROPOSED_TOOLS = tuple(GROUP_TOOLS.values()) + (SUMMARY_TOOL,)

CLASS_TO_STATUS = {"integrity": "failed", "quality": "flagged", "business_signal": "flagged"}
SEVERITY_TO_DIAG = {"high": "high", "medium": "medium", "low": "low"}


@dataclass(frozen=True)
class BusinessRule:
    id: str
    group: str
    name: str
    description: str
    severity: str
    tables: tuple[str, ...]
    needs: tuple[tuple[str, str], ...]            # (table, column) pairs that must exist, or the rule is "not assessed"
    detection: str                                # what is counted, in words
    expected: str
    classification: str
    remediation: str
    recommendation: str
    sql: str                                      # one aggregate SELECT COUNT_BIG(...); every value is a bound parameter
    params: dict[str, Any] = field(default_factory=dict)
    scope_table: str | None = None                # the table whose row count is the denominator

    def __post_init__(self) -> None:
        assert self.group in GROUPS and self.classification in CLASSIFICATIONS and self.remediation in REMEDIATIONS
        assert self.severity in SEVERITIES and self.sql.startswith("SELECT COUNT_BIG(")

    def definition(self) -> dict[str, Any]:
        """The fixed, secret-free definition (what a report names and what the ruleset digest covers)."""
        return {"id": self.id, "group": self.group, "name": self.name, "description": self.description,
                "severity": self.severity, "tables": list(self.tables), "detection": self.detection, "expected": self.expected,
                "classification": self.classification, "remediation_classification": self.remediation,
                "recommendation": self.recommendation, "sql": self.sql, "params": dict(self.params)}


def _status_params() -> dict[str, Any]:
    return {f"s{i}": s for i, s in enumerate(VALID_ORDER_STATUSES)}


_STATUS_LIST = ", ".join(f":s{i}" for i in range(len(VALID_ORDER_STATUSES)))
_P = "[ecom_products]"
_PAID_BILLED = (
    "SELECT COUNT_BIG(*) FROM (SELECT p.[order_id] FROM "
    "(SELECT [order_id], SUM([payment_value]) AS paid FROM dbo.[ecom_order_payments] WHERE [order_id] IS NOT NULL GROUP BY [order_id]) p "
    "JOIN (SELECT [order_id], SUM([price] + [freight_value]) AS billed FROM dbo.[ecom_order_items] WHERE [order_id] IS NOT NULL "
    "GROUP BY [order_id]) i ON i.[order_id] = p.[order_id] WHERE ABS(p.paid - i.billed) > :tolerance) mismatched")


def _rule(id_: str, group: str, name: str, description: str, severity: str, table: str, needs: tuple[tuple[str, str], ...],
          detection: str, classification: str, remediation: str, recommendation: str, sql: str,
          params: dict[str, Any] | None = None, expected: str = "0 rows", extra_tables: tuple[str, ...] = (),
          scope_table: str | None = None) -> BusinessRule:
    return BusinessRule(id_, group, name, description, severity, (table,) + extra_tables, needs, detection, expected,
                        classification, remediation, recommendation, sql, params or {}, scope_table or table)


def _count(table: str, where: str, alias: str = "") -> str:
    return f"SELECT COUNT_BIG(*) FROM dbo.[{table}]{(' ' + alias) if alias else ''} WHERE {where}"


RULES: tuple[BusinessRule, ...] = (
    # ---------------------------------------------------------------------------------------------- categories
    _rule("ECOM-DQ-CAT-NULL", "categories", "Products have a category", "A product with no category cannot be grouped or "
          "translated.", "medium", "ecom_products", (("ecom_products", "product_category_name"),),
          "products whose product_category_name is NULL", "quality", "source_data_review",
          "Check whether the source extract omits the category or the product genuinely has none.",
          _count("ecom_products", "[product_category_name] IS NULL")),
    _rule("ECOM-DQ-CAT-UNMATCHED", "categories", "Product categories exist in the translation table", "A non-NULL category that has "
          "no translation row cannot be shown in English.", "medium", "ecom_products",
          (("ecom_products", "product_category_name"), ("ecom_category_translation", "product_category_name")),
          "products with a non-NULL category that matches no ecom_category_translation row", "quality", "reference_data_update",
          "Compare the unmatched category names with the translation reference data; a new translation row may be needed.",
          "SELECT COUNT_BIG(*) FROM dbo.[ecom_products] p WHERE p.[product_category_name] IS NOT NULL AND NOT EXISTS "
          "(SELECT 1 FROM dbo.[ecom_category_translation] t WHERE t.[product_category_name] = p.[product_category_name])",
          extra_tables=("ecom_category_translation",)),
    _rule("ECOM-DQ-CAT-TRANSLATION", "categories", "Translation rows are complete", "A translation row with no English name "
          "translates nothing.", "low", "ecom_category_translation", (("ecom_category_translation", "product_category_name_english"),),
          "translation rows whose product_category_name_english is NULL", "quality", "reference_data_update",
          "Complete or remove the incomplete translation rows in the reference data.",
          _count("ecom_category_translation", "[product_category_name_english] IS NULL")),
    # ------------------------------------------------------------------------------------------ orders and payments
    _rule("ECOM-DQ-ORD-STATUS", "orders_payments", "Order status is a known value", "Every order status must be one of the "
          "documented statuses.", "high", "ecom_orders", (("ecom_orders", "order_status"),),
          "orders whose order_status is NULL or not one of " + ", ".join(VALID_ORDER_STATUSES), "integrity", "source_data_review",
          "Find which status value the source system sends that this vocabulary does not list.",
          _count("ecom_orders", f"[order_status] IS NULL OR [order_status] NOT IN ({_STATUS_LIST})"), _status_params()),
    _rule("ECOM-DQ-REV-SCORE", "orders_payments", "Review score is 1 to 5", "A review score outside 1-5, or missing, is "
          "invalid.", "high", "ecom_order_reviews", (("ecom_order_reviews", "review_score"),),
          "reviews whose review_score is NULL or outside 1-5", "integrity", "source_data_review",
          "Trace the invalid scores to the review feed; do not average them.",
          _count("ecom_order_reviews", "[review_score] IS NULL OR [review_score] < :lo OR [review_score] > :hi"),
          {"lo": REVIEW_SCORE_RANGE[0], "hi": REVIEW_SCORE_RANGE[1]}),
    _rule("ECOM-DQ-PAY-VALUE", "orders_payments", "Payment value is present and not negative", "A payment must carry a "
          "non-negative amount.", "high", "ecom_order_payments", (("ecom_order_payments", "payment_value"),),
          "payments whose payment_value is NULL or negative", "integrity", "source_data_review",
          "Check the payment feed for refunds loaded as negative payments.",
          _count("ecom_order_payments", "[payment_value] IS NULL OR [payment_value] < 0")),
    _rule("ECOM-DQ-ITEM-AMOUNT", "orders_payments", "Item price and freight are present and not negative", "An order line "
          "must carry a non-negative price and freight value.", "high", "ecom_order_items",
          (("ecom_order_items", "price"), ("ecom_order_items", "freight_value")),
          "order items whose price or freight_value is NULL or negative", "integrity", "source_data_review",
          "Check the order-item feed for missing or sign-flipped amounts.",
          _count("ecom_order_items", "[price] IS NULL OR [price] < 0 OR [freight_value] IS NULL OR [freight_value] < 0")),
    _rule("ECOM-DQ-PAY-MISSING", "orders_payments", "Orders have a payment", "An order with no payment row has no recorded "
          "payment.", "low", "ecom_orders", (("ecom_orders", "order_id"), ("ecom_order_payments", "order_id")),
          "orders with no ecom_order_payments row (a NULL order_id on a payment never matches)", "business_signal",
          "human_review", "Decide per order status whether a missing payment is expected (for example an unavailable order).",
          "SELECT COUNT_BIG(*) FROM dbo.[ecom_orders] o WHERE NOT EXISTS (SELECT 1 FROM dbo.[ecom_order_payments] p WHERE p.[order_id] = o.[order_id])",
          extra_tables=("ecom_order_payments",)),
    _rule("ECOM-DQ-ORD-NO-ITEMS", "orders_payments", "Orders have items", "An order with no item row has nothing to ship.",
          "low", "ecom_orders", (("ecom_orders", "order_id"), ("ecom_order_items", "order_id")),
          "orders with no ecom_order_items row", "business_signal", "human_review",
          "Decide per order status whether an order without items is expected (cancelled or unavailable orders often are).",
          "SELECT COUNT_BIG(*) FROM dbo.[ecom_orders] o WHERE NOT EXISTS (SELECT 1 FROM dbo.[ecom_order_items] i WHERE i.[order_id] = o.[order_id])",
          extra_tables=("ecom_order_items",)),
    _rule("ECOM-DQ-PAY-MISMATCH", "orders_payments", "Paid amount matches billed amount", "For an order that has both payments and "
          "items, the paid total should match items plus freight within a rounding tolerance.", "medium", "ecom_orders",
          (("ecom_order_payments", "order_id"), ("ecom_order_payments", "payment_value"), ("ecom_order_items", "order_id"),
           ("ecom_order_items", "price"), ("ecom_order_items", "freight_value")),
          f"orders whose total payment differs from total item price plus freight by more than {PAYMENT_TOLERANCE:g}", "quality",
          "human_review", "Compare a sample of the affected orders by hand: vouchers, instalment interest or partial payments "
          "can explain a difference. The count does not say which.", _PAID_BILLED, {"tolerance": PAYMENT_TOLERANCE},
          extra_tables=("ecom_order_payments", "ecom_order_items"), scope_table="ecom_orders"),
    # -------------------------------------------------------------------------------------------------- completeness
    _rule("ECOM-DQ-PROD-ATTR", "completeness", "Product physical attributes are present and positive", "Weight and dimensions "
          "are needed for freight and logistics analysis.", "low", "ecom_products",
          tuple(("ecom_products", c) for c in ("product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm")),
          "products with a NULL or non-positive weight or dimension", "quality", "source_data_review",
          "Check whether the catalogue source lacks the attribute; a zero weight is usually a placeholder.",
          _count("ecom_products", "[product_weight_g] IS NULL OR [product_weight_g] <= 0 OR [product_length_cm] IS NULL OR "
                 "[product_length_cm] <= 0 OR [product_height_cm] IS NULL OR [product_height_cm] <= 0 OR [product_width_cm] IS NULL "
                 "OR [product_width_cm] <= 0")),
    _rule("ECOM-DQ-CUST-LOC", "completeness", "Customers have a location", "Postcode prefix, city and state are needed for "
          "delivery analysis.", "low", "ecom_customers", tuple(("ecom_customers", c) for c in
                                                                ("customer_zip_code_prefix", "customer_city", "customer_state")),
          "customers with a NULL postcode prefix, city or state", "quality", "source_data_review",
          "Check the customer extract for dropped location columns.",
          _count("ecom_customers", "[customer_zip_code_prefix] IS NULL OR [customer_city] IS NULL OR [customer_state] IS NULL")),
    _rule("ECOM-DQ-SELL-LOC", "completeness", "Sellers have a location", "Postcode prefix, city and state are needed for "
          "logistics analysis.", "low", "ecom_sellers", tuple(("ecom_sellers", c) for c in
                                                             ("seller_zip_code_prefix", "seller_city", "seller_state")),
          "sellers with a NULL postcode prefix, city or state", "quality", "source_data_review",
          "Check the seller extract for dropped location columns.",
          _count("ecom_sellers", "[seller_zip_code_prefix] IS NULL OR [seller_city] IS NULL OR [seller_state] IS NULL")),
    # ---------------------------------------------------------------------------------------------------- geolocation
    _rule("ECOM-DQ-GEO-CUST-ZIP", "geolocation", "Customer postcode prefixes exist in geolocation", "A customer postcode "
          "prefix with no geolocation row cannot be mapped.", "low", "ecom_customers",
          (("ecom_customers", "customer_zip_code_prefix"), ("ecom_geolocation", "geolocation_zip_code_prefix")),
          "customers with a non-NULL postcode prefix that matches no ecom_geolocation row", "quality", "reference_data_update",
          "Extend the geolocation reference data or confirm the prefixes are genuinely unmapped.",
          "SELECT COUNT_BIG(*) FROM dbo.[ecom_customers] c WHERE c.[customer_zip_code_prefix] IS NOT NULL AND NOT EXISTS "
          "(SELECT 1 FROM dbo.[ecom_geolocation] g WHERE g.[geolocation_zip_code_prefix] = c.[customer_zip_code_prefix])",
          extra_tables=("ecom_geolocation",)),
    _rule("ECOM-DQ-GEO-SELL-ZIP", "geolocation", "Seller postcode prefixes exist in geolocation", "A seller postcode prefix "
          "with no geolocation row cannot be mapped.", "low", "ecom_sellers",
          (("ecom_sellers", "seller_zip_code_prefix"), ("ecom_geolocation", "geolocation_zip_code_prefix")),
          "sellers with a non-NULL postcode prefix that matches no ecom_geolocation row", "quality", "reference_data_update",
          "Extend the geolocation reference data or confirm the prefixes are genuinely unmapped.",
          "SELECT COUNT_BIG(*) FROM dbo.[ecom_sellers] s WHERE s.[seller_zip_code_prefix] IS NOT NULL AND NOT EXISTS "
          "(SELECT 1 FROM dbo.[ecom_geolocation] g WHERE g.[geolocation_zip_code_prefix] = s.[seller_zip_code_prefix])",
          extra_tables=("ecom_geolocation",)),
    _rule("ECOM-DQ-GEO-COORD", "geolocation", "Geolocation coordinates are present and plausible", "Latitude and longitude "
          "must exist and fall inside a coarse Brazilian bounding box.", "medium", "ecom_geolocation",
          (("ecom_geolocation", "geolocation_lat"), ("ecom_geolocation", "geolocation_lng")),
          "geolocation rows with a NULL coordinate or a coordinate outside the bounding box", "quality", "source_data_review",
          "Check the geocoding source for swapped or truncated coordinates. The count does not reveal any coordinate.",
          _count("ecom_geolocation", "[geolocation_lat] IS NULL OR [geolocation_lng] IS NULL OR [geolocation_lat] < :lat_lo OR "
                 "[geolocation_lat] > :lat_hi OR [geolocation_lng] < :lng_lo OR [geolocation_lng] > :lng_hi"),
          {"lat_lo": BRAZIL_LAT[0], "lat_hi": BRAZIL_LAT[1], "lng_lo": BRAZIL_LNG[0], "lng_hi": BRAZIL_LNG[1]}),
    _rule("ECOM-DQ-GEO-ZIP-STATE", "geolocation", "A postcode prefix belongs to one state", "A postcode prefix whose "
          "geolocation rows name more than one state is ambiguous.", "low", "ecom_geolocation",
          (("ecom_geolocation", "geolocation_zip_code_prefix"), ("ecom_geolocation", "geolocation_state")),
          "distinct postcode prefixes that appear with more than one state", "quality", "source_data_review",
          "Decide whether the ambiguous prefixes sit on a state border or come from a geocoding error.",
          "SELECT COUNT_BIG(*) FROM (SELECT [geolocation_zip_code_prefix] FROM dbo.[ecom_geolocation] WHERE "
          "[geolocation_zip_code_prefix] IS NOT NULL GROUP BY [geolocation_zip_code_prefix] "
          "HAVING COUNT(DISTINCT [geolocation_state]) > 1) ambiguous", expected="0 prefixes"),
    # --------------------------------------------------------------------------------------------------- timestamps
    _rule("ECOM-DQ-TS-APPROVED", "timestamps", "Approval is not before purchase", "An order cannot be approved before it was "
          "purchased.", "high", "ecom_orders", (("ecom_orders", "order_approved_at"), ("ecom_orders", "order_purchase_timestamp")),
          "orders approved before their purchase timestamp", "integrity", "source_data_review",
          "Check time zones and the order of events in the source system.",
          _count("ecom_orders", "[order_approved_at] < [order_purchase_timestamp]")),
    _rule("ECOM-DQ-TS-CARRIER", "timestamps", "Carrier handover is not before approval", "A carrier handover before approval is "
          "out of sequence.", "medium", "ecom_orders", (("ecom_orders", "order_delivered_carrier_date"),
                                                        ("ecom_orders", "order_approved_at")),
          "orders handed to the carrier before their approval timestamp", "integrity", "source_data_review",
          "Check time zones and whether approval is recorded late.",
          _count("ecom_orders", "[order_delivered_carrier_date] < [order_approved_at]")),
    _rule("ECOM-DQ-TS-FUTURE", "timestamps", "Purchase is not in the future", "A purchase timestamp after the evaluation time "
          "is impossible.", "high", "ecom_orders", (("ecom_orders", "order_purchase_timestamp"),),
          "orders purchased after the evaluation time", "integrity", "source_data_review",
          "Check clock skew or a test record in the source.",
          _count("ecom_orders", "[order_purchase_timestamp] > :now"), {"now": None}),
    _rule("ECOM-DQ-TS-REVIEW", "timestamps", "Review answer is not before creation", "A review cannot be answered before it "
          "was created.", "medium", "ecom_order_reviews", (("ecom_order_reviews", "review_answer_timestamp"),
                                                           ("ecom_order_reviews", "review_creation_date")),
          "reviews answered before their creation date", "integrity", "source_data_review",
          "Check time zones in the review feed.",
          _count("ecom_order_reviews", "[review_answer_timestamp] < [review_creation_date]")),
)
RULES_BY_ID = {r.id: r for r in RULES}
assert len(RULES_BY_ID) == len(RULES)
# Rules that already exist elsewhere and are cross-referenced, never duplicated:
COVERED_ELSEWHERE = {
    "duplicate translation keys": "ECOM-UQ-CATEGORY_TRANSLATION (check_duplicate_keys)",
    "orphan references (orders, items, payments, reviews)": "check_referential_integrity",
    "delivery before purchase": "OLIST-007 (check_delivery_timeline)",
    "delivered orders without delivery dates": "OLIST-005 / OLIST-006 (check_delivery_completeness)",
}


def ruleset_digest() -> str:
    """Hash of every rule definition: reports from different rule versions are never compared as if they were the same."""
    body = json.dumps([r.definition() for r in RULES], sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def rules_for(group: str | None) -> tuple[BusinessRule, ...]:
    if group is not None and group not in GROUPS:
        raise InvalidInput(f"group must be one of: {', '.join(GROUPS)}.")
    return tuple(r for r in RULES if group is None or r.group == group)


# --------------------------------------------------------------------------------------------------------- execution
@dataclass
class RuleOutcome:
    rule: BusinessRule
    affected: int | None = None
    total: int | None = None
    error: str | None = None

    @property
    def status(self) -> str:
        if self.error:
            return "error"
        return "passed" if not self.affected else CLASS_TO_STATUS[self.rule.classification]

    def evidence(self) -> dict[str, Any]:
        r = self.rule
        item: dict[str, Any] = {
            "type": "business_rule", "rule_id": r.id, "name": r.name, "description": r.description, "group": r.group,
            "severity": r.severity, "tables": list(r.tables), "detection": r.detection, "expected": r.expected,
            "classification": r.classification, "status": self.status, "evidence_ref": f"ecom-evidence:{r.id}",
            "recommendation": r.recommendation, "remediation_classification": r.remediation,
            "affected_count": self.affected, "total_in_scope": self.total,
            "affected_ratio": round(self.affected / self.total, 6) if self.affected is not None and self.total else None,
            "actual": None if self.affected is None else f"{self.affected} affected",
        }
        if self.error:
            item["error_type"] = self.error
        return item


def _scope_total(ctx: dx.Context, table: str | None) -> int | None:
    if table is None or table not in ctx.catalog:
        return None
    if table not in ctx.row_counts:
        try:
            ctx.row_counts[table] = int(ctx.conn.scalar(f"SELECT COUNT_BIG(*) FROM dbo.[{table}]"))
        except GuardRefusal:
            raise
        except Exception:  # noqa: BLE001 - the denominator is optional context; the rule's own count stands
            return None
    return ctx.row_counts[table]


def run_rule(ctx: dx.Context, rule: BusinessRule) -> RuleOutcome:
    missing = [(t, c) for t, c in rule.needs if c not in ctx.catalog.get(t, ())]
    if missing:
        return RuleOutcome(rule, error="SchemaMismatch")  # not assessed: never reported as a pass
    params = {k: (v if v is not None else ctx.now[:19]) for k, v in rule.params.items()}  # naive ISO: valid for datetime columns
    try:
        return RuleOutcome(rule, affected=int(ctx.conn.scalar(rule.sql, params or None)), total=_scope_total(ctx, rule.scope_table))
    except GuardRefusal:
        raise
    except Exception as exc:  # noqa: BLE001 - only the exception type is kept; driver text can hold server details
        return RuleOutcome(rule, error=type(exc).__name__)


def _unique_translation_groups(ctx: dx.Context) -> dict[str, Any]:
    """The duplicate-translation-key count comes from the existing candidate-key rule, so the two never disagree."""
    outcome = dx._execute(ctx, dx.MODULE_RULES["ECOM-UQ-CATEGORY_TRANSLATION"])
    return {"rule_id": "ECOM-UQ-CATEGORY_TRANSLATION", "duplicate_groups": outcome.violations, "error_type": outcome.error}


def assemble(name: str, params: dict[str, Any], ctx: dx.Context, outcomes: list[RuleOutcome], *, subject: str,
             extra_evidence: list[dict[str, Any]] | None = None) -> DiagnosticResult:
    failed = [o for o in outcomes if o.status == "failed"]
    flagged = [o for o in outcomes if o.status == "flagged"]
    errors = [o for o in outcomes if o.status == "error"]
    notes = [dx.COUNTS_ONLY_NOTE, dx.CAUSE_NOTE,
             "Rules are fixed definitions; a count says how many rows match, not why. Remediation classifications are advice only: "
             "this tool never changes data."]
    if errors:
        notes.append("INCOMPLETE: " + ", ".join(o.rule.id for o in errors) + " could not be assessed. An unassessed rule is not a pass.")
    observed = {
        "ruleset_digest": ruleset_digest(), "rules_run": len(outcomes) - len(errors), "rules_not_assessed": [o.rule.id for o in errors],
        "affected": {o.rule.id: o.affected for o in outcomes if o.affected is not None},
        "integrity_affected_total": sum(o.affected for o in failed), "quality_affected_total": sum(o.affected for o in flagged),
        "by_status": {s: sum(1 for o in outcomes if o.status == s) for s in ("passed", "failed", "flagged", "error")},
    }
    common = dict(evidence=[o.evidence() for o in outcomes] + list(extra_evidence or []),
                  affected_records=sorted({f"table:{t}" for o in failed + flagged for t in o.rule.tables}),
                  observed_value=observed, expected_value={"integrity_affected_total": 0, "quality_affected_total": 0},
                  parameters=params, notes=notes, evaluated_at=ctx.now,
                  error_code=dx.ECOM_PARTIAL if errors and (failed or flagged) else None)
    listing = lambda items: "; ".join(f"{o.rule.id} {o.affected}" for o in items)  # noqa: E731
    step = "Work through the failed rules first, then the flagged ones; each evidence item names its remediation classification."
    if failed:
        text = f"{len(failed)} of {len(outcomes)} {subject} rule(s) failed: {listing(failed)}."
        if flagged:
            text += f" Flagged: {listing(flagged)}."
        if errors:
            text += f" {len(errors)} rule(s) could not be assessed."
        return DiagnosticResult(name, STATUS_ISSUE, worst_severity(*(SEVERITY_TO_DIAG[o.rule.severity] for o in failed)), text,
                                recommended_next_step=step, **common)
    if flagged:
        text = f"No integrity rule failed in the {subject} check; {len(flagged)} rule(s) flagged: {listing(flagged)}."
        if errors:
            text += f" {len(errors)} rule(s) could not be assessed."
        return DiagnosticResult(name, STATUS_WARNING, worst_severity(*(SEVERITY_TO_DIAG[o.rule.severity] for o in flagged)), text,
                                recommended_next_step=step, **common)
    if errors:
        return DiagnosticResult(name, STATUS_ERROR, "unknown", f"{len(errors)} of {len(outcomes)} {subject} rule(s) could not be "
                                "assessed (schema or database error, details withheld).", recommended_next_step=
                                "Run check_ecommerce_target to see which tables or columns are missing.",
                                **{**common, "error_code": dx.ECOM_SCHEMA_MISMATCH})
    return DiagnosticResult(name, STATUS_OK, "info", f"All {len(outcomes)} {subject} rule(s) passed.", **common)


# ---------------------------------------------------------------------------------------------------------- the checks
def check_group(ctx: dx.Context, group: str) -> DiagnosticResult:
    name = GROUP_TOOLS[group]
    outcomes = [run_rule(ctx, r) for r in rules_for(group)]
    extra: list[dict[str, Any]] = []
    if group == "categories" and "ecom_category_translation" in ctx.catalog:
        extra.append({"type": "covered_elsewhere", **_unique_translation_groups(ctx)})
    return assemble(name, {}, ctx, outcomes, subject=group.replace("_", " "), extra_evidence=extra)


def summarize_data_quality(ctx: dx.Context, group: str | None = None) -> DiagnosticResult:
    selected = rules_for(group)
    outcomes = [run_rule(ctx, r) for r in selected]
    extra = [{"type": "covered_elsewhere", "topic": t, "covered_by": by} for t, by in COVERED_ELSEWHERE.items()]
    return assemble(SUMMARY_TOOL, {"group": group}, ctx, outcomes, subject="data-quality", extra_evidence=extra)


def month_edges(low: Any, high: Any, limit: int = MAX_DISTRIBUTION_BUCKETS) -> tuple[list[str], bool]:
    """Month-start edges from ``low`` to just past ``high``, at most ``limit`` buckets; second value is True when truncated."""
    if not isinstance(low, (datetime, date)) or not isinstance(high, (datetime, date)) or high < low:
        return [], False
    y, m = low.year, low.month
    edges: list[str] = []
    while len(edges) <= limit:
        edges.append(f"{y:04d}-{m:02d}-01T00:00:00")
        if (y, m) > (high.year, high.month):
            return edges, False
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return edges, True


def timestamp_distribution(ctx: dx.Context) -> dict[str, Any]:
    """Orders per purchase month in ONE aggregate statement (counts only). Empty tables give an empty distribution."""
    low, high = ctx.conn.first_row("SELECT MIN([order_purchase_timestamp]) AS lo, MAX([order_purchase_timestamp]) AS hi FROM dbo.[ecom_orders]")
    edges, truncated = month_edges(low, high)
    if len(edges) < 2:
        return {"type": "timestamp_distribution", "table": "ecom_orders", "column": "order_purchase_timestamp", "bucket": "month",
                "buckets": [], "truncated": False}
    cols = ["COUNT_BIG(*) AS total"] + [
        f"SUM(CASE WHEN [order_purchase_timestamp] >= :e{i} AND [order_purchase_timestamp] < :e{i + 1} THEN 1 ELSE 0 END) AS b{i}"
        for i in range(len(edges) - 1)]
    binds = {f"e{i}": edge for i, edge in enumerate(edges)}
    row = tuple(ctx.conn.execute(text(f"SELECT {', '.join(cols)} FROM dbo.[ecom_orders] WHERE [order_purchase_timestamp] IS NOT NULL"),
                                 binds).first())
    return {"type": "timestamp_distribution", "table": "ecom_orders", "column": "order_purchase_timestamp", "bucket": "month",
            "buckets": [{"from": edges[i][:10], "count": int(row[i + 1] or 0)} for i in range(len(edges) - 1)],
            "truncated": truncated, "total": int(row[0])}


def check_timestamp_anomalies(ctx: dx.Context) -> DiagnosticResult:
    outcomes = [run_rule(ctx, r) for r in rules_for("timestamps")]
    extra: list[dict[str, Any]] = []
    for column in ("order_purchase_timestamp",):
        if "ecom_orders" in ctx.catalog and column in ctx.catalog["ecom_orders"]:
            extra.append(timestamp_distribution(ctx))
    return assemble(GROUP_TOOLS["timestamps"], {}, ctx, outcomes, subject="timestamp", extra_evidence=extra)


CHECKS: dict[str, Callable[..., DiagnosticResult]] = {
    GROUP_TOOLS["categories"]: lambda ctx: check_group(ctx, "categories"),
    GROUP_TOOLS["orders_payments"]: lambda ctx: check_group(ctx, "orders_payments"),
    GROUP_TOOLS["completeness"]: lambda ctx: check_group(ctx, "completeness"),
    GROUP_TOOLS["geolocation"]: lambda ctx: check_group(ctx, "geolocation"),
    GROUP_TOOLS["timestamps"]: check_timestamp_anomalies,
    SUMMARY_TOOL: summarize_data_quality,
}


# ----------------------------------------------------------------------------------------------------- trend comparison
def compare_summaries(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Deterministic comparison of two ``summarize_data_quality`` results (``to_dict()`` form). Rules are matched by id; a
    different ruleset digest is reported and the comparison is marked not comparable for the rules that differ."""
    def affected(result: dict[str, Any]) -> dict[str, int | None]:
        return {e["rule_id"]: e.get("affected_count") for e in result.get("evidence", []) if e.get("type") == "business_rule"}

    before, after = affected(previous), affected(current)
    same_rules = (previous.get("observed_value") or {}).get("ruleset_digest") == (current.get("observed_value") or {}).get("ruleset_digest")
    changes: list[dict[str, Any]] = []
    for rid in sorted(set(before) | set(after)):
        b, a = before.get(rid), after.get(rid)
        if b is None or a is None:
            trend = "not_comparable"
        else:
            trend = "worse" if a > b else "better" if a < b else "unchanged"
        changes.append({"rule_id": rid, "before": b, "after": a, "delta": None if b is None or a is None else a - b, "trend": trend})
    return {"same_ruleset": same_rules, "changes": changes,
            "worse": [c["rule_id"] for c in changes if c["trend"] == "worse"],
            "better": [c["rule_id"] for c in changes if c["trend"] == "better"],
            "not_comparable": [c["rule_id"] for c in changes if c["trend"] == "not_comparable"]}
