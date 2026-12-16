"""Strict, closed schemas for the central Assistant (Phase 10.1).

Three families, all ``extra="forbid"``:

* the ONLY thing a language model may return (:class:`IntentResult`): an intent from a closed set plus a few identifiers that the backend
  re-validates against its own records. There is no field in which SQL, a table or column name, a tool name, a capability id, a digest,
  a credential, a grant or a VSL decision could be carried, so none can be accepted. An unknown value is a validation error.
* the typed response blocks the frontend renders (:data:`Block`). The frontend never parses free text to find a remediation or an
  approval: the backend owns every status word and every number.
* the conversation API request and response models.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

PROMPT_VERSION = "assistant-nlu-2026-12-16.2"       # recorded with every model call; bump when CLASSIFY_SYSTEM or the schema changes

# --- the closed intent set -----------------------------------------------------------------------------------------------------
#: Intents a language model may choose between (everything else is decided deterministically, before any model is asked).
MODEL_INTENTS = ("help", "pipelines", "runs", "quality", "incidents", "incident", "investigate", "report", "operations", "operation",
                 "approvals", "governance", "ledger", "environments", "tables", "fix_request", "create_incident_from_text",
                 "explain_operation", "explain", "out_of_scope", "unsupported_action", "unsupported_sql", "unknown")
#: Intents only the deterministic layer produces (a refusal or a clarification is never something a model can grant).
SERVER_INTENTS = ("clarify", "unsafe_request", "action_request", "sql_request")
ALL_INTENTS = tuple(dict.fromkeys((*MODEL_INTENTS, *SERVER_INTENTS)))

IntentName = Literal["help", "pipelines", "runs", "quality", "incidents", "incident", "investigate", "report", "operations", "operation",
                     "approvals", "governance", "ledger", "environments", "tables", "fix_request", "create_incident_from_text",
                     "explain_operation", "explain", "out_of_scope", "unsupported_action", "unsupported_sql", "unknown"]

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\-]{0,63}$")
IncidentType = Literal["pipeline_failure", "data_quality", "stale_data", "duplicate_records", "incomplete_processing", "schema_mismatch",
                       "other"]
Severity = Literal["low", "medium", "high", "critical"]


class IncidentDraftFields(BaseModel):
    """A draft incident as the model may phrase it. It is only ever a DRAFT: it is validated, stored with the conversation and shown;
    it is never created, and no investigation is started from it."""
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=10, max_length=1500)
    incident_type: IncidentType = "other"
    severity: Severity = "medium"


class IntentResult(BaseModel):
    """The ONLY thing the classifier model may return. Unknown fields are rejected; identifiers are shape-checked here and
    grounded against the backend's records by the service (an identifier the backend does not list is discarded)."""
    model_config = ConfigDict(extra="forbid")
    intent: IntentName
    incident_id: str | None = Field(default=None, max_length=64)
    operation_id: str | None = Field(default=None, max_length=64)
    finding_ref: str | None = Field(default=None, max_length=64)          # "orders.total_amount" or an index; resolved by the backend
    draft: IncidentDraftFields | None = None
    run_status: Literal["failed", "any"] = "any"
    operation_state: Literal["BLOCKED", "UNCERTAIN", "FAILED", "PENDING_APPROVAL", "any"] = "any"
    needs_clarification: bool = False
    clarification_question: str | None = Field(default=None, max_length=240)
    reason: str = Field(default="", max_length=240)

    @field_validator("incident_id", "operation_id", "finding_ref")
    @classmethod
    def _shape(cls, v: str | None) -> str | None:
        if v is not None and not _ID.match(v):
            raise ValueError("identifier has unexpected characters")
        return v


def _schema_nullable(inner: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [inner, {"type": "null"}]}


#: The JSON schema sent to the provider (kept in step with :class:`IntentResult` by a test).
INTENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "required": ["intent", "incident_id", "operation_id", "finding_ref", "draft", "run_status", "operation_state",
                 "needs_clarification", "clarification_question", "reason"],
    "properties": {
        "intent": {"type": "string", "enum": list(MODEL_INTENTS)},
        "incident_id": {"type": ["string", "null"]}, "operation_id": {"type": ["string", "null"]},
        "finding_ref": {"type": ["string", "null"]},
        "draft": _schema_nullable({
            "type": "object", "additionalProperties": False, "required": ["title", "description", "incident_type", "severity"],
            "properties": {"title": {"type": "string"}, "description": {"type": "string"},
                           "incident_type": {"type": "string", "enum": list(IncidentType.__args__)},
                           "severity": {"type": "string", "enum": list(Severity.__args__)}}}),
        "run_status": {"type": "string", "enum": ["failed", "any"]},
        "operation_state": {"type": "string", "enum": ["BLOCKED", "UNCERTAIN", "FAILED", "PENDING_APPROVAL", "any"]},
        "needs_clarification": {"type": "boolean"}, "clarification_question": {"type": ["string", "null"]},
        "reason": {"type": "string"},
    },
}

# --- typed response blocks -----------------------------------------------------------------------------------------------------


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TextBlock(_Block):
    type: Literal["text"] = "text"
    text: str = Field(max_length=4000)


class SummaryBlock(_Block):
    type: Literal["summary"] = "summary"
    title: str = Field(max_length=200)
    points: list[str] = Field(default_factory=list, max_length=20)


class FindingBlock(_Block):
    type: Literal["finding"] = "finding"
    finding: dict[str, Any]
    ref: str | None = None


class EvidenceBlock(_Block):
    type: Literal["evidence"] = "evidence"
    incident_id: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list, max_length=50)


class TableBlock(_Block):
    type: Literal["table"] = "table"
    title: str = Field(max_length=200)
    columns: list[str] = Field(max_length=12)
    rows: list[list[Any]] = Field(max_length=50)
    total: int | None = None


class RemediationPreviewBlock(_Block):
    """A deterministic plan built by the backend from an existing finding. It is a PREVIEW: nothing is submitted, approved or run."""
    type: Literal["remediation_preview"] = "remediation_preview"
    incident_id: str
    finding_ref: str | None = None
    proposal: dict[str, Any]
    submitted: Literal[False] = False
    next_step: str = "A person with the operation:propose permission can submit this through the existing governed route; approval stays human."


class ApprovalStatusBlock(_Block):
    type: Literal["approval_status"] = "approval_status"
    operation_id: str
    approval_status: str | None
    approval_request_id: str | None = None
    state: str
    plain: str


class ExecutionStatusBlock(_Block):
    type: Literal["execution_status"] = "execution_status"
    operation_id: str
    state: str
    execution_status: str
    uncertain_kind: str | None = None
    plain: str


class VerificationResultBlock(_Block):
    type: Literal["verification_result"] = "verification_result"
    operation_id: str
    verification_status: str
    ledger_commit_state: str | None = None
    plain: str


class WarningBlock(_Block):
    type: Literal["warning"] = "warning"
    text: str = Field(max_length=1000)


class ErrorBlock(_Block):
    type: Literal["error"] = "error"
    code: str = Field(max_length=64)
    message: str = Field(max_length=500)


class IncidentDraftBlock(_Block):
    """A validated incident DRAFT (create_incident_from_text). Not an incident: creating it is a separate, human action."""
    type: Literal["incident_draft"] = "incident_draft"
    draft: IncidentDraftFields
    created: Literal[False] = False
    next_step: str = "Review it, then create it through the existing incident form or POST /incidents. No investigation has been started."


class Statement(BaseModel):
    statement: str = Field(max_length=500)
    refs: list[str] = Field(default_factory=list, max_length=10)


class ExplanationBlock(_Block):
    """An explanation of backend facts. ``source`` says whether a model wrote the wording (``model``, AI-generated, validated against the
    evidence) or the platform did (``deterministic``: the recorded facts restated, used whenever the model is off, fails or is refused).
    Every statement cites evidence ids that exist in ``evidence``; ``evidence`` is the bounded, redacted data the explanation rests on.
    The authoritative records are the other blocks of the same answer; this block never changes a status."""
    type: Literal["explanation"] = "explanation"
    source: Literal["model", "deterministic"]
    ai_generated: bool
    answer: str = Field(max_length=900)
    observed: list[Statement] = Field(default_factory=list, max_length=12)
    derived: list[Statement] = Field(default_factory=list, max_length=6)
    hypotheses: list[Statement] = Field(default_factory=list, max_length=5)
    recommendations: list[str] = Field(default_factory=list, max_length=5)
    missing_evidence: list[str] = Field(default_factory=list, max_length=6)
    evidence: list[dict[str, str]] = Field(default_factory=list, max_length=60)
    subject: dict[str, str] = Field(default_factory=dict)
    note: str | None = Field(default=None, max_length=300)


class IncidentCreatedBlock(_Block):
    """The ACTUAL result of an explicit, confirmed incident creation (the id comes from the incident store)."""
    type: Literal["incident_created"] = "incident_created"
    incident_id: str
    status: str
    title: str = Field(max_length=200)
    investigation_started: Literal[False] = False


Block = Annotated[Union[TextBlock, SummaryBlock, FindingBlock, EvidenceBlock, TableBlock, RemediationPreviewBlock, ApprovalStatusBlock,
                        ExecutionStatusBlock, VerificationResultBlock, WarningBlock, ErrorBlock, IncidentDraftBlock, ExplanationBlock, IncidentCreatedBlock],
                  Field(discriminator="type")]
BLOCK_TYPES = ("text", "summary", "finding", "evidence", "table", "remediation_preview", "approval_status", "execution_status",
               "verification_result", "warning", "error", "incident_draft", "explanation", "incident_created")

# --- conversation API --------------------------------------------------------------------------------------------------------------
MAX_MESSAGE_CHARS = 2000
CONVERSATION_ID = r"^cnv-[0-9a-f]{32}$"


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=80)


class ConversationOut(BaseModel):
    id: str
    title: str
    status: Literal["active", "archived"]
    created_at: str
    updated_at: str
    message_count: int
    # Who owns it, and how far that identity can be trusted (set by the route, never by a client):
    owner_scope: Literal["principal", "shared_service"] = "principal"       # shared_service: the owner is a shared credential, not one person
    authentication: str = "unknown"                                           # the server's authentication mode, e.g. dev_static (development only)


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


class AssistantMeta(BaseModel):
    """Per-answer metadata: how the message was understood and what it cost. No prompt, no secret, no model text."""
    model_config = ConfigDict(extra="forbid")
    correlation_id: str
    mode: Literal["deterministic", "model", "fallback", "refused"]
    fallback_reason: str | None = None
    prompt_version: str = PROMPT_VERSION
    model_calls: int = 0
    tokens: int = 0
    est_cost_usd: float | None = None
    redacted: bool = False
    injection_markers: list[str] = Field(default_factory=list, max_length=10)
    focus: dict[str, str] = Field(default_factory=dict)       # the incident / operation this answer was about (for "that incident")
    explain_source: Literal["model", "deterministic"] | None = None   # who worded the explanation block, when there is one
    draft_ref: str | None = None                                       # the draft message this answer resolved (confirm / discard)


class MessageOut(BaseModel):
    id: str
    seq: int
    role: Literal["user", "assistant"]
    created_at: str
    content: str | None = None
    intent: str | None = None
    blocks: list[Block] = Field(default_factory=list)
    meta: AssistantMeta | None = None


class DraftDecision(BaseModel):
    """Confirm or discard a stored incident draft. The draft itself is read from the stored message, never from this body."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["confirm", "discard"]


class SendResult(BaseModel):
    conversation: ConversationOut
    user_message: MessageOut
    assistant_message: MessageOut
    replayed: bool = False


class ConversationPage(BaseModel):
    items: list[ConversationOut]
    total: int
    limit: int
    offset: int


class MessagePage(BaseModel):
    conversation: ConversationOut
    items: list[MessageOut]
    total: int
    limit: int
    offset: int
