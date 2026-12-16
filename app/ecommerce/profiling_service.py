"""Phase 9.5/9.6 proposal layer: the profiling checks behind the same verified, bounded, read-only service plumbing.

``EcommerceProfilingService`` adds six counts-only tools to ``EcommerceDiagnosticsService``; connection verification, the
single time budget, error mapping, cleanup notes and the "never raises" contract are inherited unchanged. These tools are NOT
part of the governed assistant path: the invocation-authorisation tool list, the ``diagnostic_runs`` tool constraint and the
registry still name only the eight approved tools. Enabling these six needs the separate owner approval described in
docs/phase9-registry-proposal.md.
"""

from __future__ import annotations

from app.diagnostics.models import DiagnosticResult, InvalidInput, error_result
from app.diagnostics.models import DIAG_INVALID_INPUT
from app.ecommerce import profiling as pf
from app.ecommerce.service import EcommerceDiagnosticsService


class EcommerceProfilingService(EcommerceDiagnosticsService):
    def check_product_categories(self) -> DiagnosticResult:
        return self._run(pf.GROUP_TOOLS["categories"], {}, pf.CHECKS[pf.GROUP_TOOLS["categories"]])

    def check_order_payment_consistency(self) -> DiagnosticResult:
        return self._run(pf.GROUP_TOOLS["orders_payments"], {}, pf.CHECKS[pf.GROUP_TOOLS["orders_payments"]])

    def check_entity_completeness(self) -> DiagnosticResult:
        return self._run(pf.GROUP_TOOLS["completeness"], {}, pf.CHECKS[pf.GROUP_TOOLS["completeness"]])

    def check_geolocation_consistency(self) -> DiagnosticResult:
        return self._run(pf.GROUP_TOOLS["geolocation"], {}, pf.CHECKS[pf.GROUP_TOOLS["geolocation"]])

    def check_timestamp_anomalies(self) -> DiagnosticResult:
        return self._run(pf.GROUP_TOOLS["timestamps"], {}, pf.CHECKS[pf.GROUP_TOOLS["timestamps"]])

    def summarize_data_quality(self, group: str | None = None) -> DiagnosticResult:
        if group is not None and group not in pf.GROUPS:  # rejected before any connection is opened
            return error_result(pf.SUMMARY_TOOL, DIAG_INVALID_INPUT, f"group must be one of: {', '.join(pf.GROUPS)}.", {"group": group})
        return self._run(pf.SUMMARY_TOOL, {"group": group}, lambda ctx: pf.summarize_data_quality(ctx, group))
