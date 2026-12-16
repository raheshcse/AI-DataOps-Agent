"""UI configuration from environment variables. No secrets are stored here, defaulted or displayed."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

DEFAULT_API_BASE_URL = "http://127.0.0.1:8000/api/v1"


class ConfigError(ValueError):
    """Invalid UI configuration. The message never contains a token."""


def _num(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return min(max(value, low), high)


def validate_base_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError("DASHBOARD_API_BASE_URL must be an http(s) URL such as http://127.0.0.1:8000/api/v1.")
    if parts.username or parts.password:
        raise ConfigError("DASHBOARD_API_BASE_URL must not contain credentials.")
    if parts.query or parts.fragment:
        raise ConfigError("DASHBOARD_API_BASE_URL must not contain a query string or fragment.")
    return url.strip().rstrip("/")


def api_base_url() -> str:
    return validate_base_url(os.environ.get("DASHBOARD_API_BASE_URL") or DEFAULT_API_BASE_URL)


def dashboard_token() -> str | None:
    """Token for the Operations Dashboard's read calls. Never displayed or logged."""
    return os.environ.get("DASHBOARD_API_TOKEN") or None


def investigate_token() -> str | None:
    """Optional token for starting investigations (needs ``investigation:run``; the viewer token cannot). When unset, the
    page asks the operator for their own token. Never displayed or logged."""
    return os.environ.get("DASHBOARD_INVESTIGATE_TOKEN") or None


def platform_token() -> str | None:
    """Token for the VSL Governed DataOps Platform (Phase 7.8). It needs the read permissions of the ``viewer`` role:
    incident:read, operation:read, approval:list, ledger:read and database:read. Approvals are NOT made with it: an
    approver types their own token into the confirmation form. Falls back to the Operations Dashboard token so an
    existing local setup keeps working. Never displayed or logged."""
    return os.environ.get("PLATFORM_API_TOKEN") or os.environ.get("DASHBOARD_API_TOKEN") or None


def platform_investigate_token() -> str | None:
    """Token the platform uses ONLY to start an investigation (``POST /incidents/{id}/investigations``). It needs the
    ``investigation_runner`` role (``investigation:run`` and nothing else). There is deliberately NO fallback to
    ``PLATFORM_API_TOKEN`` or ``DASHBOARD_INVESTIGATE_TOKEN``: when unset, starting an investigation fails closed. Never
    displayed or logged."""
    return os.environ.get("PLATFORM_INVESTIGATE_TOKEN") or None


def explorer_token() -> str | None:
    """Separate token for the VerbaLedger Explorer (needs ``ledger:read``). Never displayed or logged."""
    return os.environ.get("LEDGER_EXPLORER_API_TOKEN") or None


def _link(name: str, default: str) -> str:
    """A navigation link to the sibling app. Only http(s) URLs without credentials are accepted; otherwise the default."""
    raw = (os.environ.get(name) or "").strip()
    parts = urlsplit(raw) if raw else None
    if parts and parts.scheme in ("http", "https") and parts.hostname and not parts.username and not parts.password:
        return raw.rstrip("/")
    return default


def ops_dashboard_url() -> str:
    return _link("OPS_DASHBOARD_URL", "http://127.0.0.1:8501")


def ledger_explorer_url() -> str:
    return _link("LEDGER_EXPLORER_URL", "http://127.0.0.1:8502")


def platform_url() -> str:
    return _link("PLATFORM_URL", "http://127.0.0.1:8503")


def request_timeout() -> float:
    return _num("DASHBOARD_REQUEST_TIMEOUT_SECONDS", 10.0, 1.0, 60.0)


def max_incidents() -> int:
    return int(_num("DASHBOARD_MAX_INCIDENTS", 300, 20, 1000))


def assistant_mode() -> str:
    """``server``: the dashboard uses the central assistant service (``/api/v1/assistant/conversations``). Anything else (the default) keeps the
    in-process assistant. Phase 10.1 opt-in; it changes where the intelligence runs, never what the assistant may do."""
    return "server" if os.environ.get("PLATFORM_ASSISTANT_MODE", "").strip().lower() == "server" else "local"


def assistant_shared_identity_acknowledged() -> bool:
    """Server-mode assistant needs this explicit acknowledgement because the dashboard authenticates with ONE configured credential: every
    person using the dashboard is the same conversation owner. It is a single-user DEVELOPMENT arrangement, not per-user isolation."""
    return os.environ.get("PLATFORM_ASSISTANT_SHARED_IDENTITY", "").strip().lower() == "acknowledged"
