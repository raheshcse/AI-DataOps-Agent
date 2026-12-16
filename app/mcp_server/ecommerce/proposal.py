"""Phase 9.6 PROPOSAL server: the six profiling tools over ``EcommerceProfilingService``. Not started by anything.

Nothing launches this: ``python -m app.mcp_server.ecommerce`` still serves exactly the eight approved tools, the agent profile
approves exactly those eight, and the governed route, invocation-authorisation tool list, ``diagnostic_runs`` tool constraint
and the registry are unchanged. This module exists so the six tools are implemented and tested now (strict schemas, closed
enums, unknown-argument rejection, bounded counts-only output, the same worker cap and hard time limit as the approved server)
and can be enabled later by a separately approved change. Only ``summarize_data_quality`` takes an argument, a closed enum.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Callable, Literal

import anyio
from mcp.server import MCPServer
from mcp.types import CallToolResult
from pydantic import Field

from app.ecommerce import profiling as pf
from app.ecommerce.profiling_service import EcommerceProfilingService
from app.ecommerce.target import HARD_LIMIT_MARGIN_SECONDS, MAX_IN_FLIGHT_WORKERS, TOOL_BUDGET_SECONDS, validate_timeouts
from app.mcp_server.common import READ_ONLY, _RejectUnknownArguments
from app.mcp_server.ecommerce.schemas import EcommerceResultModel
from app.mcp_server.ecommerce.server import WorkerGate, _wrap, run_in_worker

logger = logging.getLogger("app.mcp_server.ecommerce.proposal")

PROPOSAL_SERVER_NAME = "dataops-ecommerce-profiling-proposal"
GroupArg = Annotated[Literal[pf.GROUPS], Field(description="Limit the summary to one rule group; omit for all groups.")]  # type: ignore[valid-type]

TOOL_CATALOGUE = {
    pf.GROUP_TOOLS["categories"]: "Products with no category or no translation; translation rows without an English name.",
    pf.GROUP_TOOLS["orders_payments"]: "Order status, review score, payment and item amounts, payments against billed totals.",
    pf.GROUP_TOOLS["completeness"]: "Product attributes and customer or seller location completeness.",
    pf.GROUP_TOOLS["geolocation"]: "Customer and seller postcode prefixes against geolocation; coordinate plausibility.",
    pf.GROUP_TOOLS["timestamps"]: "Out-of-sequence or future timestamps and the order count per purchase month.",
    pf.SUMMARY_TOOL: "Every data-quality rule with counts, severity, classification and recommendation.",
}


def create_profiling_proposal_server(service: EcommerceProfilingService | None = None, *,
                                     hard_limit_seconds: float = TOOL_BUDGET_SECONDS + HARD_LIMIT_MARGIN_SECONDS,
                                     max_in_flight: int = MAX_IN_FLIGHT_WORKERS) -> MCPServer:
    service = service or EcommerceProfilingService()
    validate_timeouts(service.budget_seconds, hard_limit_seconds, HARD_LIMIT_MARGIN_SECONDS)
    gate = WorkerGate(max_in_flight)
    guard = _RejectUnknownArguments()
    server = MCPServer(PROPOSAL_SERVER_NAME, title="DataOps Ecommerce Profiling (proposal, read-only)", version="0.1.0", middleware=[guard],
                       instructions="Read-only, counts-only data-quality profiling of dataops_ecommerce_demo. Proposal only: not enabled.")
    guard.server = server
    server.worker_gate = gate  # type: ignore[attr-defined]

    async def run(name: str, call: Callable[[EcommerceProfilingService], Any]) -> CallToolResult:
        if not gate.try_acquire():
            return _wrap(service.busy_result(name, in_flight=gate.in_flight, capacity=gate.capacity))
        try:
            with anyio.fail_after(hard_limit_seconds):
                return _wrap(await run_in_worker(lambda: call(service), gate))
        except TimeoutError:
            return _wrap(service.timeout_result(name, hard_limit_seconds=hard_limit_seconds))

    def tool(name: str):
        return server.tool(name=name, description=None, annotations=READ_ONLY, structured_output=True)

    @tool(pf.GROUP_TOOLS["categories"])
    async def check_product_categories() -> EcommerceResultModel:
        """Count products with no category, products whose category has no translation, and incomplete translation rows."""
        return await run("check_product_categories", lambda s: s.check_product_categories())

    @tool(pf.GROUP_TOOLS["orders_payments"])
    async def check_order_payment_consistency() -> EcommerceResultModel:
        """Count invalid order statuses and review scores, invalid payment and item amounts, and payment/billing mismatches."""
        return await run("check_order_payment_consistency", lambda s: s.check_order_payment_consistency())

    @tool(pf.GROUP_TOOLS["completeness"])
    async def check_entity_completeness() -> EcommerceResultModel:
        """Count products with missing physical attributes and customers or sellers with missing location fields."""
        return await run("check_entity_completeness", lambda s: s.check_entity_completeness())

    @tool(pf.GROUP_TOOLS["geolocation"])
    async def check_geolocation_consistency() -> EcommerceResultModel:
        """Count customer and seller postcode prefixes with no geolocation row, implausible coordinates and ambiguous prefixes."""
        return await run("check_geolocation_consistency", lambda s: s.check_geolocation_consistency())

    @tool(pf.GROUP_TOOLS["timestamps"])
    async def check_timestamp_anomalies() -> EcommerceResultModel:
        """Count out-of-sequence and future timestamps and report orders per purchase month. Aggregate counts only."""
        return await run("check_timestamp_anomalies", lambda s: s.check_timestamp_anomalies())

    @tool(pf.SUMMARY_TOOL)
    async def summarize_data_quality(group: GroupArg | None = None) -> EcommerceResultModel:
        """Run every data-quality rule (or one group) and return counts with severity, classification and recommendations."""
        return await run("summarize_data_quality", lambda s: s.summarize_data_quality(group))

    return server
