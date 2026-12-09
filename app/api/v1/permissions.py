"""What each role may do over HTTP.

This is separate from the Phase 7 *approval* permissions (``recovery:approve:<action>``). Those stay inside
``ApprovalService`` and are checked there on every decision. Here, ``approval:decide`` only lets a caller reach the
decision endpoint; it grants no ability to approve anything by itself.

Deliberately NOT exposed over HTTP: governance re-enablement (``governance_authority`` has no API permission) and any
way to clear a suspension.
"""

from __future__ import annotations

from typing import Iterable

READ = frozenset({"incident:read", "investigation:read", "approval:read", "recovery:read", "ticket:read"})
INVESTIGATE = frozenset({"incident:create", "investigation:run"})
OPERATE = frozenset({"recovery:request", "recovery:resume", "ticket:manage"})
DECIDE = frozenset({"approval:decide"})
DATABASE = frozenset({"database:read"})  # read-only multi-database explorer (metadata, counts, paged rows)
LEDGER = frozenset({"ledger:read"})  # read-only VerbaLedger Explorer API; a separate boundary
# Phase 7 milestone 7.2 (OD6-03, owner-approved). Reaching a route is not authority: ApprovalService still checks the
# per-action approval permission and separation of duties for every decision and cancellation.
APPROVAL_LIST = frozenset({"approval:list"})      # the approval queue (values masked unless the caller can decide)
APPROVAL_CANCEL = frozenset({"approval:cancel"})  # withdraw a v2 request or an operation before any execution claim
OPERATION_READ = frozenset({"operation:read"})    # operation records and their status
# Phase 7 milestone 7.4: propose a typed database update through the Governance Gateway (``POST /operations``). Defined
# but held by NO role: Phase 6 assigns it to the ``agent:dataops`` service principal, and to human roles only if OD6-04 is
# approved. Both are owner decisions (OD6-03, OD6-04) not yet taken, so the route answers 403 to every caller until then.
OPERATION_PROPOSE = frozenset({"operation:propose"})

# Least privilege for the platform's DataOps Assistant: the ONLY thing this role may do is start the existing read-only
# investigation agent (``POST /incidents/{id}/investigations``). It holds no read, database, ledger, approval, recovery,
# execution or proposal permission; the assistant reads with a separate viewer token.
INVESTIGATION_RUN = frozenset({"investigation:run"})

API_PERMISSIONS: dict[str, frozenset[str]] = {
    "api_reader": READ | DATABASE | LEDGER | APPROVAL_LIST | OPERATION_READ,
    "viewer": READ | DATABASE | LEDGER | APPROVAL_LIST | OPERATION_READ,
    "investigator": READ | DATABASE | INVESTIGATE | OPERATION_READ,
    "operator": READ | DATABASE | INVESTIGATE | OPERATE | OPERATION_READ,
    "recovery_approver": READ | DATABASE | DECIDE | LEDGER | APPROVAL_LIST | APPROVAL_CANCEL | OPERATION_READ,
    "recovery_admin": READ | DATABASE | DECIDE | LEDGER | APPROVAL_LIST | APPROVAL_CANCEL | OPERATION_READ,
    "investigation_runner": INVESTIGATION_RUN,
    "governance_authority": frozenset(),
}


def api_permissions(roles: Iterable[str]) -> frozenset[str]:
    granted: set[str] = set()
    for role in roles:
        granted |= API_PERMISSIONS.get(role, frozenset())
    return frozenset(granted)
