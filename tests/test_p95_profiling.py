"""Phase 9.5: business rules and data profiling, against a hand-derived SQLite oracle (no SQL Server, no network)."""

from __future__ import annotations

import json

import pytest

from app.ecommerce import diagnostics as dx
from app.ecommerce import profiling as pf
from app.ecommerce.guard import GuardRefusal, check_statement
from app.ecommerce.profiling_service import EcommerceProfilingService
from tests.ecommerce_support import sqlite_connect
from tests.p95_support import EXPECTED, SECRETS, affected, dirty_db, full_schema, ins, profiling


# ------------------------------------------------------------------------------------------------ the rule catalogue
def test_every_rule_is_a_fixed_aggregate_statement_that_passes_the_existing_guard():
    for rule in pf.RULES:
        check_statement(rule.sql)                                    # the real guard: aggregate SELECT, no literal, no ';', no comment
        assert "'" not in rule.sql and ";" not in rule.sql and "--" not in rule.sql
        assert all(f":{k}" in rule.sql for k in rule.params), rule.id  # every value is a bound parameter that the SQL uses
        assert rule.severity in pf.SEVERITIES and rule.classification in pf.CLASSIFICATIONS and rule.remediation in pf.REMEDIATIONS
        assert rule.description and rule.detection and rule.recommendation and rule.expected and rule.tables
    assert len({r.id for r in pf.RULES}) == len(pf.RULES) == len(EXPECTED)
    assert set(EXPECTED) == set(pf.RULES_BY_ID)


def test_ruleset_digest_is_stable_and_changes_when_a_rule_changes(monkeypatch):
    before = pf.ruleset_digest()
    assert before == pf.ruleset_digest()
    import dataclasses
    changed = tuple(dataclasses.replace(r, severity="low") if r.id == "ECOM-DQ-REV-SCORE" else r for r in pf.RULES)
    monkeypatch.setattr(pf, "RULES", changed)
    assert pf.ruleset_digest() != before


# ------------------------------------------------------------------------------------------------- known-answer counts
def test_every_rule_reports_the_hand_derived_count():
    result = profiling().summarize_data_quality()
    assert affected(result) == EXPECTED
    assert result.status == "issue_detected" and result.error_code is None


@pytest.mark.parametrize("group", pf.GROUPS)
def test_each_group_tool_reports_exactly_its_own_rules(group):
    result = getattr(profiling(), pf.GROUP_TOOLS[group])()
    assert affected(result) == {k: v for k, v in EXPECTED.items() if pf.RULES_BY_ID[k].group == group}


def test_summary_can_be_limited_to_one_group_and_rejects_others():
    s = profiling()
    only = s.summarize_data_quality("geolocation")
    assert set(affected(only)) == {r.id for r in pf.rules_for("geolocation")}
    bad = s.summarize_data_quality("everything; DROP TABLE x")
    assert bad.status == "error" and bad.error_code == "DIAG-INVALID-INPUT"


def test_each_evidence_item_has_the_full_rule_record():
    item = next(e for e in profiling().summarize_data_quality().to_dict()["evidence"] if e["rule_id"] == "ECOM-DQ-CAT-UNMATCHED")
    for key in ("rule_id", "name", "description", "severity", "tables", "detection", "expected", "actual", "affected_count",
                "total_in_scope", "classification", "status", "evidence_ref", "recommendation", "remediation_classification"):
        assert item[key] not in (None, "", []), key
    assert item["affected_count"] == 2 and item["total_in_scope"] == 6 and item["affected_ratio"] == round(2 / 6, 6)
    assert item["evidence_ref"] == "ecom-evidence:ECOM-DQ-CAT-UNMATCHED" and item["status"] == "flagged"


def test_status_follows_classification_integrity_fails_and_quality_flags():
    by = {e["rule_id"]: e["status"] for e in profiling().summarize_data_quality().to_dict()["evidence"] if e["type"] == "business_rule"}
    assert by["ECOM-DQ-REV-SCORE"] == "failed" and by["ECOM-DQ-CAT-NULL"] == "flagged" and by["ECOM-DQ-PAY-MISSING"] == "flagged"


# ------------------------------------------------------------------------------------------------ category quality cases
def categories_db(products, translations):
    db = full_schema()
    for i, cat in enumerate(products):
        ins(db, "ecom_products", product_id=f"p{i}", product_category_name=cat, product_weight_g=1, product_length_cm=1,
            product_height_cm=1, product_width_cm=1)
    for k, v in translations:
        ins(db, "ecom_category_translation", product_category_name=k, product_category_name_english=v)
    return db


def cat_counts(db):
    r = profiling(db).check_product_categories()
    return affected(r), r


def test_category_null_unmatched_and_valid():
    counts, r = cat_counts(categories_db(["a", "a", None, "zz", "zz", "zz3"], [("a", "A")]))
    assert counts == {"ECOM-DQ-CAT-NULL": 1, "ECOM-DQ-CAT-UNMATCHED": 3, "ECOM-DQ-CAT-TRANSLATION": 0}


def test_all_valid_categories_pass():
    counts, r = cat_counts(categories_db(["a", "b"], [("a", "A"), ("b", "B")]))
    assert set(counts.values()) == {0} and r.status == "ok"


def test_duplicate_translation_keys_are_counted_once_and_do_not_inflate_unmatched():
    counts, r = cat_counts(categories_db(["a", "a"], [("a", "A"), ("a", "A2")]))
    assert counts["ECOM-DQ-CAT-UNMATCHED"] == 0                                       # a duplicated key still matches
    covered = next(e for e in r.to_dict()["evidence"] if e["type"] == "covered_elsewhere")
    assert covered["rule_id"] == "ECOM-UQ-CATEGORY_TRANSLATION" and covered["duplicate_groups"] == 1


def test_all_categories_missing():
    counts, r = cat_counts(categories_db([None, None, None], []))
    assert counts["ECOM-DQ-CAT-NULL"] == 3 and counts["ECOM-DQ-CAT-UNMATCHED"] == 0 and r.status == "warning"


def test_empty_data_passes_with_no_ratio():
    r = profiling(full_schema()).summarize_data_quality()
    assert r.status == "ok" and set(affected(r).values()) == {0}
    assert all(e["affected_ratio"] is None for e in r.to_dict()["evidence"] if e["type"] == "business_rule")


def test_live_counts_are_calculated_not_hard_coded():
    a = affected(profiling(categories_db([None] * 610 + ["zz"] * 13, [("a", "A")])).check_product_categories())
    b = affected(profiling(categories_db([None] * 7 + ["zz"] * 2, [("a", "A")])).check_product_categories())
    assert (a["ECOM-DQ-CAT-NULL"], a["ECOM-DQ-CAT-UNMATCHED"]) == (610, 13) and (b["ECOM-DQ-CAT-NULL"], b["ECOM-DQ-CAT-UNMATCHED"]) == (7, 2)
    assert "610" not in json.dumps([r.definition() for r in pf.RULES]) and "13" not in "".join(r.sql for r in pf.RULES if "CAT" in r.id)


# ------------------------------------------------------------------------------------------- relationships and distinctions
def test_null_reference_is_not_an_unmatched_reference():
    db = full_schema()
    ins(db, "ecom_customers", customer_id="c1", customer_zip_code_prefix=None, customer_city="x", customer_state="SP")
    ins(db, "ecom_customers", customer_id="c2", customer_zip_code_prefix="zz", customer_city="x", customer_state="SP")
    ins(db, "ecom_geolocation", geolocation_zip_code_prefix="aa", geolocation_lat=-20.0, geolocation_lng=-40.0, geolocation_state="SP")
    a = affected(profiling(db).check_geolocation_consistency())
    assert a["ECOM-DQ-GEO-CUST-ZIP"] == 1                                              # only the non-NULL unmatched prefix
    assert affected(profiling(db).check_entity_completeness())["ECOM-DQ-CUST-LOC"] == 1


def test_orphan_payment_does_not_create_a_payment_mismatch_or_a_missing_payment():
    db = full_schema()
    ins(db, "ecom_order_payments", order_id="nobody", payment_sequential=1, payment_value=5)
    a = affected(profiling(db).check_order_payment_consistency())
    assert a["ECOM-DQ-PAY-MISMATCH"] == 0 and a["ECOM-DQ-PAY-MISSING"] == 0


def test_payment_rounding_inside_the_tolerance_is_not_a_finding():
    db = full_schema()
    ins(db, "ecom_orders", order_id="o", order_status="delivered")
    ins(db, "ecom_order_items", order_id="o", order_item_id=1, price=10.0, freight_value=0.0)
    ins(db, "ecom_order_payments", order_id="o", payment_sequential=1, payment_value=10.0 + pf.PAYMENT_TOLERANCE)
    assert affected(profiling(db).check_order_payment_consistency())["ECOM-DQ-PAY-MISMATCH"] == 0
    ins(db, "ecom_order_payments", order_id="o", payment_sequential=2, payment_value=0.5)
    assert affected(profiling(db).check_order_payment_consistency())["ECOM-DQ-PAY-MISMATCH"] == 1


# -------------------------------------------------------------------------------- timestamps, distribution, trend
def test_month_edges_cover_the_range_and_truncate():
    from datetime import datetime
    edges, truncated = pf.month_edges(datetime(2020, 1, 15), datetime(2020, 3, 2))
    assert edges == ["2020-01-01T00:00:00", "2020-02-01T00:00:00", "2020-03-01T00:00:00", "2020-04-01T00:00:00"] and not truncated
    edges, truncated = pf.month_edges(datetime(2000, 1, 1), datetime(2020, 1, 1))
    assert truncated and len(edges) == pf.MAX_DISTRIBUTION_BUCKETS + 1
    assert pf.month_edges(None, None) == ([], False)


def test_timestamp_distribution_is_counts_per_month():
    db = full_schema()
    for day in ("2020-01-02", "2020-01-20", "2020-03-05"):
        ins(db, "ecom_orders", order_id=day, order_status="delivered", order_purchase_timestamp=day + "T00:00:00")
    r = profiling(db).check_timestamp_anomalies()
    dist = next(e for e in r.to_dict()["evidence"] if e["type"] == "timestamp_distribution")
    assert [(b["from"], b["count"]) for b in dist["buckets"]] == [("2020-01-01", 2), ("2020-02-01", 0), ("2020-03-01", 1)]
    assert dist["total"] == 3 and not dist["truncated"]


def test_timestamp_distribution_is_empty_for_an_empty_table():
    dist = next(e for e in profiling(full_schema()).check_timestamp_anomalies().to_dict()["evidence"] if e["type"] == "timestamp_distribution")
    assert dist["buckets"] == []


def test_trend_comparison_is_deterministic_and_flags_a_changed_ruleset():
    s = profiling()
    first = s.summarize_data_quality().to_dict()
    db = dirty_db()
    db.execute("delete from ecom_order_reviews where review_score = 6")
    db.execute("insert into ecom_products(product_id) values('x1')")
    second = profiling(db).summarize_data_quality().to_dict()
    delta = pf.compare_summaries(first, second)
    assert delta == pf.compare_summaries(first, second) and delta["same_ruleset"] is True
    assert "ECOM-DQ-REV-SCORE" in delta["better"] and "ECOM-DQ-CAT-NULL" in delta["worse"]
    changed = json.loads(json.dumps(second))
    changed["observed_value"]["ruleset_digest"] = "sha256:other"
    assert pf.compare_summaries(first, changed)["same_ruleset"] is False


# ---------------------------------------------------------------------------------------------- privacy and safety
def test_results_contain_no_identifier_text_coordinate_or_credential():
    s = profiling()
    results = [s.check_product_categories(), s.check_order_payment_consistency(), s.check_entity_completeness(),
               s.check_geolocation_consistency(), s.check_timestamp_anomalies(), s.summarize_data_quality()]
    blob = json.dumps([r.to_dict() for r in results])
    for secret in SECRETS + ["-23.5", "-46.6"]:
        assert secret not in blob, secret
    for r in results:
        assert all(a.startswith("table:") for a in r.to_dict()["affected_records"])


def test_a_missing_column_is_not_assessed_and_never_a_pass():
    db = full_schema(drop=("ecom_order_reviews", "review_score"))
    r = profiling(db).check_order_payment_consistency()
    ev = {e["rule_id"]: e for e in r.to_dict()["evidence"] if e["type"] == "business_rule"}
    assert ev["ECOM-DQ-REV-SCORE"]["status"] == "error" and ev["ECOM-DQ-REV-SCORE"]["affected_count"] is None
    assert "ECOM-DQ-REV-SCORE" in r.to_dict()["observed_value"]["rules_not_assessed"] and r.status != "ok"
    assert any("INCOMPLETE" in n for n in r.notes)


def test_database_errors_are_sanitised_per_rule():
    r = profiling(fail_on="[review_score]").check_order_payment_consistency().to_dict()
    ev = {e["rule_id"]: e for e in r["evidence"] if e["type"] == "business_rule"}
    assert ev["ECOM-DQ-REV-SCORE"]["status"] == "error" and ev["ECOM-DQ-REV-SCORE"]["error_type"] == "OperationalError"
    assert "SECRET-HOST" not in json.dumps(r) and "hunter2" not in json.dumps(r)
    assert ev["ECOM-DQ-ORD-STATUS"]["status"] == "failed"                              # the other rules still ran


def test_guard_refusal_stops_every_profiling_tool_with_no_query():
    bad = {"database_name": "dataops_sim", "effective_login": "x\\admin", "original_login": "x\\admin", "machine_name": "x"}
    record: list = []
    s = EcommerceProfilingService(connect=sqlite_connect(dirty_db(), record=record, identity=bad))
    for tool in pf.PROPOSED_TOOLS:
        r = getattr(s, tool)()
        assert r.status == "error" and r.error_code == dx.ECOM_GUARD_REFUSED
    assert all(not any("ecom_" in q for q in raw.executed) for raw in record)          # no data statement was ever sent


def test_the_profiling_service_cannot_run_a_statement_the_guard_does_not_allow(monkeypatch):
    import dataclasses
    evil = dataclasses.replace(pf.RULES[0], sql="SELECT COUNT_BIG(*) FROM dbo.[ecom_products] WHERE 1 = 1; DROP TABLE dbo.[ecom_products]")
    monkeypatch.setattr(pf, "rules_for", lambda g: (evil,))
    db = dirty_db()
    r = profiling(db).summarize_data_quality()
    assert r.status == "error" and r.error_code == dx.ECOM_GUARD_REFUSED               # the real statement guard refused it
    assert db.execute("select count(*) from ecom_products").fetchone()[0] == 6         # and the table is intact


def test_time_budget_exhaustion_is_an_incomplete_result_not_a_verdict():
    r = profiling(budget=5, cost=1.0).summarize_data_quality()
    assert r.status == "error" and r.error_code == dx.ECOM_TIMEOUT


def test_results_are_deterministic():
    a, b = profiling().summarize_data_quality().to_dict(), profiling().summarize_data_quality().to_dict()
    assert a == b


def test_profiling_tools_are_not_in_the_governed_tool_set():
    from app.assistant_gov import invocation_auth as ia
    assert not set(pf.PROPOSED_TOOLS) & set(ia.ECOMMERCE_TOOLS)
    assert not set(pf.PROPOSED_TOOLS) & set(dx.CHECK_NAMES + (dx.ALL_NAME,))
