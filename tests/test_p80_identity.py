"""Phase 8.0: the provider-independent principal abstraction. No identity provider is selected or faked."""

from __future__ import annotations

import pytest

from app import identity as ident
from app.identity import AuthenticatedPrincipal, IdentityError, principal_from_identity
from app.recovery.auth import Identity


def p(subject="viewer.user", roles=("viewer",), **kw):
    return principal_from_identity(Identity(subject, frozenset(roles)), **kw)


def test_a_static_token_principal_is_a_shared_credential_never_a_human():
    pr = p()
    assert pr.kind == ident.SHARED and not pr.individually_attributable
    assert not pr.allows_per_user_memory and not pr.allows_class_b_autonomy


def test_service_prefix_subjects_are_services_and_cannot_be_humans():
    assert p("service:x").kind == ident.SERVICE
    with pytest.raises(IdentityError):
        AuthenticatedPrincipal("agent:x", ident.HUMAN, frozenset(), frozenset())


def test_even_a_declared_human_is_not_individually_attributable_until_a_provider_is_verified(monkeypatch):
    human = p("jane.doe", kind=ident.HUMAN)
    assert not human.individually_attributable and not human.allows_class_b_autonomy
    monkeypatch.setattr(ident, "IDENTITY_PROVIDER_VERIFIED", True)       # only a reviewed code change does this in production
    assert human.individually_attributable and not p().individually_attributable      # a shared token never qualifies


def test_permissions_come_only_from_roles():
    assert "incident:read" in p().permissions and "approval:decide" not in p().permissions
    assert p("runner", ("investigation_runner",)).permissions == frozenset({"investigation:run"})


def test_narrowing_works_and_widening_is_refused():
    pr = p()
    n = pr.narrowed(permissions={"incident:read"}, resource_scope={"INC-1"})
    assert n.permissions == {"incident:read"} and n.in_scope("INC-1") and not n.in_scope("INC-2")
    with pytest.raises(IdentityError):
        pr.narrowed(permissions={"approval:decide"})
    with pytest.raises(IdentityError):
        n.narrowed(resource_scope={"INC-1", "INC-2"})


def test_no_fallback_to_a_more_privileged_identity():
    viewer, runner = p(), p("runner", ("investigation_runner",))
    with pytest.raises(IdentityError):
        ident.assert_no_escalation(runner.permissions, viewer)
    ident.assert_no_escalation({"incident:read"}, viewer)


def test_session_ownership_is_bound_to_subject_and_session():
    a = p().with_session("sess-abcdef12")
    assert a.owns_session("viewer.user", "sess-abcdef12")
    assert not a.owns_session("someone.else", "sess-abcdef12") and not a.owns_session("viewer.user", "sess-other-1")
    with pytest.raises(IdentityError):
        a.with_session("x")


def test_principal_repr_and_reference_do_not_leak_a_credential():
    pr = p()
    assert "token" not in repr(pr).lower() and len(pr.reference()) == 16


def test_the_assistant_route_derives_permissions_from_the_verified_identity_only(stack):    # noqa: F811
    r = stack.api.post("/assistant/invocations/admit", "reader",
                       json={"capability_id": "pipeline.list", "arguments": {}, "registry_digest": __import__("app.assistant_gov.registry", fromlist=["x"]).APPROVED_REGISTRY_DIGEST})
    assert r.json()["allowed"] is True


from tests.assistant_gov_support import api, ratified, stack  # noqa: E402,F401
