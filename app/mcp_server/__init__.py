"""Phase 4: a read-only MCP server that exposes the Phase 3 diagnostic tools.

The server is a thin adapter over ``app.diagnostics.DiagnosticsService``: it declares the
tool schemas, runs the existing diagnostics and returns their structured results. It adds no
diagnostic logic, no SQL, and no write or recovery capability.

The public names load lazily (PEP 562), so importing ``app.mcp_server.common`` or the Ecommerce server does not import the
simulator server, its provider or the simulation package.
"""

__all__ = ["ServiceProvider", "build_service_from_settings", "create_server", "TOOL_CATALOGUE"]


def __getattr__(name: str):  # PEP 562: lazy exports
    if name in ("ServiceProvider", "build_service_from_settings"):
        from app.mcp_server import provider

        return getattr(provider, name)
    if name in ("create_server", "TOOL_CATALOGUE"):
        from app.mcp_server import server

        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
