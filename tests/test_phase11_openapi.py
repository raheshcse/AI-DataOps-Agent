"""The root OpenAPI document lists the mounted /api/v1 API (the reported "only /sim, /health, /ready" defect)."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.persistence import DEFAULT_OPS_DB
from tests.api_support import reset_main_services


@pytest.fixture(autouse=True)
def isolated_api_stores(monkeypatch, tmp_path):
    """``app.main`` is a module-global app whose /api/v1 services are built lazily and cached. As in
    test_phase9_deployment, every store points at ``tmp_path`` and the cache is cleared before and after, so no test in this
    module can open (or migrate) the repository's own data/ files. tests/conftest.py has already cleared the real values."""
    reset_main_services(app)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'ops.sqlite3').as_posix()}")
    monkeypatch.setenv("APPROVAL_STORE_PATH", str(tmp_path / "approvals.sqlite3"))
    monkeypatch.setenv("GOVERNANCE_LEDGER_PATH", str(tmp_path / "ledger.jsonl"))
    yield tmp_path
    reset_main_services(app)


def _built_services(main_app):
    for route in main_app.routes:
        provider = getattr(getattr(getattr(route, "app", None), "state", None), "provider", None)
        if provider is not None:
            return provider._services
    return None


def _signature(path: Path):
    """Existence, size and modification time only: reading these never opens or changes the file."""
    return (path.stat().st_size, path.stat().st_mtime_ns) if path.exists() else None


def test_root_openapi_exposes_versioned_api_and_keeps_existing_routes():
    with TestClient(app) as c:
        doc = c.get("/openapi.json").json()
        assert c.get("/docs").status_code == 200
    paths = set(doc["paths"])
    for expected in ("/health", "/ready", "/sim/pipelines", "/sim/runs", "/api/v1/incidents", "/api/v1/incidents/{incident_id}",
                     "/api/v1/approvals/{request_id}", "/api/v1/ledger/summary", "/api/v1/ledger/events", "/api/v1/simulator/incidents"):
        assert expected in paths, expected
    assert not any(p.startswith("/api/v1/api/v1") for p in paths)
    assert "HTTPValidationError" in doc["components"]["schemas"]


def test_documenting_does_not_change_routing_or_auth():
    with TestClient(app) as c:
        assert c.get("/api/v1/incidents").status_code == 401  # still authenticated
        assert c.get("/health").status_code == 200


def test_the_api_in_this_module_never_selects_the_repository_database(isolated_api_stores):
    before = _signature(DEFAULT_OPS_DB)
    with TestClient(app) as c:
        assert c.get("/api/v1/incidents").status_code == 401  # builds the services, as the routing test does
        services = _built_services(app)
    assert services is not None
    used = Path(services.store.database.path).resolve()
    assert used == (isolated_api_stores / "ops.sqlite3").resolve()
    assert used != DEFAULT_OPS_DB.resolve()
    assert _signature(DEFAULT_OPS_DB) == before
