"""Phase 9.6: the PROPOSED Ecommerce capability registrations and the digest they would produce. A proposal, not a change.

Importing this module changes nothing: ``registry.CAPABILITIES``, ``APPROVED_REGISTRY_DIGEST``, ``REVIEWED_EXCEPTIONS``, the
event-code gate and the assistant's permissions are untouched, and a test proves it. The production registry only changes by a
reviewed edit of ``registry.py`` that the owner approves, together with a new pin. ``python -m app.assistant_gov.registry_proposal``
prints the exact proposal for that review.

The approved permission model (Phase 9.2): every capability needs ``investigation:run`` at the route, with the exact
``investigation_runner`` role enforced by the API route; ``database:read`` is not added to anything; there is no new role.
The metadata is the same as the test-only fixture the Phase 9.3 tests use, minus its invented arguments: the closed service
takes no arguments (``TOOL_ARGUMENTS`` is empty for all eight tools).
"""

from __future__ import annotations

import json
from typing import Any

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg


def _capability(tool: str) -> reg.Capability:
    return reg.Capability(
        id=ia.capability_for_tool(tool), name=f"Ecommerce diagnostic: {tool}",
        description=f"Counts-only, read-only Ecommerce diagnostic '{tool}', run by the isolated diagnostics service as dq_reader.",
        cls=reg.AutonomyClass.A, method="GET", path=ia.ROUTE_PREFIX + tool, permission="investigation:run", args=(),
        query_args=(), output_kind="object", max_result_bytes=65_536, max_result_items=200, timeout_seconds=75.0, max_concurrent=1,
        max_per_minute=6, side_effect="none", reversible=True, idempotent=True, target_scope="service_identity",
        data_sensitivity="metadata", redaction="standard", audit="outbox", llm_permitted=True, human_approval_required=False,
        token_role="investigation")


PROPOSED_CAPABILITIES: tuple[reg.Capability, ...] = tuple(_capability(t) for t in ia.ECOMMERCE_TOOLS)
assert len({c.id for c in PROPOSED_CAPABILITIES}) == len(ia.ECOMMERCE_TOOLS) == 8


def proposed_digest() -> str:
    """The registry digest if the eight capabilities were added (the value a re-pin would carry)."""
    return reg.digest(reg.CAPABILITIES + PROPOSED_CAPABILITIES)


def proposal_report() -> dict[str, Any]:
    """Everything the owner needs to review, as plain data."""
    from app.assistant_gov.service import REVIEWED_EXCEPTIONS

    return {
        "registry_version": reg.REGISTRY_VERSION,
        "current_pinned_digest": reg.APPROVED_REGISTRY_DIGEST,
        "current_computed_digest": reg.digest(),
        "proposed_digest": proposed_digest(),
        "capabilities_added": [c.id for c in PROPOSED_CAPABILITIES],
        "all_class_a_by_derivation": all(reg.classification_ok(c) and reg.derived_class(c) is reg.AutonomyClass.A for c in PROPOSED_CAPABILITIES),
        "permission": sorted({c.permission for c in PROPOSED_CAPABILITIES}),
        "database_read_added": any(c.permission == "database:read" for c in PROPOSED_CAPABILITIES),
        "reviewed_exceptions_now": sorted(REVIEWED_EXCEPTIONS),
        "reviewed_exceptions_change_required": False,
        "reviewed_exceptions_note": ("Not required while side_effect is 'none' (the run record is written by the backend, not by the "
                                     "capability). If the owner decides the run record must be declared a state effect, the eight ids "
                                     "must be added to REVIEWED_EXCEPTIONS and classification re-derived."),
        "owner_decisions_required": [
            "Approve adding the eight capabilities to registry.CAPABILITIES.",
            "Re-pin APPROVED_REGISTRY_DIGEST to the proposed digest (or the digest of the final reviewed metadata).",
            "Decide whether the diagnostic run record counts as a state effect (REVIEWED_EXCEPTIONS).",
            "Separately ratify EV-A01..EV-A06; until then assistant admission stays denied and nothing executes.",
        ],
        "stays_unchanged": ["Class B disabled", "Class D prohibited", "no operation:propose", "no approval:decide", "no governance_authority"],
    }


if __name__ == "__main__":  # pragma: no cover - owner review aid
    print(json.dumps(proposal_report(), indent=2, sort_keys=True))
