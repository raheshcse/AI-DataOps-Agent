"""Phase 8.0: a provider-independent authenticated-principal abstraction.

What this is: the shape every part of the assistant uses to talk about WHO is acting. It carries a stable subject, a principal kind,
the roles and the permissions derived from them, an optional resource scope and an optional session. It can only be narrowed, never widened.

What this is NOT: an identity provider. No provider is selected or configured here (that needs an owner decision and credentials).
Today's local-development tokens are shared credentials, so they are classified ``shared_credential``: never a human, never
individually attributable. Per-user memory and Class B autonomy are therefore disabled until a real provider supplies ``human``
principals (``individual_identity_available`` is False). Nothing here invents a user, a claim or a permission.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import FrozenSet, Iterable

from app.api.v1.permissions import api_permissions
from app.recovery.approval_integrity import has_reserved_prefix
from app.recovery.auth import Identity

HUMAN, SERVICE, SHARED = "human", "service", "shared_credential"
KINDS = (HUMAN, SERVICE, SHARED)
_SESSION_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")

# Set True only when an owner-approved identity provider is integrated and verified. It is a reviewed constant, not a setting, so
# no environment variable or token can turn on per-user behaviour.
IDENTITY_PROVIDER_VERIFIED = False


class IdentityError(ValueError):
    """An identity or scope request that would widen authority, or is malformed. Always a refusal."""


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    subject: str
    kind: str
    roles: FrozenSet[str]
    permissions: FrozenSet[str]
    resource_scope: FrozenSet[str] = frozenset()        # empty = no resource restriction beyond the permissions; otherwise exact ids only
    session_id: str | None = None
    _origin: str = field(default="local_static_token", repr=False)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise IdentityError("unknown principal kind")
        if not self.subject or has_reserved_prefix(self.subject) and self.kind == HUMAN:
            raise IdentityError("a human principal cannot use a reserved service prefix")
        if self.session_id is not None and not _SESSION_RE.match(self.session_id):
            raise IdentityError("invalid session id")

    # ---- what the principal is allowed to be treated as
    @property
    def individually_attributable(self) -> bool:
        """True only for a verified individual. A shared token never is, whatever its subject string looks like."""
        return self.kind == HUMAN and IDENTITY_PROVIDER_VERIFIED

    @property
    def allows_per_user_memory(self) -> bool:
        return self.individually_attributable

    @property
    def allows_class_b_autonomy(self) -> bool:
        return self.individually_attributable            # and Class B is separately disabled by the registry until policies exist

    def holds(self, permission: str) -> bool:
        return permission in self.permissions

    def in_scope(self, resource_id: str) -> bool:
        return not self.resource_scope or resource_id in self.resource_scope

    # ---- narrowing only
    def narrowed(self, *, permissions: Iterable[str] | None = None, resource_scope: Iterable[str] | None = None) -> "AuthenticatedPrincipal":
        new_perms = self.permissions if permissions is None else frozenset(permissions)
        if not new_perms <= self.permissions:
            raise IdentityError("a principal cannot gain permissions")
        new_scope = self.resource_scope
        if resource_scope is not None:
            req = frozenset(resource_scope)
            if self.resource_scope and not req <= self.resource_scope:
                raise IdentityError("a principal cannot widen its resource scope")
            new_scope = req
        return replace(self, permissions=new_perms, resource_scope=new_scope)

    def with_session(self, session_id: str) -> "AuthenticatedPrincipal":
        return replace(self, session_id=session_id)

    def owns_session(self, session_owner_subject: str, session_id: str | None) -> bool:
        """Session ownership: same subject AND same kind-compatible session. A shared credential owns only its own session id."""
        return bool(session_id) and session_id == self.session_id and session_owner_subject == self.subject

    def reference(self) -> str:
        import hashlib
        return hashlib.sha256(self.subject.encode("utf-8")).hexdigest()[:16]


def principal_from_identity(identity: Identity, *, kind: str | None = None, session_id: str | None = None,
                            resource_scope: Iterable[str] = ()) -> AuthenticatedPrincipal:
    """Build a principal from an authenticated ``Identity``. ``kind`` defaults to ``shared_credential`` (the conservative choice):
    only an integration that VERIFIED an individual may pass ``human``. Permissions come from the roles, nothing else."""
    k = kind or (SERVICE if has_reserved_prefix(identity.subject) else SHARED)
    return AuthenticatedPrincipal(identity.subject, k, frozenset(identity.roles), frozenset(api_permissions(identity.roles)),
                                  frozenset(resource_scope), session_id)


def assert_no_escalation(requested_role_permissions: Iterable[str], principal: AuthenticatedPrincipal) -> None:
    """Raise unless every requested permission is already held. Used wherever a different identity could be substituted."""
    if not frozenset(requested_role_permissions) <= principal.permissions:
        raise IdentityError("requested identity holds permissions the principal does not")
