"""The Ecommerce Diagnostics Service (Phase 9.3): a small, closed REST wrapper around the in-process Ecommerce MCP server.

It runs as its OWN process under the dedicated read-only Windows account, from its own release package, with its own strict
configuration. It never imports the main FastAPI application, the approval stores, the governance ledger or any agent code, and
it has exactly two routes (``GET /healthz`` and ``POST /v1/tools/{tool}``). Every call needs mutual TLS AND a valid, unreplayed,
exactly-bound Invocation Authorisation; the database guard is reused unchanged.

Inside this package only RELATIVE imports are used, so the same source runs as ``app.ecommerce_service`` (tests) and as the
top-level ``ecommerce_service`` package of the release wheel.
"""

SERVICE_NAME = "ecommerce-diagnostics"
