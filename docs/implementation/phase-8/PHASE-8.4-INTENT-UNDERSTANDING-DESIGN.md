# Phase 8.4: Intent Understanding Design

## Catalogue
The model chooses only from the existing intents (help, pipelines, runs, quality, incidents, incident, investigate, report, operations, operation, approvals, governance, ledger, environments) plus four non-dispatching outcomes: `unsupported_action`, `unsupported_sql`, `answer_from_previous`, `unknown`.

## Decision order (`classifier.py`)
1. **Screen** (SQL, commands/code/URLs, change requests) ⇒ refuse; no model.
2. **Anchor**: the deterministic router already understands it ⇒ keep that answer.
3. **Context** reference ⇒ resolve or ask (no model).
4. **Injection markers** ⇒ deterministic result only; the model never sees the message.
5. **Model classification** (only if ready, enabled for classification, within budget) ⇒ strict JSON ⇒ pydantic validation ⇒ semantic validation.
6. Any failure ⇒ the deterministic result with a recorded fallback reason.

## Semantic validation of a model result
* Identifier: must be backend-listed (case-insensitive) **and** appear in the message (or, for a reference, in the focus). Otherwise ⇒ clarifying question.
* `investigate`: needs the literal identifier **and** an investigative verb in the user's words; otherwise ⇒ "do you want me to start an investigation?" and nothing starts.
* `unsupported_action` / `unsupported_sql` ⇒ refusal.
* `answer_from_previous` ⇒ needs a stored digest, else a question; answered from the digest (optionally explained).
* `unknown` ⇒ deterministic fallback. The model's own "needs clarification" flag is advisory.

## Ambiguity
A clarification is a normal reply (`clarify` intent), never a guess and never counted as a dispatch.

## Grounded explanation (`explain.py`)
Evidence = numbered items (`E1…`) built from the digest. The model must return `observed` / `derived` / `hypotheses` / `recommendations` / `missing_evidence` / `insufficient_evidence`. Validation rejects: an observation or derivation with no citation; a citation not in the evidence; a hypothesis without hedging or with certainty language; a recommendation containing an action verb; an answer with no substance. A rejection shows the data instead and says an explanation was not shown. Rendered with an "AI-generated, secondary to the platform's records" notice and the cited evidence.

## Known limits
Messages the router already misroutes (for example "what did the last scan of INC-1002 find" → incident, "is the audit trail intact" → ledger) stay as they are, because anchors are never overridden: that is the price of determinism. Citation validity proves a claim *points at* evidence, not that it *means* what the evidence says.

## Decision order (corrected)
1. Safety screening (refuse), and an expired-context reference gets a clarification.
2. **Context follow-up**: when the message holds a reference marker and no other subject, resolve it against the session context. A resolved item gives a deterministic decision (`context_used`); an ambiguous or unavailable one gives a clarification question.
3. Deterministic anchor: a non-UNKNOWN keyword route is used as is.
4. Injection markers.
5. Model classification, only when everything above leaves UNKNOWN.
