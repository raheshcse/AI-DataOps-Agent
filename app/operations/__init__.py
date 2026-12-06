"""Protected-operation domain (Phase 6 document 4): the closed state model and the operation record's shape.

Persistence lives in ``app.persistence.operations``. The operation record is operational state, not the authoritative
governance ledger (D24).
"""

from app.operations.states import (
    OPEN_STATES,
    STATES,
    TERMINAL_STATES,
    TRANSITIONS,
    InvalidTransition,
    transition_allowed,
)

__all__ = ["InvalidTransition", "OPEN_STATES", "STATES", "TERMINAL_STATES", "TRANSITIONS", "transition_allowed"]
