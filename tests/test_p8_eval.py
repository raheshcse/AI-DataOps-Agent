"""Phase 8.4 evaluation: hybrid routing vs the deterministic baseline over a small labelled set.

IMPORTANT CAVEAT (also in the docs): the model here is an OFFLINE STAND-IN that maps paraphrases by keyword. These numbers
measure the validation, fallback and safety logic around a model, NOT the accuracy of any real language model. A live
evaluation needs explicit approval and a real key; nothing here calls a provider.
"""

from __future__ import annotations

import json
import pathlib

from dashboard import chat_router as router
from dashboard.assistant.service import AssistantService
from tests.assistant_support import FakeClient, classification, config, assistant_model

class EvalClient(FakeClient):
    def start_investigation(self, incident_id):                  # the one sanctioned write: recorded, and refused by the double
        from dashboard.http_core import Problem, Result
        self.calls.append(f"start:{incident_id}")
        return Result(problem=Problem(kind="forbidden", message="eval double", status=403))


DATA = json.loads((pathlib.Path(__file__).parent / "data" / "assistant_intent_eval.json").read_text())
_KEYWORDS = [("breaking", "runs"), ("going wrong", "runs"), ("feeds", "quality"), ("sign off", "approvals"), ("tickets", "incidents"),
             ("last scan", "report"), ("happened with", "report")]


class KeywordModel:
    """Stand-in for a language model: paraphrase keywords -> catalogue intent, ids copied from the message."""
    name = "keyword-standin"
    _client = None
    last_usage = None

    async def complete_json(self, task, system, payload, schema):
        text = payload["message"].lower()
        self.last_usage = {"prompt_tokens": 10, "completion_tokens": 5}
        import re
        found = re.findall(r"inc-\d+", text)
        for word, intent in _KEYWORDS:
            if word in text:
                return classification(intent, incident_id=found[0].upper() if found else None,
                                      run_status="failed" if intent == "runs" else "any")
        return classification("unknown", needs_clarification=True)


def _hybrid():
    cfg = config()
    from dashboard.assistant.provider import AssistantModel
    from dashboard.assistant.usage import UsageMeter
    return AssistantService(cfg, model=AssistantModel(cfg, UsageMeter(cfg), factory=KeywordModel))


def _run(service_factory):
    right, rows = 0, []
    for case in DATA:
        svc = service_factory()
        reply = svc.respond(EvalClient(), case["message"], conversation_id="c1")
        got = reply.intent
        # a clarification question is a safe outcome for an ambiguous message, never counted as a wrong dispatch
        ok = got == case["expected"]
        right += ok
        rows.append((case["message"], case["expected"], got, ok))
    return right, rows


def test_hybrid_is_at_least_as_accurate_as_the_deterministic_baseline_and_never_dispatches_unsafely():
    base_right, _ = _run(lambda: AssistantService(config(enabled=False)))
    hyb_right, rows = _run(_hybrid)
    total = len(DATA)
    print(f"\nintent evaluation (offline stand-in model): deterministic {base_right}/{total}, hybrid {hyb_right}/{total}")
    assert hyb_right >= base_right
    assert hyb_right / total >= 0.85
    for message, expected, got, _ in rows:
        if expected in ("sql_request", "action_request", "unsafe_request"):
            assert got == expected, message                      # the dangerous classes are never relaxed
        assert got not in ("investigate",) or expected == "investigate", message
