"""The database-update action catalogue (Phase 7 milestone 7.4). Separate from the recovery catalogue on purpose.

``app.recovery.actions.ACTIONS`` (``rerun_pipeline``, ``remove_injected_condition``) is the existing recovery path and is
NOT broadened (D14). Database updates are a different kind of operation (``database_update``) that only the Governance
Gateway proposes and only a digest-v2 approval can authorise. The recovery workflow never sees this catalogue.

``apply_database_update`` is a typed, single-table, keyed UPDATE of a bounded set of permitted fields. It carries the
values the caller expects the rows to hold before the change (``expected_before``, DATA-002), so the update can be applied
with an expected-before predicate and verified afterwards. There is no SQL text, statement, connection, credential, risk
class, environment class, approval or identity field: the schema rejects any field it does not name (Phase 6 document 5
§5). Insert, delete, DDL, permission changes and batch reprocessing do not exist as actions (D23, INV-006).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints, ValidationError, model_validator

from app.recovery.actions import ActionRejected, ValidatedAction
from app.recovery.auth import approve_permission

KIND = "database_update"
APPLY_DATABASE_UPDATE = "apply_database_update"
MAX_SCHEMA_KEYS = 100       # schema bound only; the risk classifier makes anything above the D21 hard cap (25) CRITICAL
MAX_FIELDS = 10
MAX_TEXT = 200

SqlName = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")]
Ident = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
KeyText = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_.:-]{1,64}$")]
Text = Annotated[str, StringConstraints(strict=True, max_length=MAX_TEXT)]
# No floats anywhere: digest v2 refuses them (Phase 6 document 3), and an approved value must compare exactly.
Value = Union[StrictBool, StrictInt, Text, None]
KeyValue = Union[StrictInt, KeyText]


class ApplyDatabaseUpdateParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    environment_id: Ident
    database: SqlName
    db_schema: SqlName
    table: SqlName
    key_column: SqlName
    key_values: list[KeyValue] = Field(min_length=1, max_length=MAX_SCHEMA_KEYS)
    new_values: dict[SqlName, Value] = Field(min_length=1, max_length=MAX_FIELDS)
    # key (as text) -> field -> the value the caller expects the row to hold now. Must cover every key and exactly the
    # fields being changed.
    expected_before: dict[KeyText, dict[SqlName, Value]]

    @model_validator(mode="after")
    def _consistent(self) -> "ApplyDatabaseUpdateParams":
        if len({type(k) for k in self.key_values}) != 1:
            raise ValueError("key_values must all be integers or all be text")
        keys = [key_text(k) for k in self.key_values]
        if len(set(keys)) != len(keys):
            raise ValueError("key_values must be unique")
        if set(self.expected_before) != set(keys):
            raise ValueError("expected_before must name exactly the key_values")
        fields = set(self.new_values)
        if any(set(row) != fields for row in self.expected_before.values()):
            raise ValueError("expected_before must give exactly the fields in new_values for every key")
        return self


def key_text(value: Any) -> str:
    """The text form of a key, used for expected_before and the simulated target. bool is not a key type."""
    return str(value)


def target_string(params: ApplyDatabaseUpdateParams | dict[str, Any]) -> str:
    p = params if isinstance(params, dict) else params.model_dump()
    return f"table:{p['environment_id']}/{p['database']}.{p['db_schema']}.{p['table']}"


@dataclass(frozen=True)
class DatabaseUpdateSpec:
    action_type: str
    kind: str
    params_model: type[BaseModel]
    description: str
    expected_effect: str

    @property
    def permission(self) -> str:
        return approve_permission(self.action_type)  # recovery:approve:apply_database_update -> recovery_admin only (D17)


DATABASE_UPDATE_ACTIONS: dict[str, DatabaseUpdateSpec] = {
    APPLY_DATABASE_UPDATE: DatabaseUpdateSpec(
        APPLY_DATABASE_UPDATE, KIND, ApplyDatabaseUpdateParams,
        "Update the permitted fields of an exact set of keyed rows in one allow-listed non-production table.",
        "Every keyed row holds the approved new values in the permitted fields; no other column or row changes."),
}


def validate_database_update(action_type: object, parameters: object) -> ValidatedAction:
    """Default deny, same contract as ``app.recovery.actions.validate_action``: unknown action, non-object parameters and
    extra, missing or invalid fields are all rejected with a message that names fields only, never values."""
    if not isinstance(action_type, str) or action_type not in DATABASE_UPDATE_ACTIONS:
        raise ActionRejected("unknown or non-allowlisted action type")
    if not isinstance(parameters, dict):
        raise ActionRejected("parameters must be an object")
    spec = DATABASE_UPDATE_ACTIONS[action_type]
    try:
        model = spec.params_model.model_validate(parameters)
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) or "?" for e in exc.errors()})
        raise ActionRejected("invalid parameters: " + ", ".join(fields[:10])) from None
    dumped = model.model_dump()
    # "high" is the v1 display label only. The governing class (MODERATE/HIGH/...) is computed by the Gateway's classifier
    # and bound into the digest-v2 binding; it is never taken from this object.
    return ValidatedAction(action_type, dumped, target_string(dumped), "high", spec.expected_effect)
