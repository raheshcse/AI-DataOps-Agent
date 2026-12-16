"""Validated data contracts for the assistant (Phase 8.1 section 3.6). Plain pydantic models; no endpoint exists for them yet.

They are the shapes the service uses internally and the shapes a future assistant API would expose, so a later move behind an
authenticated endpoint changes the transport, not the contract.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal["user", "assistant"]
ConversationStatus = Literal["active", "cleared", "expired"]
RefKind = Literal["incident", "operation", "run", "pipeline", "approval", "investigation", "evidence", "other"]
Mode = Literal["deterministic", "model", "fallback", "refused"]

# Intents the MODEL may name. This is the existing catalogue (chat_router.CAPABILITIES plus its two single-item forms and
# help) plus three non-dispatching answers. It never contains a tool, an endpoint, SQL or an action.
MODEL_INTENTS = ("help", "pipelines", "runs", "quality", "incidents", "incident", "investigate", "report", "operations",
                 "operation", "approvals", "governance", "ledger", "environments")
NON_DISPATCHING = ("unsupported_action", "unsupported_sql", "answer_from_previous", "unknown")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ContextRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: RefKind
    id: str = Field(min_length=1, max_length=120)


class EvidenceRef(BaseModel):
    """A reference the backend returned (an evidence id, ledger entry id, run id...). Never created by the model."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(min_length=1, max_length=120)
    source: str = Field(default="", max_length=160)       # the backend call that returned it


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    estimated: bool = False                                 # True when the provider reported nothing and we counted characters
    est_cost_usd: float | None = None                      # only when both prices are configured; never a guess

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class Message(BaseModel):
    """One turn kept for context. Text is already redacted and bounded; no credentials, no raw API bodies."""
    model_config = ConfigDict(extra="forbid")
    seq: int = Field(ge=1)
    role: Role
    text: str = Field(max_length=2000)
    at: datetime = Field(default_factory=utcnow)
    intent: str | None = None
    refs: list[ContextRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ResultDigest(BaseModel):
    """A bounded copy of the last data shown, so a follow-up can be answered without a new retrieval. Cells are redacted."""
    model_config = ConfigDict(extra="forbid")
    intent: str
    title: str = ""
    summary: str = ""
    tables: list[dict[str, Any]] = Field(default_factory=list)
    pairs: list[list[str]] = Field(default_factory=list)
    at: datetime = Field(default_factory=utcnow)


class Focus(BaseModel):
    """What 'that one' can mean. Rebuilt after every turn; empty when the last answer named nothing."""
    model_config = ConfigDict(extra="forbid")
    last_intent: str | None = None
    subject: ContextRef | None = None
    candidates: list[ContextRef] = Field(default_factory=list)
    digest: ResultDigest | None = None


class Conversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=64)
    owner_id: str = Field(min_length=8, max_length=128)
    status: ConversationStatus = "active"
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    messages: list[Message] = Field(default_factory=list)
    focus: Focus = Field(default_factory=Focus)


class IntentClassification(BaseModel):
    """The ONLY thing the classifier may return. Strict: unknown fields are rejected, so there is no place for a URL, a
    tool name, SQL or an instruction. Confidence is deliberately absent: a model's self-reported confidence is not a control."""
    model_config = ConfigDict(extra="forbid")
    intent: Literal["help", "pipelines", "runs", "quality", "incidents", "incident", "investigate", "report", "operations",
                    "operation", "approvals", "governance", "ledger", "environments",
                    "unsupported_action", "unsupported_sql", "answer_from_previous", "unknown"]
    incident_id: str | None = Field(default=None, max_length=120)
    operation_id: str | None = Field(default=None, max_length=120)
    run_status: Literal["failed", "any"] = "any"
    operation_state: Literal["BLOCKED", "UNCERTAIN", "FAILED", "PENDING_APPROVAL", "any"] = "any"
    references_previous: bool = False
    needs_clarification: bool = False
    clarification_question: str | None = Field(default=None, max_length=240)
    reason: str = Field(default="", max_length=240)

    @field_validator("incident_id", "operation_id")
    @classmethod
    def _identifier_shape(cls, v: str | None) -> str | None:
        if v is not None and not v.replace("-", "").replace("_", "").isalnum():
            raise ValueError("identifier has unexpected characters")
        return v


class Statement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: str = Field(min_length=1, max_length=400)
    refs: list[str] = Field(default_factory=list, max_length=8)


class Explanation(BaseModel):
    """A grounded explanation. Observed and derived statements must cite references that exist in the data supplied."""
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(max_length=900)
    observed: list[Statement] = Field(default_factory=list, max_length=8)
    derived: list[Statement] = Field(default_factory=list, max_length=6)
    hypotheses: list[Statement] = Field(default_factory=list, max_length=5)
    recommendations: list[str] = Field(default_factory=list, max_length=5)
    missing_evidence: list[str] = Field(default_factory=list, max_length=6)
    insufficient_evidence: bool = False


class AssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str = Field(min_length=1, max_length=64)
    message_id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=1000)


class AssistantError(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    message: str                                            # fixed, sanitised text; never provider output


class AssistantResponse(BaseModel):
    """What one turn produced, apart from the rendered reply itself (which is the engine's ``Reply``)."""
    model_config = ConfigDict(extra="forbid")
    conversation_id: str
    message_id: str
    intent: str
    mode: Mode
    fallback_reason: str | None = None
    correlation_id: str
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    activity: list[dict[str, Any]] = Field(default_factory=list)     # the backend calls the engine made
    usage: list[TokenUsage] = Field(default_factory=list)
    error: AssistantError | None = None
    context: Literal["none", "used", "expired", "unavailable"] = "none"


def _check_literals_match() -> None:
    """The Literal above cannot be built from the tuples on Python 3.10, so assert they agree at import time."""
    declared = set(IntentClassification.model_fields["intent"].annotation.__args__)
    assert declared == set(MODEL_INTENTS) | set(NON_DISPATCHING), declared ^ (set(MODEL_INTENTS) | set(NON_DISPATCHING))


_check_literals_match()
