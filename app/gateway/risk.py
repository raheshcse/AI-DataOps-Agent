"""Risk classifier v2 (``risk-policy-v2``; Gateway stage G2; Phase 5 risk matrix rows M-06 to M-15).

Deterministic and code-only. The inputs are the validated typed parameters, the registry's resolution of the target and the
policy set's limits (D21). The proposer never supplies a class (Phase 6 document 5 §5); model output, confidence and free
text are never inputs. Anything unrecognised is UNKNOWN, never LOW (RISK-003).

| Rule | Condition | Class |
|---|---|---|
| R2U1 | action not in the database-update catalogue, or parameters invalid | UNKNOWN |
| R2C1 | target environment is production or unknown (M-09) | CRITICAL |
| R2C2 | target database is protected: simulator, Ecommerce, system databases (M-10, INV-026) | CRITICAL |
| R2C3 | a key column is among the changed fields (M-08) | CRITICAL |
| R2C4 | more keys than the hard cap, 25 (M-08, D21) | CRITICAL |
| R2C5 | target table, key column or fields not on the write allow-list (M-11) | CRITICAL |
| R2H1 | 6 to 25 exact keys, expected-before supplied (M-07) | HIGH |
| R2M1 | 1 to 5 exact keys, expected-before supplied (M-06) | MODERATE |

LOW is never produced for a database update: there is no autonomous rule in the MVP (D15, D20).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from app.gateway.environments import PRODUCTION, UNKNOWN as ENV_UNKNOWN, Resolution
from app.operations.catalogue import DATABASE_UPDATE_ACTIONS

RISK_POLICY_VERSION = "risk-policy-v2"
LOW, MODERATE, HIGH, CRITICAL, UNKNOWN = "LOW", "MODERATE", "HIGH", "CRITICAL", "UNKNOWN"
APPROVABLE = frozenset({MODERATE, HIGH})
NEVER_APPROVABLE = frozenset({CRITICAL, UNKNOWN})


@dataclass(frozen=True)
class RiskClassification:
    risk_class: str
    rule: str
    version: str = RISK_POLICY_VERSION


def classify_database_update(action_type: object, params: Mapping[str, Any] | None, resolution: Resolution | None, *,
                             moderate_max_keys: int, hard_cap_keys: int) -> RiskClassification:
    if action_type not in DATABASE_UPDATE_ACTIONS or not isinstance(params, Mapping) or resolution is None:
        return RiskClassification(UNKNOWN, "R2U1_unrecognised_operation")
    if resolution.environment_class in (PRODUCTION, ENV_UNKNOWN):
        return RiskClassification(CRITICAL, "R2C1_production_or_unknown_target")
    if resolution.protected_database:
        return RiskClassification(CRITICAL, "R2C2_protected_database")
    if params["key_column"] in params["new_values"]:
        return RiskClassification(CRITICAL, "R2C3_key_column_changed")
    keys = len(params["key_values"])
    if keys > hard_cap_keys:
        return RiskClassification(CRITICAL, "R2C4_above_hard_cap")
    if not resolution.approved:
        return RiskClassification(CRITICAL, "R2C5_target_not_allowlisted")
    if keys > moderate_max_keys:
        return RiskClassification(HIGH, "R2H1_six_to_hard_cap_keys")
    return RiskClassification(MODERATE, "R2M1_exact_keys_with_expected_before")
