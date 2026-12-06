"""The fourteen operation states and twenty-seven permitted transitions (Phase 5 document 7, preserved by Phase 6
document 4 §6). No other transition exists (INV-023). The same table is seeded into the database by migration 2 and a
trigger enforces it there too; a test proves the two agree.
"""

from __future__ import annotations

PROPOSED, VALIDATING, AUTHORISED, PENDING_APPROVAL, APPROVED = (
    "PROPOSED", "VALIDATING", "AUTHORISED", "PENDING_APPROVAL", "APPROVED")
REJECTED, BLOCKED, EXECUTING, VERIFYING, SUCCEEDED = "REJECTED", "BLOCKED", "EXECUTING", "VERIFYING", "SUCCEEDED"
FAILED, UNCERTAIN, EXPIRED, CANCELLED = "FAILED", "UNCERTAIN", "EXPIRED", "CANCELLED"

STATES: tuple[str, ...] = (PROPOSED, VALIDATING, AUTHORISED, PENDING_APPROVAL, APPROVED, REJECTED, BLOCKED, EXECUTING,
                           VERIFYING, SUCCEEDED, FAILED, UNCERTAIN, EXPIRED, CANCELLED)
TERMINAL_STATES = frozenset({REJECTED, BLOCKED, SUCCEEDED, FAILED, EXPIRED, CANCELLED})
# UNCERTAIN is not terminal, but only a person can leave it (HUM-006). It stays "open" so it blocks duplicates.
OPEN_STATES = frozenset(STATES) - TERMINAL_STATES

# (from, to, governing rule) exactly as Phase 5 document 7 and Phase 6 document 4 TR-01 to TR-27.
TRANSITIONS: tuple[tuple[str, str, str], ...] = (
    (PROPOSED, VALIDATING, "EXEC-001"),
    (PROPOSED, CANCELLED, "LIFE-006"),
    (VALIDATING, AUTHORISED, "RISK-007"),
    (VALIDATING, PENDING_APPROVAL, "RISK-005"),
    (VALIDATING, BLOCKED, "FAIL-001"),
    (VALIDATING, CANCELLED, "LIFE-006"),
    (AUTHORISED, EXECUTING, "EXEC-006"),
    (AUTHORISED, EXPIRED, "EXEC-004"),
    (AUTHORISED, BLOCKED, "INV-010"),
    (AUTHORISED, CANCELLED, "LIFE-006"),
    (PENDING_APPROVAL, APPROVED, "HUM-001"),
    (PENDING_APPROVAL, REJECTED, "HUM-005"),
    (PENDING_APPROVAL, EXPIRED, "EXEC-004"),
    (PENDING_APPROVAL, BLOCKED, "PADM-007"),
    (PENDING_APPROVAL, CANCELLED, "LIFE-006"),
    (APPROVED, EXECUTING, "EXEC-006"),
    (APPROVED, EXPIRED, "EXEC-004"),
    (APPROVED, BLOCKED, "INV-010"),
    (APPROVED, CANCELLED, "LIFE-006"),
    (EXECUTING, VERIFYING, "INV-017"),
    (EXECUTING, FAILED, "DATA-004"),
    (EXECUTING, UNCERTAIN, "INV-016"),
    (VERIFYING, SUCCEEDED, "LIFE-004"),
    (VERIFYING, FAILED, "LIFE-004"),
    (VERIFYING, UNCERTAIN, "ASSUR-004"),
    (UNCERTAIN, FAILED, "HUM-006"),
    (UNCERTAIN, SUCCEEDED, "HUM-006"),
)
_ALLOWED = frozenset((a, b) for a, b, _ in TRANSITIONS)


class InvalidTransition(Exception):
    """A state change outside the permitted table, or out of a terminal state."""

    def __init__(self, from_state: str, to_state: str) -> None:
        super().__init__(f"{from_state} -> {to_state}")
        self.from_state, self.to_state = from_state, to_state


def transition_allowed(from_state: str, to_state: str) -> bool:
    return (from_state, to_state) in _ALLOWED
