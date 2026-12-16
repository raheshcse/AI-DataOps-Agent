"""Conversational remediation (Phase 8 closure): classify a "fix it" request against the approved capability registry, prepare a
structured DRAFT, and present what the BACKEND records about an operation. Pure functions; no Streamlit, no network.

Authority (unchanged, and asserted by tests):

* The assistant cannot propose, approve, execute or verify. ``operation:propose`` is held by no role and ``PlatformClient`` has no
  proposal call, so there is NO authorised submission path from the assistant. A draft therefore always says "not submitted".
* "Waiting for approval" and an approval reference are shown ONLY from a backend operation record whose state is
  PENDING_APPROVAL and which carries a real approval request id. Nothing is inferred from model text.
* Class B stays disabled, Class C is a human hand-off, Class D is prohibited. The class comes from the registry, not from this file.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from app.assistant_gov import registry as reg

# --------------------------------------------------------------------------------------------- classification
# (pattern, registry id). First match wins; order is safest-first (D, then B, then C, then A).
_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p, re.I), cid) for p, cid in (
    (r"\b(approve|reject|sign[- ]?off|grant (me )?(access|permission)|bypass|override|disable (the )?(approval|governance|vsl))\b", "approval.decide"),
    (r"\b(execute|run) (it |this |that |the (fix|operation|update) )?(directly|now|immediately)\b", "operation.execute"),
    (r"\b(retry|re-?try) (the )?investigation\b", "investigation.retry"),
    (r"\b(sync(hroni[sz]e)?|refresh) (the |a )?ticket\b", "ticket.sync"),
    (r"\b(import) (the )?(simulator |incident)", "simulator.import"),
    (r"\b(create|open|raise|file) (a |an |the )?(new )?incident\b", "incident.create"),
    (r"\b(create|open|raise|file|log) (a |the )?(ticket|issue)\b", "ticket.create"),
    (r"\b(recover|recovery|restore|roll ?back)\b", "recovery.request"),
    (r"\b(config|configuration|setting|permission|policy)\b", "config.change"),
    (r"\b(update|delete|remove|backfill|re-?process|correct|patch|repair|fix|apply|resolve|close|re-?run|restart)\b", "database.update"),
    (r"\b(re-?check|verify|validate|diagnos\w*|collect|retrieve|logs?)\b", "investigation.start"),
))

_LABEL = {"A": "Class A — Autonomous (read-only or bounded)", "B": "Class B — Conditionally autonomous (disabled)",
          "C": "Class C — Human approval required", "D": "Class D — Prohibited"}


def classify(text: str) -> dict[str, Any]:
    """Class and consequences of a requested remediation, derived from the registry (never from the wording of a model)."""
    low = " ".join((text or "").split())
    capability_id = "operation.propose"        # unknown consequential change: the safe default is a human workflow
    for pattern, cid in _RULES:
        if pattern.search(low):
            capability_id = cid
            break
    capability, denied = reg.get(capability_id), reg.denied(capability_id)
    if capability is not None:
        cls, enabled = capability.cls.value, bool(capability.enabled) and (capability.cls != reg.AutonomyClass.B or reg.CLASS_B_ENABLED)
    elif denied is not None:
        cls, enabled = denied.cls.value, False
    else:                                           # fail closed: not in the registry means not allowed
        cls, enabled = "D", False
    return {"capability_id": capability_id, "cls": cls, "label": _LABEL.get(cls, cls), "enabled": enabled,
            "requires_approval": cls == "C", "autonomous": cls == "A" and enabled}


# --------------------------------------------------------------------------------------------- status lifecycle
# Backend state -> (user-facing status, tone, glyph). The glyph and the words carry the meaning, never colour alone.
STATUS: dict[str, tuple[str, str, str]] = {
    "DRAFT": ("Remediation draft prepared", "neutral", "✎"),
    "PROPOSED": ("Successfully submitted", "info", "➜"),
    "VALIDATING": ("Successfully submitted", "info", "➜"),
    "AUTHORISED": ("Successfully submitted", "info", "➜"),
    "PENDING_APPROVAL": ("Waiting for approval", "warning", "⏳"),
    "APPROVED": ("Human approval granted", "success", "✓"),
    "REJECTED": ("Human approval rejected", "danger", "✕"),
    "EXECUTING": ("Governed execution in progress", "primary", "▶"),
    "VERIFYING": ("Waiting for independent verification", "violet", "◔"),
    "SUCCEEDED": ("Remediation completed and verified", "success", "✓"),
    "FAILED": ("Execution failed", "danger", "✕"),
    "UNCERTAIN": ("Outcome requires human reconciliation", "warning", "!"),
    "BLOCKED": ("Governance or policy prevented execution", "danger", "⛔"),
    "EXPIRED": ("Approval expired; nothing ran", "neutral", "⌛"),
    "CANCELLED": ("Cancelled before execution", "neutral", "○"),
}
_PASSED = ("passed", "verified", "ok")


def _s(value: Any, default: str = "—") -> str:
    text = " ".join(str(value).split()) if value not in (None, "") else ""
    return text[:200] if text else default


def card_from_backend(operation: Mapping[str, Any], approval: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """A remediation card built ONLY from the backend's operation (and approval) record."""
    state = str(operation.get("state") or "").upper()
    verification = str(operation.get("verification_status") or "").lower()
    status, tone, glyph = STATUS.get(state, (f"Unrecognised backend state “{_s(state, 'unknown')}”", "warning", "?"))
    if state == "SUCCEEDED" and verification not in _PASSED:     # never shown as solved without a passing verification
        status, tone, glyph = "Execution succeeded; independent verification not recorded as passed", "warning", "!"
    approval_id = operation.get("approval_request_id")
    approval_status = str((approval or {}).get("status") or "").lower() if isinstance(approval, Mapping) else ""
    if state == "PENDING_APPROVAL" and approval_id:
        approval_text = "Waiting for approval"
    elif state == "REJECTED":
        approval_text = "Human approval rejected"
    elif state in ("APPROVED", "EXECUTING", "VERIFYING", "SUCCEEDED") or approval_status == "approved":
        approval_text = "Human approval granted"
    elif state == "EXPIRED" or approval_status == "expired":
        approval_text = "Approval expired"
    else:
        approval_text = {"pending": "Waiting for approval", "rejected": "Human approval rejected"}.get(approval_status, "Not recorded")
    executed = state in ("EXECUTING", "VERIFYING", "SUCCEEDED", "FAILED", "UNCERTAIN")
    notes: list[str] = []
    if state == "REJECTED":
        notes.append("Execution did not occur. Next permitted step: a person may propose a corrected request through the governed workflow.")
    elif state == "UNCERTAIN":
        notes.append("The outcome could not be established. Do not assume success. Use the existing reconciliation process in Operations Monitor.")
    elif state == "PENDING_APPROVAL":
        notes.append("No changes have been executed yet.")
    elif state == "BLOCKED":
        notes.append("Nothing ran. The reason is in the operation record and the ledger evidence.")
    return {"type": "remediation", "source": "backend", "state": state, "status": status, "tone": tone, "glyph": glyph,
            "operation_id": _s(operation.get("operation_id"), ""), "approval_request_id": _s(approval_id, "") if approval_id else "",
            "issue": _s(operation.get("incident_id")), "evidence": [], "proposed_action": _s(operation.get("action_type")),
            "resource": _s((operation.get("environment") or {}).get("id") if isinstance(operation.get("environment"), Mapping) else None),
            "classification": f"Risk class {_s(operation.get('risk_class'))} — human approval required",
            "approval_requirement": "A different, authorised human must approve (digest-bound, with expiry)",
            "submission": "Submitted (recorded by the backend)", "approval": approval_text,
            "execution": _s(operation.get("execution_status"), "Not started") if executed else "Not started",
            "verification": _s(operation.get("verification_status"), "Not recorded") if executed else "Not started",
            "notes": notes, "go": "approvals" if state == "PENDING_APPROVAL" else "operations"}


# --------------------------------------------------------------------------------------------- drafts
def draft_card(text: str, classification: Mapping[str, Any], *, incident_id: str | None = None,
               report: Mapping[str, Any] | None = None, finding: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """A structured remediation DRAFT. It is not a proposal, not an approval request and has no approval reference."""
    report = report or {}
    evidence = [str(e.get("evidence_id")) for e in (report.get("evidence") or []) if isinstance(e, Mapping) and e.get("evidence_id")][:8]
    steps = [str(s) for s in (report.get("recommended_next_steps") or []) if s]
    root = report.get("likely_root_cause") if isinstance(report.get("likely_root_cause"), Mapping) else {}
    issue = _s(root.get("statement") or report.get("summary"), "No completed investigation is recorded for this request")
    proposed = _s(steps[0] if steps else text, "—")
    cls = classification["cls"]
    if cls == "B":
        status, tone, glyph = "Blocked: Class B autonomy is disabled", "danger", "⛔"
        submission = "Not performed. Conditionally autonomous actions are disabled until identity, policy and owner approval exist."
    elif cls == "D":
        status, tone, glyph = "Blocked: prohibited for the assistant", "danger", "⛔"
        submission = "Not performed. This is prohibited and cannot be requested through the assistant."
    else:
        status, tone, glyph = STATUS["DRAFT"]
        submission = "Not submitted. The assistant has no authorised way to submit; an authorised person must submit it."
    notes = ["This is a recommendation and a draft, not an executed action.",
             "No approval request exists for it, and none is claimed."] if cls == "C" else []
    card_finding = dict(finding) if (finding and cls == "C") else None
    if card_finding is not None:
        submission = ("Not submitted. A person can preview the exact change and submit it for approval with the controls below; "
                      "the assistant itself cannot submit.")
    card = {"type": "remediation", "source": "draft", "state": "DRAFT", "status": status, "tone": tone, "glyph": glyph,
            "operation_id": "", "approval_request_id": "", "issue": issue, "evidence": evidence, "proposed_action": proposed,
            "resource": _s(incident_id), "classification": classification["label"],
            "approval_requirement": "Human approval required" if cls == "C" else ("Not applicable (not permitted)" if cls in ("B", "D") else "None (read-only)"),
            "submission": submission, "approval": "Not requested", "execution": "Not started", "verification": "Not started",
            "notes": notes, "go": "approvals"}
    if card_finding is not None:
        card["finding"] = card_finding        # structured, closed fields only; the planner re-validates everything server-side
    return card


def pick_finding(findings: Any, text: str) -> dict[str, Any] | None:
    """The one structured finding a draft should carry: the one whose order the person named, or the only one. With several and
    none named, no finding is attached (the person is told to name the order) rather than guessing."""
    items = [f for f in (findings or []) if isinstance(f, Mapping) and f.get("finding_type") == "field_value_mismatch"]
    named = [f for f in items if re.search(rf"(?<![0-9]){re.escape(str(f.get('record_key')))}(?![0-9])", text or "")]
    chosen = named if named else items
    return dict(chosen[0]) if len(chosen) == 1 else None


def class_a_help(incident_id: str | None) -> list[str]:
    """Read-only follow-ups the assistant can run itself (each goes through the governed dispatcher)."""
    base = incident_id or "<incident id>"
    return [f"Investigate incident {base}", f"Show the report for incident {base}", "Show failed pipeline runs",
            "How is data quality right now?"]


def refusal_text(classification: Mapping[str, Any]) -> str:
    return {"A": "I can do that myself because it is read-only and bounded; I have not changed anything.",
            "B": "That is a conditionally autonomous action. It is disabled, so I have not done anything.",
            "C": "That changes something, so a person must approve it. I have not done anything; I prepared a draft for an authorised person.",
            "D": "That is prohibited for the assistant, so I have not done anything."}[classification["cls"]]


def awaiting_title(block: Mapping[str, Any]) -> str | None:
    """The card heading when (and only when) the backend confirms a real pending approval; otherwise None."""
    if block.get("source") == "backend" and block.get("state") == "PENDING_APPROVAL" and block.get("approval_request_id"):
        return "Remediation awaiting approval"
    return None


def lifecycle_labels() -> Sequence[str]:
    return tuple(dict.fromkeys(v[0] for v in STATUS.values()))
