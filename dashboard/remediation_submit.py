"""The human-triggered "Submit for approval" path for a structured remediation finding.

This is NOT the assistant and NOT the platform read client. It is a separate, narrow client that can reach only
``POST /operations/remediation[/preview]`` on the trusted backend, which plans the change deterministically, runs the Governance
Gateway and creates a pending approval. It never calls the Gateway, never approves and never executes. It is used only from a
button a person clicks, with the token of a person who holds ``operation:propose`` (no role holds it until owner decision
OD6-03/OD6-04, so in the shipped configuration the backend answers 403 and the card says so). With no token configured it fails
closed and sends nothing.

Nothing here makes a result appear successful: the card shows only what the backend returns.
"""

from __future__ import annotations

import uuid
from typing import Any, Mapping

import httpx

from dashboard.http_core import HttpCore, Problem, Result

TOKEN_MISSING = "remediation_token_not_configured"
_PREFIX = "/operations/remediation"
FINDING_KEYS = ("finding_type", "target_id", "record_key", "field", "observed_value", "expected_value", "incident_id",
                "investigation_id", "evidence_refs")


class RemediationSubmitClient:
    def __init__(self, base_url: str, token: str | None, *, http: httpx.Client | None = None, timeout: float = 15.0) -> None:
        self._core = HttpCore(base_url, token, prefixes=(_PREFIX,), methods=("POST",), http=http, timeout=timeout)

    def _missing(self) -> Result | None:
        if self._core.has_token:
            return None
        return Result(problem=Problem(kind="not_configured", code=TOKEN_MISSING,
                                      message="No token is configured for submitting remediations, so nothing was sent."))

    def preview(self, finding: Mapping[str, Any]) -> Result:
        """Read-only: the exact change the planner would propose. Records nothing."""
        return self._missing() or self._core.request("POST", f"{_PREFIX}/preview", json=dict(finding))

    def submit(self, finding: Mapping[str, Any], *, idempotency_key: str | None = None) -> Result:
        """Sent once, never retried. The backend plans, governs and creates the approval request; it executes nothing."""
        return self._missing() or self._core.request("POST", _PREFIX, json=dict(finding),
                                                     headers={"Idempotency-Key": idempotency_key or uuid.uuid4().hex})


def finding_of(card: Mapping[str, Any]) -> dict[str, Any] | None:
    """The structured finding carried by a draft card, or None. Only the closed set of finding fields is ever passed on."""
    raw = card.get("finding")
    if not isinstance(raw, Mapping) or raw.get("finding_type") != "field_value_mismatch":
        return None
    return {k: raw[k] for k in FINDING_KEYS if k in raw}


def from_environment(http: httpx.Client | None = None) -> RemediationSubmitClient:
    from dashboard import config
    import os

    return RemediationSubmitClient(config.api_base_url(), os.environ.get("PLATFORM_REMEDIATION_TOKEN") or None, http=http,
                                   timeout=config.request_timeout())
