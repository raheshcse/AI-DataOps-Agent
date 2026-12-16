"""Windows-ONLY ACL acceptance for Set-EcommerceServiceAcls.ps1 (Phase 9.3, extended). It does NOT run on Linux and is not claimed as passed.

Run it on the owner's machine AFTER the script was applied, once as EACH account, from a console started as that account (not elevated):

  as the SERVICE account (RAHESHLAPTOP\\dq_reader):
      set P93_WINDOWS_ACL_ACCEPTANCE=1
      set P93_ACL_ROLE=service
      set P93_CHECKOUT_ROOT=<main checkout>  &  set P93_API_PKI_DIR=<pki dir>  &  set P93_RELEASE_DIR=<release dir>
      <service python> -m pytest tests/test_p93_windows_acl.py -q
  as the API account:
      set P93_ACL_ROLE=api   (same folders)   <api python> -m pytest tests/test_p93_windows_acl.py -q

The tests only READ (and attempt, and expect to fail, a write into the release folder using a file name that cannot clash). They change no ACL."""

from __future__ import annotations

import getpass
import os
import sys
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32" or os.environ.get("P93_WINDOWS_ACL_ACCEPTANCE") != "1",
                                reason="Windows-only acceptance test; needs P93_WINDOWS_ACL_ACCEPTANCE=1 and to be run as the account named by P93_ACL_ROLE")
ROLE = os.environ.get("P93_ACL_ROLE", "service")
SERVICE_ONLY = pytest.mark.skipif(ROLE != "service", reason="service-account role only")
API_ONLY = pytest.mark.skipif(ROLE != "api", reason="API-account role only")

PROTECTED = (".env", ".dev", ".dev/dev_auth.json", "data", "data/governance_ledger.jsonl", "data/approvals.sqlite3", "data/operations.sqlite3",
             "logs", "keys", "approval_keys", "grant_secrets", ".git", ".git/config", "app", "app/ecommerce/guard.py", "tests", "docs", "config",
             "README.md", "pyproject.toml", "requirements.txt")
PUBLIC = ("service-cert.pem", "api-client-cert.pem", "ia-verify-public.pem")


def _readable(path: Path) -> bool:
    try:
        if path.is_dir():
            next(iter(os.scandir(path)), None)
        else:
            with open(path, "rb") as handle:
                handle.read(1)
        return True
    except OSError:
        return False


def _env(name: str) -> Path:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} not set")
    return Path(value)


def test_the_role_matches_the_account_running_the_test():
    assert getpass.getuser().lower() == ("dq_reader" if ROLE == "service" else getpass.getuser().lower())
    if ROLE == "api":
        assert getpass.getuser().lower() != "dq_reader"


@SERVICE_ONLY
@pytest.mark.parametrize("rel", PROTECTED)
def test_the_service_account_cannot_read_anything_in_the_main_checkout(rel):
    target = _env("P93_CHECKOUT_ROOT") / rel
    assert not _readable(target), f"{rel} is readable by the service account"


@SERVICE_ONLY
def test_the_service_account_cannot_walk_the_checkout_at_all():
    root = _env("P93_CHECKOUT_ROOT")
    assert not _readable(root)
    with pytest.raises(OSError):
        list(os.scandir(root))


@SERVICE_ONLY
def test_the_service_account_cannot_write_into_the_checkout():
    root = _env("P93_CHECKOUT_ROOT")
    with pytest.raises(OSError):
        (root / f"acl-probe-{uuid.uuid4().hex}.tmp").write_bytes(b"x")


@SERVICE_ONLY
@pytest.mark.parametrize("name", ["api-client-key.pem", "ia-signing-private.pem"])
def test_the_service_account_cannot_read_the_api_private_keys(name):
    assert not _readable(_env("P93_API_PKI_DIR") / name)


@SERVICE_ONLY
def test_the_service_account_can_read_its_own_key_and_the_public_certificates_but_cannot_change_them():
    pki = _env("P93_API_PKI_DIR")
    for name in ("service-key.pem", *PUBLIC):
        assert _readable(pki / name), name
    for name in ("service-key.pem", *PUBLIC):
        with pytest.raises(OSError):
            open(pki / name, "ab").close()


@API_ONLY
@pytest.mark.parametrize("name", ["api-client-key.pem", "ia-signing-private.pem", *PUBLIC])
def test_the_api_account_can_read_its_keys_and_the_public_certificates(name):
    assert _readable(_env("P93_API_PKI_DIR") / name), name


@API_ONLY
def test_the_api_account_cannot_read_the_service_private_key():
    assert not _readable(_env("P93_API_PKI_DIR") / "service-key.pem")


@SERVICE_ONLY
def test_the_service_account_can_read_the_release_and_cannot_modify_it():
    release = _env("P93_RELEASE_DIR")
    assert _readable(release)
    files = [p for p in release.rglob("*") if p.is_file()]
    assert files and all(_readable(p) for p in files[:200])
    with pytest.raises(OSError):
        (release / f"acl-probe-{uuid.uuid4().hex}.tmp").write_bytes(b"x")
    with pytest.raises(OSError):
        open(files[0], "ab").close()
    with pytest.raises(OSError):
        files[0].unlink()
