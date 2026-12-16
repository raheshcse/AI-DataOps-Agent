"""Phase 7.9: verification boundaries not covered by 7.6 on their own: the retry bound comes from the policy, an exhausted
bound is UNCERTAIN with honest evidence, and a failed or unavailable verification never causes the execution (or another
verification) to be repeated. TEST DOUBLES only; no database is touched.

Not covered here, by design: the application puts no WALL-CLOCK limit on ``verifier.check``; the retry bound counts attempts,
not seconds. A real verifier must enforce its own connection and statement timeouts (it raises ``VerifierUnavailable``) before
it is enabled; the production verifier stays unavailable until then."""

from app.gateway.policy_set import Limits, PolicySet
from tests.gateway_support import make_gateway_env


def verification_events(env):
    return [e.payload for e in env.base.recorder._entries() if e.payload.get("event") in ("EV-18", "EV-19", "EV-20")]


def test_the_verification_retry_bound_comes_from_the_policy_and_exhaustion_is_uncertain_with_evidence(tmp_path):
    env = make_gateway_env(tmp_path, policy=PolicySet(limits=Limits(verification_attempts=2)))
    d = env.approved_operation()
    env.verifier.mode = "unavailable"                    # ready at G7, unavailable after the write
    out = env.run(d.operation_id)
    op = env.op(d.operation_id)
    assert out.state == "UNCERTAIN" and op["uncertain_kind"] == "verification_unavailable"
    assert env.verifier.calls == 2 and env.target.commits == 1               # the bound is the policy's; the write ran once
    events = verification_events(env)
    ev18 = [p for p in events if p["event"] == "EV-18"]
    assert len(ev18) == 1 and ev18[0]["verification_status"] == "unavailable" and ev18[0]["attempts"] == 2
    assert [p for p in events if p["event"] == "EV-19"] == []               # no final-success record exists
    assert [p for p in events if p["event"] == "EV-20"]                      # the uncertainty IS recorded


def test_a_failed_verification_never_repeats_the_execution_or_the_verification(tmp_path):
    env = make_gateway_env(tmp_path)
    d = env.approved_operation()
    env.verifier.mode = "unavailable"
    assert env.run(d.operation_id).state == "UNCERTAIN"
    calls, commits, events = env.verifier.calls, env.target.commits, len(verification_events(env))
    env.verifier.mode = "normal"                         # the verifier recovers; that must not re-open anything
    again = env.run(d.operation_id)
    assert again.outcome == "refused"
    assert env.verifier.calls == calls and env.target.commits == commits == 1
    assert env.op(d.operation_id)["state"] == "UNCERTAIN" and len(verification_events(env)) == events
