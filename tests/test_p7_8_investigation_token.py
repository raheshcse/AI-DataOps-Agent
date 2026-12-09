"""Phase 7.8: the DataOps Assistant starts investigations with its OWN least-privilege token.

The ``investigation_runner`` role holds exactly ``investigation:run``. The platform reads with the viewer token, starts an
investigation with the separate ``PLATFORM_INVESTIGATE_TOKEN`` (that one POST only), polls with the viewer token again,
and never falls back to the viewer token when the investigation token is missing. Real API, real tokens, no backend mocks.
"""

from __future__ import annotations

import json

import pytest

from app.api.v1.permissions import API_PERMISSIONS, api_permissions
from app.recovery.auth import build_authenticator
from dashboard import config
from dashboard.platform_client import INVESTIGATE_TOKEN_MISSING, PlatformClient
from scripts import dev_stack as ds
from tests.api_support import API_TOKENS, api  # noqa: F401  (api is a fixture)
from tests.test_p7_8_chat import ask, posts  # noqa: F401  (posts is a fixture)
from tests.test_p7_8_chat import _incident
from tests.test_p7_8_frontend import text_of, ui  # noqa: F401  (ui is a fixture)

RUNNER = "investigation_runner"


@pytest.fixture
def stack(api):
    """One real API stack (the ``api`` fixture is a factory)."""
    return api()


class Recorder:
    """Stands in for the injected httpx client: records the bearer token of every request, then forwards it unchanged."""

    def __init__(self, real) -> None:
        self.real = real
        self.sent: list[tuple[str, str, str | None]] = []

    def request(self, method, url, **kw):
        bearer = (kw.get("headers") or {}).get("Authorization")
        self.sent.append((method.upper(), url.split("/api/v1", 1)[-1], bearer.removeprefix("Bearer ") if bearer else None))
        return self.real.request(method, url, **kw)

    def close(self) -> None:  # pragma: no cover - HttpCore only closes a client it created
        pass


# ------------------------------------------------------------------------------------------------ the role
def test_the_investigation_runner_role_holds_exactly_one_permission():
    assert API_PERMISSIONS[RUNNER] == frozenset({"investigation:run"})
    assert api_permissions([RUNNER]) == frozenset({"investigation:run"})


def test_the_investigation_runner_role_has_no_read_database_ledger_approval_recovery_execution_or_proposal_permission():
    held = api_permissions([RUNNER])
    for forbidden in ("incident:read", "incident:create", "investigation:read", "approval:read", "approval:list",
                      "approval:decide", "approval:cancel", "recovery:read", "recovery:request", "recovery:resume",
                      "ticket:read", "ticket:manage", "database:read", "ledger:read", "operation:read",
                      "operation:propose"):
        assert forbidden not in held, forbidden


def test_the_existing_roles_are_unchanged():
    assert "investigation:run" in api_permissions(["investigator"]) and "investigation:run" in api_permissions(["operator"])
    for role in ("viewer", "api_reader", "recovery_approver", "recovery_admin", "governance_authority"):
        assert "investigation:run" not in api_permissions([role]), role
    assert api_permissions(["viewer"]) == API_PERMISSIONS["viewer"] and "incident:read" in API_PERMISSIONS["viewer"]


# ------------------------------------------------------------------------------------------------ over HTTP
def test_the_runner_token_can_start_an_investigation(stack):
    incident = stack.new_incident()
    started = stack.post(f"/incidents/{incident['incident_id']}/investigations", "investigation_runner")
    assert started.status_code == 202, started.text
    assert started.json()["investigation_id"]


@pytest.mark.parametrize("method,path,body", [
    ("GET", "/incidents", None), ("GET", "/investigations/inv-1", None), ("GET", "/approvals", None),
    ("GET", "/operations", None), ("GET", "/recoveries", None), ("GET", "/ledger/summary", None),
    ("GET", "/databases", None), ("GET", "/dashboard/summary", None),
    ("POST", "/incidents", {"title": "x", "description": "y", "incident_type": "duplicate_records", "severity": "high"}),
    ("POST", "/approvals/apr-1/decision", {"decision": "approve", "reason": "ok"}),
    ("POST", "/approvals/apr-1/cancel", {"reason": "no"}),
    ("POST", "/operations/op-1/cancel", {"reason": "no"}),
    ("POST", "/operations", {}),
])
def test_the_runner_token_is_denied_every_unrelated_permission(stack, method, path, body):
    kw = {"json": body} if body is not None else {}
    headers = {"Idempotency-Key": "a" * 32}
    r = stack.post(path, "investigation_runner", headers=headers, **kw) if method == "POST" else stack.get(path, "investigation_runner")
    assert r.status_code == 403, (method, path, r.status_code, r.text)


def test_a_viewer_token_cannot_start_an_investigation(stack):
    incident = stack.new_incident()
    assert stack.post(f"/incidents/{incident['incident_id']}/investigations", "viewer").status_code == 403


# ------------------------------------------------------------------------------------------------ the client
def test_start_uses_only_the_investigation_token_and_polling_uses_the_viewer_token(stack):
    incident = stack.new_incident()
    rec = Recorder(stack.client)
    client = PlatformClient("http://testserver/api/v1", API_TOKENS["viewer"], http=rec,
                            investigate_token=API_TOKENS[RUNNER])
    started = client.start_investigation(incident["incident_id"])
    assert started.ok, started.problem
    polled = client.investigation(started.data["investigation_id"])
    assert polled.ok, polled.problem
    assert rec.sent[0] == ("POST", f"/incidents/{incident['incident_id']}/investigations", API_TOKENS[RUNNER])
    assert rec.sent[1][0] == "GET" and rec.sent[1][2] == API_TOKENS["viewer"]
    assert {t for m, _, t in rec.sent if m == "GET"} == {API_TOKENS["viewer"]}      # every read uses the viewer token
    assert API_TOKENS[RUNNER] not in {t for m, _, t in rec.sent if m == "GET"}      # the runner token never reads


def test_the_investigation_token_is_used_for_no_other_call(stack):
    incident = stack.new_incident()
    rec = Recorder(stack.client)
    client = PlatformClient("http://testserver/api/v1", API_TOKENS["viewer"], http=rec, investigate_token=API_TOKENS[RUNNER])
    client.incidents()
    client.incident(incident["incident_id"])
    client.approvals()
    client.operations()
    client.ledger_summary()
    assert rec.sent and all(t == API_TOKENS["viewer"] for _, _, t in rec.sent)


@pytest.mark.parametrize("missing", [None, ""])
def test_a_missing_investigation_token_fails_closed_and_sends_nothing(stack, missing):
    incident = stack.new_incident()
    rec = Recorder(stack.client)
    client = PlatformClient("http://testserver/api/v1", API_TOKENS["viewer"], http=rec, investigate_token=missing)
    assert not client.has_investigate_token
    res = client.start_investigation(incident["incident_id"])
    assert not res.ok and res.problem.code == INVESTIGATE_TOKEN_MISSING and res.problem.status is None
    assert rec.sent == []                                                             # no request at all, so no viewer fallback
    assert stack.get(f"/incidents/{incident['incident_id']}/investigations", "admin").json() == []


def test_the_viewer_token_is_never_substituted_for_the_investigation_token(stack):
    """Even an explicit viewer token in the investigation slot is just sent as-is and refused by the server (403)."""
    incident = stack.new_incident()
    client = PlatformClient("http://testserver/api/v1", API_TOKENS["viewer"], http=stack.client,
                            investigate_token=API_TOKENS["viewer"])
    res = client.start_investigation(incident["incident_id"])
    assert not res.ok and res.problem.status == 403


def test_the_clients_repr_never_shows_a_token(stack):
    client = PlatformClient("http://testserver/api/v1", API_TOKENS["viewer"], http=stack.client,
                            investigate_token=API_TOKENS[RUNNER])
    assert API_TOKENS[RUNNER] not in repr(client) and API_TOKENS["viewer"] not in repr(client)
    assert "investigate_token=set" in repr(client)


# ------------------------------------------------------------------------------------------------ the assistant
def test_the_assistant_starts_with_the_runner_token_and_polls_with_the_viewer_token(ui, posts):
    at = ui(role="viewer", investigate_role=RUNNER, section="assistant", prepare=_incident)
    at.session_state["vsl_chat_poll_seconds"] = 30.0
    ask(at, f"Investigate incident {at.env.incident_id}")
    assert [p for p in posts if p[1].endswith("/investigations")] == [("POST", f"/incidents/{at.env.incident_id}/investigations")]
    body = text_of(at)
    assert "Permission refused by the backend" not in body and "Investigation token not configured" not in body
    rows = at.env.client.get(f"/api/v1/incidents/{at.env.incident_id}/investigations",
                             headers={"Authorization": "Bearer " + API_TOKENS["admin"]}).json()
    assert len(rows) == 1                                                             # started exactly once


def test_without_an_investigation_token_the_assistant_fails_closed_and_starts_nothing(ui, posts):
    at = ui(role="viewer", section="assistant", prepare=_incident)                    # the viewer token IS configured
    ask(at, f"Investigate incident {at.env.incident_id}")
    assert "Investigation token not configured" in text_of(at)
    assert [p for p in posts if p[1].endswith("/investigations")] == []               # no POST was even attempted
    rows = at.env.client.get(f"/api/v1/incidents/{at.env.incident_id}/investigations",
                             headers={"Authorization": "Bearer " + API_TOKENS["admin"]})
    assert rows.json() == []


def test_the_runner_token_alone_cannot_drive_the_assistants_reads(ui):
    """If the runner token were mistakenly used as the READ token, the backend refuses every read (and the page says so)."""
    at = ui(role=RUNNER, section="overview")
    assert not at.exception
    assert "Nothing was changed" in text_of(at) or "refus" in text_of(at).lower() or "unavailable" in text_of(at).lower()


# ------------------------------------------------------------------------------------------------ configuration
def test_the_platform_investigation_token_has_no_fallback(monkeypatch):
    monkeypatch.setenv("PLATFORM_API_TOKEN", "viewer-token-" + "v" * 32)
    monkeypatch.setenv("DASHBOARD_API_TOKEN", "dash-token-" + "d" * 32)
    monkeypatch.setenv("DASHBOARD_INVESTIGATE_TOKEN", "ops-investigate-" + "o" * 32)
    monkeypatch.delenv("PLATFORM_INVESTIGATE_TOKEN", raising=False)
    assert config.platform_investigate_token() is None
    monkeypatch.setenv("PLATFORM_INVESTIGATE_TOKEN", "")
    assert config.platform_investigate_token() is None
    monkeypatch.setenv("PLATFORM_INVESTIGATE_TOKEN", "runner-token-" + "r" * 32)
    assert config.platform_investigate_token() == "runner-token-" + "r" * 32
    assert config.platform_token() == "viewer-token-" + "v" * 32                      # the read token is unchanged


def test_from_environment_wires_the_two_tokens_separately(monkeypatch):
    monkeypatch.setenv("PLATFORM_API_TOKEN", "viewer-token-" + "v" * 32)
    monkeypatch.setenv("PLATFORM_INVESTIGATE_TOKEN", "runner-token-" + "r" * 32)
    from dashboard.platform_client import from_environment
    client = from_environment()
    assert client.has_token and client.has_investigate_token
    monkeypatch.delenv("PLATFORM_INVESTIGATE_TOKEN")
    assert not from_environment().has_investigate_token


# ------------------------------------------------------------------------------------------------ the dev stack
def test_an_older_auth_file_gains_the_platform_investigator_without_replacing_anything(tmp_path):
    path = tmp_path / "old.json"
    old = {k: "o" * 43 + str(i) for i, k in enumerate(("viewer", "explorer", "approver", "investigator", "signing_key"))}
    path.write_text(json.dumps(old))
    a = ds.load_or_create_auth(path)
    assert all(a[k] == old[k] for k in old)                                            # every existing credential untouched
    assert len(a["platform_investigator"]) >= 32 and a["platform_investigator"] not in old.values()
    assert ds.load_or_create_auth(path) == a                                           # stable once written
    assert json.loads(path.read_text()) == a


def test_a_pre_investigator_file_gains_both_new_credentials(tmp_path):
    path = tmp_path / "older.json"
    old = {k: "o" * 43 + str(i) for i, k in enumerate(("viewer", "explorer", "approver", "signing_key"))}
    path.write_text(json.dumps(old))
    a = ds.load_or_create_auth(path)
    assert all(a[k] == old[k] for k in old) and len(a["investigator"]) >= 32 and len(a["platform_investigator"]) >= 32
    assert a["investigator"] != a["platform_investigator"]


def test_a_new_auth_file_has_a_distinct_platform_investigator(tmp_path):
    a = ds.load_or_create_auth(tmp_path / "new" / "a.json")
    assert len({a["viewer"], a["explorer"], a["approver"], a["investigator"], a["platform_investigator"]}) == 5


def test_the_platform_investigator_authenticates_as_investigation_runner_only(tmp_path):
    a = ds.load_or_create_auth(tmp_path / "a.json")
    authenticator = build_authenticator(ds.api_env(a, {}, 8000))
    principal = authenticator.authenticate(a["platform_investigator"])
    assert tuple(principal.roles) == (RUNNER,)
    assert api_permissions(principal.roles) == frozenset({"investigation:run"})
    # the existing credentials keep their roles
    assert "operator" in authenticator.authenticate(a["investigator"]).roles
    assert tuple(authenticator.authenticate(a["viewer"]).roles) == ("viewer",)


def test_only_the_platform_interface_receives_the_platform_investigation_token(tmp_path):
    a = ds.load_or_create_auth(tmp_path / "a.json")
    base = {"APPROVAL_SIGNING_KEY": "x", "APPROVAL_DEV_CREDENTIALS": "y"}
    platform = ds.platform_env(a, base, 8000, 8501, 8502, 8503)
    assert platform["PLATFORM_INVESTIGATE_TOKEN"] == a["platform_investigator"]
    assert platform["PLATFORM_API_TOKEN"] == a["viewer"]                              # reads still use the viewer token
    assert "DASHBOARD_INVESTIGATE_TOKEN" not in platform and a["investigator"] not in platform.values()
    ops = ds.ops_env(a, {"PLATFORM_INVESTIGATE_TOKEN": "leak"}, 8000, 8501, 8502, 8503)
    ledger = ds.ledger_env(a, {"PLATFORM_INVESTIGATE_TOKEN": "leak"}, 8000, 8501, 8502)
    for env in (ops, ledger):
        assert "PLATFORM_INVESTIGATE_TOKEN" not in env and a["platform_investigator"] not in env.values()


def test_the_operations_dashboard_credentials_are_unchanged(tmp_path):
    a = ds.load_or_create_auth(tmp_path / "a.json")
    ops = ds.ops_env(a, {}, 8000, 8501, 8502, 8503)
    assert ops["DASHBOARD_API_TOKEN"] == a["viewer"] and ops["DASHBOARD_INVESTIGATE_TOKEN"] == a["investigator"]
    assert ds.SUBJECTS["investigator"] == ("dash.operator", "operator")
    assert "DASHBOARD_INVESTIGATE_TOKEN" not in ds.ledger_env(a, {}, 8000, 8501, 8502)
