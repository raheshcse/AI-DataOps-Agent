"""Phase 9.3 follow-up D3: the one-diagnostic-at-a-time limit is documented where an operator will look, and cannot be raised by configuration."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.ecommerce_service import app as service_app
from app.ecommerce_service.config import ServiceConfig
from app.integrations import ecommerce_service_client as client_mod
from app.persistence import diagnostic_runs as dr

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs" / "ecommerce-service.md").read_text(encoding="utf-8")
CONF = (ROOT / "config" / "ecommerce_service.conf.example").read_text(encoding="utf-8")


def test_the_service_documentation_states_the_global_limit_busy_and_the_consumed_authorisation():
    for needle in ("ONE diagnostic at a time", "HTTP 503", "`busy`", "does not override the service limit", "one-shot", "consumed",
                   "workers` must stay 1", "62 s", "75 s", "Cancellation (and what it does not mean)", "Scheduled upkeep"):
        assert needle in DOC, needle
    assert "never shows `busy` as a\n  success" in DOC or "never shows `busy` as a success" in " ".join(DOC.split())


def test_the_configuration_documentation_says_workers_must_stay_one():
    assert "workers MUST stay 1" in CONF and "503 `busy`" in CONF


def test_the_documented_numbers_match_the_code():
    assert service_app.CALL_TIMEOUT_SECONDS == 62.0 and service_app.SLOT_WAIT_SECONDS == 2.0
    assert client_mod.READ_TIMEOUT == 70.0 and client_mod.CONNECT_TIMEOUT == 3.0 and dr.DEADLINE.total_seconds() == 75
    assert service_app.CALL_TIMEOUT_SECONDS < client_mod.READ_TIMEOUT < dr.DEADLINE.total_seconds()


def test_the_worker_count_cannot_be_raised_by_configuration():
    base = dict(tls_cert_file="a", tls_key_file="b", client_cert_file="c", client_cert_pin="a" * 64, ia_public_key_files=("k",),
                registry_digest_pin="sha256:1bd91bfd42e31f8d6b89fd4da3585221948b7e08d5451c4792445180600ff822", db_server="localhost")
    assert ServiceConfig(**base).workers == 1
    with pytest.raises(Exception):
        ServiceConfig(**base, workers=2)
