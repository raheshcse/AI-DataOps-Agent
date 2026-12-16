"""Phase 3: read-only DataOps diagnostic tools returning structured, evidence-based results.

The result models are imported eagerly. ``DiagnosticsService`` and ``TOOL_NAMES`` (the simulator diagnostics, with its tools and
the simulation package) load on first use, so importing a light module such as ``app.diagnostics.models`` does not pull them in.
"""

from app.diagnostics.models import DiagnosticReport, DiagnosticResult

__all__ = ["DiagnosticReport", "DiagnosticResult", "DiagnosticsService", "TOOL_NAMES"]


def __getattr__(name: str):  # PEP 562: lazy exports
    if name in ("DiagnosticsService", "TOOL_NAMES"):
        from app.diagnostics import service

        return getattr(service, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
