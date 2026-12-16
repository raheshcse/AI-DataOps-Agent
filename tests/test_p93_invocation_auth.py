"""Phase 9.3: exact Invocation Authorisation (Ed25519) issued from inside ``AssistantGovernance``.

No Ecommerce capability is registered in the production registry (that is Phase 9.6). These tests therefore use a TEST-ONLY
fixture capability injected by monkeypatching ``registry.get`` in this module; the production registry, its approved digest and the
real ratification state are never altered. Ratification is switched on (``monkeypatch.setenv``) only in tests that need an
admission to exist, and the one test of the REAL unratified gate leaves it unset."""

from __future__ import annotations

import base64
import json
import threading
import time

import pytest

from app.assistant_gov import invocation_auth as ia
from app.assistant_gov import registry as reg
from app.assistant_gov.service import AssistantGovernance, Principal, StoreProbe
from tests.api_support import api, build_api  # noqa: F401
from tests.gateway_support import attach_gateway

TOOL = "check_missing_values"
CID = "ecommerce." + TOOL
PERMS = frozenset({"investigation:run"})
ME = Principal("runner.user", PERMS)


def _cap(**over) -> reg.Capability:
    base = dict(id=CID, name="Ecommerce missing values (test fixture)", description="test only", cls=reg.AutonomyClass.A, method="GET",
                path=ia.ROUTE_PREFIX + TOOL, permission="investigation:run",
                args=(reg.ArgSpec("table", "word", required=False, pattern=r"[a-z_]{1,40}"),
                      reg.ArgSpec("limit", "int", required=False, minimum=1, maximum=10)),
                query_args=("table", "limit"), token_role="investigation")
    base.update(over)
    return reg.Capability(**base)


@pytest.fixture
def fixture_cap(monkeypatch):
    cap = _cap()
    real = reg.get
    monkeypatch.setattr(reg, "get", lambda cid: cap if cid == CID else real(cid))
    return cap


@pytest.fixture
def signer():
    return ia.InvocationSigner.generate()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def world(tmp_path, api, signer, fixture_cap, monkeypatch):
    monkeypatch.setenv("ASSISTANT_EVENT_CODES_RATIFIED", "1")            # TEST-ONLY, isolated; never a production flag
    a = api()
    attach_gateway(a.services, tmp_path / "ops-gw.sqlite3")
    mono, wall = Clock(), Clock()
    gov = AssistantGovernance(a.services.gateway.ledger, StoreProbe(a.services.store), recorder=a.services.recorder,
                              clock=mono, ia_signer=signer, wall_clock=wall)
    return type("W", (), {"gov": gov, "mono": mono, "wall": wall, "signer": signer, "api": a})


def admitted(w, args=None, principal=ME):
    res = w.gov.admit(principal, CID, args if args is not None else {"table": "orders"}, reg.APPROVED_REGISTRY_DIGEST)
    assert res.allowed, res
    return res.decision_id


def test_a_successful_authorisation_binds_every_admitted_fact(world):
    d = admitted(world)
    out = world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"})
    assert out.ok and out.tool == TOOL and out.argument_digest == reg.argument_digest({"table": "orders"})
    keys = ia.load_public_keys([world.signer.public_pem()])
    v = ia.verify_token(out.token, public_keys=keys, boot_ms=0, now=world.wall())
    p = v.payload
    assert (p["decision_id"], p["capability_id"], p["tool"], p["arg_digest"]) == (d, CID, TOOL, reg.argument_digest({"table": "orders"}))
    assert p["registry_digest"] == reg.APPROVED_REGISTRY_DIGEST and p["registry_version"] == reg.REGISTRY_VERSION
    assert p["principal_ref"].startswith("sub-") and "runner.user" not in json.dumps(p)
    assert p["aud"] == ia.AUDIENCE and p["iss"] == ia.ISSUER and p["exp_ms"] - p["iat_ms"] == 30_000 and len(p["jti"]) == 32
    assert not any(k in p for k in ("permissions", "roles", "subject"))


@pytest.mark.parametrize("changed", [{"table": "customers"}, {"table": "orders", "limit": 3}, {}, {"limit": 2}])
def test_changed_extra_or_missing_arguments_are_refused(world, changed):
    d = admitted(world)
    out = world.gov.authorise_dispatch(ME, d, CID, changed)
    assert not out.ok and out.reason == "argument_mismatch" and not out.token


def test_unknown_argument_names_are_refused(world):
    d = admitted(world)
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders", "sql": "x"}).reason == "argument_mismatch"


def test_null_and_omitted_optional_values_are_the_same_argument_set(world):
    d = admitted(world, {"table": "orders"})
    out = world.gov.authorise_dispatch(ME, d, CID, {"table": "orders", "limit": None})
    assert out.ok


def test_a_different_tool_or_capability_is_refused(world):
    d = admitted(world)
    assert world.gov.authorise_dispatch(ME, d, "ecommerce.check_duplicate_keys", {"table": "orders"}).reason == "capability_mismatch"
    assert world.gov.authorise_dispatch(ME, d, "incidents.list", {"table": "orders"}).reason == "capability_mismatch"
    assert world.gov.authorise_dispatch(ME, d, None, {"table": "orders"}).reason == "capability_mismatch"


def test_a_different_principal_is_refused(world):
    d = admitted(world)
    other = Principal("someone.else", PERMS)
    assert world.gov.authorise_dispatch(other, d, CID, {"table": "orders"}).reason == "principal_mismatch"


def test_reduced_permissions_are_refused(world):
    d = admitted(world)
    out = world.gov.authorise_dispatch(Principal("runner.user", frozenset({"database:read"})), d, CID, {"table": "orders"})
    assert out.reason == "permission_not_held"


def test_an_expired_admission_is_refused(world):
    d = admitted(world)
    world.mono.t += 61
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}).reason == "admission_expired"


def test_a_completed_decision_is_refused(world):
    d = admitted(world)
    done = world.gov.complete(ME, d, outcome="completed", result_digest="sha256:" + "a" * 32, result_bytes=10, duration_ms=5)
    assert done.accepted
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}).reason == "decision_completed"


@pytest.mark.parametrize("bad", ["agd-" + "0" * 32, "", None, 7, "x" * 500])
def test_an_unknown_decision_is_refused(world, bad):
    assert world.gov.authorise_dispatch(ME, bad, CID, {"table": "orders"}).reason == "unknown_decision"


def test_registry_digest_drift_is_refused(world, monkeypatch):
    d = admitted(world)
    monkeypatch.setattr(reg, "digest", lambda *a, **k: "sha256:" + "f" * 64)
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}).reason == "registry_drift"


def test_a_sequential_duplicate_dispatch_is_refused(world):
    d = admitted(world)
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}).ok
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}).reason == "already_dispatched"


def test_32_concurrent_duplicate_dispatches_yield_exactly_one_authorisation(world):
    d = admitted(world)
    barrier, results = threading.Barrier(32), []

    def go():
        barrier.wait()
        results.append(world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}))

    threads = [threading.Thread(target=go) for _ in range(32)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == 32 and sum(r.ok for r in results) == 1
    assert {r.reason for r in results if not r.ok} == {"already_dispatched"}


def test_no_signer_means_no_authorisation(world):
    d = admitted(world)
    world.gov._ia_signer = None
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}).reason == "authorisation_not_configured"


def test_a_capability_that_is_not_an_ecommerce_tool_is_never_dispatchable(world, monkeypatch):
    d = admitted(world)
    monkeypatch.setattr(reg, "get", lambda cid: _cap(path="/incidents"))
    assert world.gov.authorise_dispatch(ME, d, CID, {"table": "orders"}).reason == "capability_not_dispatchable"


def test_with_the_REAL_unratified_gate_admission_denies_and_no_authorisation_exists(tmp_path, api, signer, fixture_cap, monkeypatch):
    monkeypatch.delenv("ASSISTANT_EVENT_CODES_RATIFIED", raising=False)            # the real, production state
    a = api()
    attach_gateway(a.services, tmp_path / "ops-gw.sqlite3")
    gov = AssistantGovernance(a.services.gateway.ledger, StoreProbe(a.services.store), recorder=a.services.recorder, ia_signer=signer)
    spy = []
    res = gov.admit(ME, CID, {"table": "orders"}, reg.APPROVED_REGISTRY_DIGEST)
    assert not res.allowed
    out = gov.authorise_dispatch(ME, res.decision_id, CID, {"table": "orders"})
    assert not out.ok and out.reason == "unknown_decision" and not out.token and spy == []


def test_the_production_registry_has_no_ecommerce_capability_and_the_digest_is_unchanged():
    assert not [c for c in reg.CAPABILITIES if c.id.startswith("ecommerce.")]
    assert reg.digest() == reg.APPROVED_REGISTRY_DIGEST == "sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822"


# ---------------------------------------------------------------------------------------------------------- token primitives
def _mint(signer, **over):
    base = dict(decision_id="agd-" + "1" * 32, capability_id=CID, tool=TOOL, arg_digest=reg.argument_digest({"table": "orders"}),
                registry_version=reg.REGISTRY_VERSION, registry_digest=reg.APPROVED_REGISTRY_DIGEST, principal_ref="sub-" + "2" * 16, now=1000.0)
    base.update(over)
    return signer.sign(**base)


def _keys(s):
    return ia.load_public_keys([s.public_pem()])


def test_verify_rejects_tampering_wrong_key_wrong_audience_and_times(signer):
    token, payload = _mint(signer)
    keys = _keys(signer)
    kid, body, sig = token.split(".")
    forged = json.loads(base64.urlsafe_b64decode(body + "=="))
    forged["tool"] = "check_duplicate_keys"
    nb = base64.urlsafe_b64encode(ia.canonical(forged)).rstrip(b"=").decode()
    with pytest.raises(ia.IAError, match="ia_bad_signature"):
        ia.verify_token(f"{kid}.{nb}.{sig}", public_keys=keys, boot_ms=0, now=1000.0)
    other = ia.InvocationSigner.generate()
    with pytest.raises(ia.IAError, match="ia_unknown_key"):
        ia.verify_token(token, public_keys=_keys(other), boot_ms=0, now=1000.0)
    with pytest.raises(ia.IAError, match="ia_expired"):
        ia.verify_token(token, public_keys=keys, boot_ms=0, now=1031.0)
    with pytest.raises(ia.IAError, match="ia_not_yet_valid"):
        ia.verify_token(token, public_keys=keys, boot_ms=0, now=990.0)
    with pytest.raises(ia.IAError, match="ia_predates_boot"):
        ia.verify_token(token, public_keys=keys, boot_ms=1_000_001, now=1000.0)
    for bad in (None, "", "a.b", "a.b.c.d", "x" * 3000):
        with pytest.raises(ia.IAError):
            ia.verify_token(bad, public_keys=keys, boot_ms=0, now=1000.0)


def test_wrong_audience_and_domain_separation(signer):
    keys = _keys(signer)
    body = ia.canonical({**_mint(signer)[1], "aud": "something-else"})
    # signed WITHOUT the domain prefix, as another system's signature over the same bytes would be: must not verify
    raw_sig = signer._key.sign(body)
    tok = f"{signer.key_id}.{base64.urlsafe_b64encode(body).rstrip(b'=').decode()}.{base64.urlsafe_b64encode(raw_sig).rstrip(b'=').decode()}"
    with pytest.raises(ia.IAError, match="ia_bad_signature"):
        ia.verify_token(tok, public_keys=keys, boot_ms=0, now=1000.0)
    good_sig = signer._key.sign(ia.DOMAIN + body)
    tok2 = f"{signer.key_id}.{base64.urlsafe_b64encode(body).rstrip(b'=').decode()}.{base64.urlsafe_b64encode(good_sig).rstrip(b'=').decode()}"
    with pytest.raises(ia.IAError, match="ia_wrong_audience"):
        ia.verify_token(tok2, public_keys=keys, boot_ms=0, now=1000.0)


def test_lifetime_is_capped_at_60_seconds(signer):
    for ttl in (0, -1, 61, True, 1.5):
        with pytest.raises(ia.IAError, match="ia_lifetime_invalid"):
            signer.sign(**{**dict(decision_id="agd-" + "1" * 32, capability_id=CID, tool=TOOL, arg_digest="sha256:" + "a" * 32,
                                  registry_version="v", registry_digest="sha256:" + "b" * 64, principal_ref="sub-" + "2" * 16, now=1.0), "ttl_seconds": ttl})
    assert signer.sign(decision_id="agd-" + "1" * 32, capability_id=CID, tool=TOOL, arg_digest="sha256:" + "a" * 32, registry_version="v",
                       registry_digest="sha256:" + "b" * 64, principal_ref="sub-" + "2" * 16, now=1.0, ttl_seconds=60)[1]["exp_ms"] == 61_000


def test_binding_checks_tool_capability_arguments_and_registry(signer):
    v = ia.verify_token(_mint(signer)[0], public_keys=_keys(signer), boot_ms=0, now=1000.0)
    ok = dict(tool=TOOL, arguments={"table": "orders"}, pinned_registry_digest=reg.APPROVED_REGISTRY_DIGEST)
    ia.verify_binding(v, **ok)
    ia.verify_binding(v, **{**ok, "arguments": {"table": "orders", "limit": None}})
    for over, code in (({"tool": "check_duplicate_keys"}, "ia_tool_mismatch"), ({"tool": "run_sql"}, "ia_tool_not_allowed"),
                       ({"arguments": {"table": "customers"}}, "ia_argument_mismatch"), ({"arguments": {}}, "ia_argument_mismatch"),
                       ({"pinned_registry_digest": "sha256:" + "0" * 64}, "ia_registry_mismatch")):
        with pytest.raises(ia.IAError, match=code):
            ia.verify_binding(v, **{**ok, **over})
    v2 = ia.verify_token(_mint(signer, capability_id="ecommerce.check_duplicate_keys")[0], public_keys=_keys(signer), boot_ms=0, now=1000.0)
    with pytest.raises(ia.IAError, match="ia_capability_mismatch"):
        ia.verify_binding(v2, **ok)
    v3 = ia.verify_token(_mint(signer, capability_id="ecommerce.other")[0], public_keys=_keys(signer), boot_ms=0, now=1000.0)
    with pytest.raises(ia.IAError, match="ia_capability_mismatch"):
        ia.verify_binding(v3, **ok)


def test_the_tool_list_matches_the_ecommerce_mcp_server():
    import asyncio

    from mcp import Client

    from app.mcp_server.ecommerce.server import create_ecommerce_server

    async def names():
        async with Client(create_ecommerce_server()) as c:
            return sorted(t.name for t in (await c.list_tools()).tools)

    assert names and sorted(ia.ECOMMERCE_TOOLS) == asyncio.run(names())


def test_tool_derivation_comes_only_from_fixed_route_metadata():
    assert ia.tool_for_capability(CID, ia.ROUTE_PREFIX + TOOL) == TOOL
    for cid, path in ((CID, ia.ROUTE_PREFIX + "check_duplicate_keys"), (CID, "/ecommerce/diagnostics/../x"), ("x." + TOOL, ia.ROUTE_PREFIX + TOOL),
                      ("ecommerce.run_sql", ia.ROUTE_PREFIX + "run_sql"), (CID, None), (None, ia.ROUTE_PREFIX + TOOL)):
        assert ia.tool_for_capability(cid, path) is None


def test_the_verifier_module_imports_no_other_signing_or_governance_machinery():
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path(ia.__file__).read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module} | \
           {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert all(m.split(".")[0] in {"__future__", "base64", "hashlib", "json", "re", "secrets", "time", "dataclasses", "typing", "cryptography", "app"}
               for m in mods), mods
    assert {m for m in mods if m.startswith("app")} == {"app.assistant_gov"}
