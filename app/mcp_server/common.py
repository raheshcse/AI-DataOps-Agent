"""Shared, simulator-free MCP helpers.

Both the simulator diagnostics MCP server (``app.mcp_server.server``) and the Ecommerce MCP server
(``app.mcp_server.ecommerce.server``) use these two definitions. They live here so that the Ecommerce server, and the
isolated Ecommerce Diagnostics Service release that imports it, do not have to import the simulator server (and through it
the simulator, its tools and its provider). The code is moved unchanged; ``app.mcp_server.server`` re-exports both names.
"""

from typing import Any

from mcp.server import MCPServer
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.types import CallToolResult, TextContent, ToolAnnotations

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


class _RejectUnknownArguments:
    """The SDK silently drops arguments a tool does not declare. Tell the caller instead, so a model
    that believes it passed (say) a SQL statement is not left thinking it was used."""

    def __init__(self) -> None:
        self.server: MCPServer | None = None

    async def __call__(self, ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        params = ctx.params or {}
        arguments = params.get("arguments")
        if ctx.method == "tools/call" and isinstance(arguments, dict) and self.server is not None:
            declared = next((t for t in await self.server.list_tools() if t.name == params.get("name")), None)
            if declared is not None:
                allowed = set((declared.input_schema or {}).get("properties", {}))
                unknown = sorted(set(arguments) - allowed)
                if unknown:
                    shown = ", ".join(repr(str(k))[1:-1][:40] for k in unknown[:5])
                    message = (f"Tool {declared.name} does not accept argument(s): {shown}. "
                               f"Accepted: {', '.join(sorted(allowed)) or 'none'}.")
                    return CallToolResult(content=[TextContent(text=message)], is_error=True)
        return await call_next(ctx)
