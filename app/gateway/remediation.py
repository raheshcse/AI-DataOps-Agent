"""Deterministic remediation planner: a validated diagnostic finding becomes a typed ``apply_database_update`` proposal.

This is the only thing that turns a finding into a proposal, and it is plain code:

* A finding has a CLOSED shape (``extra="forbid"``): a finding type, a ``target_id``, one exact record key, one field, the value
  observed now and the value expected. It has no SQL, database name, table name, column list, filter or risk field.
* ``target_id`` is not a database name. It names an entry of the server-side write allow-list (``WRITE_TARGET_ALLOWLIST``, the
  owner-controlled configuration), as ``<environment_id>/<table>``. The database, schema, table, key column and the permitted
  fields all come from that entry, never from the finding, never from a model.
* A correction is accepted only when this module has an explicit rule for the (table, field) pair, the expected value is in the
  rule's domain, and the move from the observed value to the expected value is one of the rule's permitted transitions. No rule,
  no proposal. Nothing is guessed, and unsupported or ambiguous findings are refused with a closed code.
* The cited evidence must exist in the stored investigation report. The Gateway's evidence policy then checks it again.

The planner never executes, approves, or contacts a database. It returns a ``ProposedAction`` for the Governance Gateway,
which classifies it, resolves the target, asks the compiled VSL gates and (for every database write in this release) requires a
human approval. A proposal against a target that is not on the allow-list is not planned here: it is refused before the Gateway.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal, Mapping, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints, ValidationError

import app.recovery  # noqa: F401  (import order: app.operations.catalogue and app.recovery import each other)
from app.agent.models import InvestigationReport
from app.gateway.contracts import ProposedAction
from app.gateway.environments import EnvironmentRegistry, WriteTarget
from app.operations.catalogue import APPLY_DATABASE_UPDATE, MAX_TEXT, SqlName, key_text

_ID = r"^[A-Za-z0-9_.:-]{1,64}$"
_TARGET_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}/[A-Za-z_][A-Za-z0-9_]{0,127}$")
Scalar = Union[StrictBool, StrictInt, Annotated[str, StringConstraints(strict=True, max_length=MAX_TEXT)], None]
RecordKey = Union[StrictInt, Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]]


class PlanRefused(Exception):
    """No proposal can be made. ``code`` is a closed, value-free reason that is safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class RemediationFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    finding_type: Literal["field_value_mismatch"]
    target_id: str = Field(min_length=3, max_length=200)
    record_key: RecordKey
    field: SqlName
    observed_value: Scalar
    expected_value: Scalar
    incident_id: str = Field(pattern=_ID)
    investigation_id: str = Field(pattern=_ID)
    evidence_refs: list[str] = Field(min_length=1, max_length=20)


@dataclass(frozen=True)
class FieldRule:
    """What a correction of one (table, field) may be. Defined in code, reviewed like code."""
    domain: frozenset[str]
    transitions: frozenset[tuple[str, str]]
    description: str
    kind: str = "enum"             # "enum": domain + transitions;  "evidence_decimal": a money value that the cited evidence proves


# The first remediation: the simulator's order status. The domain is the schema CHECK constraint (``app/db/schema.py``
# ORDER_STATUSES); the transitions are the forward order lifecycle plus cancellation. Every other table and field has no rule.
RULES: Mapping[tuple[str, str], FieldRule] = {
    ("orders", "status"): FieldRule(
        domain=frozenset({"placed", "paid", "shipped", "cancelled"}),
        transitions=frozenset({("placed", "paid"), ("paid", "shipped"), ("placed", "cancelled"), ("paid", "cancelled")}),
        description="order status moves forward along the order lifecycle or is cancelled"),
    # The order total must equal the sum of its line items (rule ``order_total_matches_line_items``). There is no free numeric
    # editing: both values are money strings that the cited diagnostic evidence itself contains for this exact order.
    ("orders", "total_amount"): FieldRule(
        domain=frozenset(), transitions=frozenset(), kind="evidence_decimal",
        description="order total is set to the sum of its line items, as the data-quality diagnostic reported"),
}
TOTALS_RULE = "order_total_matches_line_items"
QUALITY_TOOL = "diagnose_data_quality"
_MONEY = re.compile(r"^\d{1,10}\.\d{2}$")


def _money(value: Any) -> Decimal | None:
    if not isinstance(value, str) or not _MONEY.match(value):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _total_rows(item: Any) -> list[Mapping[str, Any]]:
    """The complete mismatch rows of one data-quality evidence item, or [] when the item is bounded, truncated or malformed. A
    digest is a bounded view, so anything that was cut ("…N more", rows_truncated) is refused rather than guessed."""
    if getattr(item, "tool", "") != QUALITY_TOOL or getattr(item, "truncated", True):
        return []
    entries = (getattr(item, "digest", None) or {}).get("evidence") or []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("rule_name") != TOTALS_RULE or entry.get("outcome") != "fail":
            continue
        rows = entry.get("rows")
        if entry.get("rows_truncated") or not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            return []
        total = entry.get("rows_total")
        if not isinstance(total, int) or total != len(rows):
            return []
        return rows
    return []


def _consistent(row: Mapping[str, Any]) -> tuple[Decimal, Decimal] | None:
    """(total, items_total) when both are exact money text and the row's own ``difference`` equals total - items."""
    total, items = _money(row.get("total_amount")), _money(row.get("items_total"))
    try:
        diff = Decimal(str(row.get("difference")))
    except InvalidOperation:
        return None
    return (total, items) if total is not None and items is not None and diff == total - items else None


def _supported_by_evidence(finding: "RemediationFinding", report: InvestigationReport) -> bool:
    cited = set(finding.evidence_refs)
    for item in report.evidence:
        if item.evidence_id not in cited:
            continue
        for row in _total_rows(item):
            if (_consistent(row) and str(row.get("order_id")) == str(finding.record_key)
                    and row.get("total_amount") == finding.observed_value and row.get("items_total") == finding.expected_value):
                return True
    return False


def findings_from_report(report: InvestigationReport, registry: EnvironmentRegistry, *, incident_id: str) -> list[dict[str, Any]]:
    """Deterministic: one structured finding per fully-reported order-total mismatch, for the one allow-listed ``orders`` target
    that permits ``total_amount``. Nothing is invented: an absent, truncated or ambiguous report yields no findings."""
    targets = [tid for tid, t in target_ids(registry).items() if t.table == "orders" and "total_amount" in t.fields]
    if len(targets) != 1:
        return []
    out: list[dict[str, Any]] = []
    for item in report.evidence:
        for row in _total_rows(item):
            pair = _consistent(row)
            if pair is None or not pair[1] < pair[0] or row.get("order_id") is None:
                continue
            out.append({"finding_type": "field_value_mismatch", "target_id": targets[0], "record_key": str(row["order_id"]),
                        "field": "total_amount", "observed_value": row["total_amount"], "expected_value": row["items_total"],
                        "incident_id": incident_id, "investigation_id": report_investigation_id(report),
                        "evidence_refs": [item.evidence_id]})
    return out


def report_investigation_id(report: InvestigationReport) -> str:
    return report.investigation_id


def target_ids(registry: EnvironmentRegistry) -> dict[str, WriteTarget]:
    """``<environment_id>/<table>`` -> allow-list entry. An id that two entries share is ambiguous and is left out."""
    seen: dict[str, list[WriteTarget]] = {}
    for t in registry.write_targets:
        seen.setdefault(f"{t.environment_id}/{t.table}", []).append(t)
    return {k: v[0] for k, v in seen.items() if len(v) == 1}


def _kind(value: Any) -> str:
    return "none" if value is None else "bool" if isinstance(value, bool) else "int" if isinstance(value, int) else "text"


def parse_finding(raw: Mapping[str, Any]) -> RemediationFinding:
    try:
        return RemediationFinding.model_validate(dict(raw))
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) or "?" for e in exc.errors()})
        raise PlanRefused("finding_invalid:" + ",".join(fields)[:120]) from exc


def plan_remediation(finding: RemediationFinding, *, registry: EnvironmentRegistry, report: InvestigationReport) -> ProposedAction:
    if not _TARGET_ID.match(finding.target_id):
        raise PlanRefused("target_id_invalid")
    target = target_ids(registry).get(finding.target_id)
    if target is None:
        raise PlanRefused("target_not_configured")              # unknown, ambiguous or never approved (D12): no proposal
    if finding.field == target.key_column or finding.field not in target.fields:
        raise PlanRefused("field_not_permitted")
    rule = RULES.get((target.table, finding.field))
    if rule is None:
        raise PlanRefused("no_remediation_rule")
    observed, expected = finding.observed_value, finding.expected_value
    if _kind(observed) != "text" or _kind(expected) != "text":
        raise PlanRefused("value_type_unsupported")
    if observed == expected:
        raise PlanRefused("nothing_to_correct")
    if rule.kind == "evidence_decimal":
        old, new = _money(observed), _money(expected)
        if old is None or new is None:
            raise PlanRefused("value_type_unsupported")
        if not Decimal("0") <= new < old:
            raise PlanRefused("transition_not_permitted")        # a correction only ever lowers an inflated total
        if report.investigation_id != finding.investigation_id or not _supported_by_evidence(finding, report):
            raise PlanRefused("evidence_does_not_support_values")
    else:
        if expected not in rule.domain:
            raise PlanRefused("expected_value_outside_domain")
        if (observed, expected) not in rule.transitions:
            raise PlanRefused("transition_not_permitted")       # includes an observed value outside the domain
    known = {e.evidence_id for e in report.evidence}
    if report.investigation_id != finding.investigation_id or not known or not set(finding.evidence_refs) <= known:
        raise PlanRefused("evidence_not_in_report")
    key = finding.record_key
    params = {"environment_id": target.environment_id, "database": target.database, "db_schema": target.schema,
              "table": target.table, "key_column": target.key_column, "key_values": [key],
              "new_values": {finding.field: expected}, "expected_before": {key_text(key): {finding.field: observed}}}
    return ProposedAction(action_type=APPLY_DATABASE_UPDATE, parameters=params, incident_id=finding.incident_id,
                          investigation_id=finding.investigation_id, evidence_refs=list(dict.fromkeys(finding.evidence_refs)),
                          reason=f"Correct {target.table}.{finding.field} for one record: {rule.description}"[:500])


def describe(action: ProposedAction) -> dict[str, Any]:
    """What an approver (or the assistant) is shown: the exact records, columns and values, and nothing executable."""
    p = action.parameters
    fields = sorted(p["new_values"])
    return {"action": action.action_type, "environment": p["environment_id"],
            "target": f"{p['database']}.{p['db_schema']}.{p['table']}", "key_column": p["key_column"],
            "changes": [{"key": key_text(k), "field": f, "current": p["expected_before"][key_text(k)][f], "proposed": p["new_values"][f]}
                        for k in p["key_values"] for f in fields],
            "evidence": list(action.evidence_refs), "approval": "human approval is required before anything is written"}
