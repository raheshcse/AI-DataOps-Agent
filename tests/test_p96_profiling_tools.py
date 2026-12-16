"""Phase 9.6: the six proposed profiling MCP tools: strict schemas, closed enums, bounded counts-only output, not enabled anywhere."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from mcp import Client

from app.agent.profiles import ECOMMERCE_PROFILE
from app.ecommerce import profiling as pf
from app.mcp_server.ecommerce.proposal import TOOL_CATALOGUE, create_profiling_proposal_server
from app.mcp_server.ecommerce.server import TOOL_CATALOGUE as APPROVED
from tests.ecommerce_support import sqlite_connect
from tests.p95_support import EXPECTED, NOW, SECRETS, dirty_db

ROOT = Path(__file__).resolve().parents[1]


def run(coro):
    return asyncio.run(coro)


def server(**kw):
    from app.ecommerce.profiling_service import EcommerceProfilingService
    return create_profiling_proposal_server(EcommerceProfilingService(connect=sqlite_connect(dirty_db(), **kw), clock=lambda: NOW))


def tools(srv):
    async def go():
        async with Client(srv) as c:
            return (await c.list_tools()).tools
    return {t.name: t for t in run(go())}


def call(srv, name, arguments=None):
    async def go():
        async with Client(srv) as c:
            return await c.call_tool(name, arguments or {})
    return run(go())


def test_exactly_the_six_proposed_tools_and_none_overlaps_the_approved_eight():
    listed = tools(server())
    assert set(listed) == set(pf.PROPOSED_TOOLS) == set(TOOL_CATALOGUE) and len(listed) == 6
    assert not set(listed) & set(APPROVED)


def test_every_tool_is_read_only_with_a_strict_schema_and_no_sql_or_database_argument():
    for name, tool in tools(server()).items():
        assert tool.annotations.read_only_hint is True and not tool.annotations.destructive_hint and tool.annotations.open_world_hint is False
        Draft202012Validator.check_schema(tool.input_schema)
        assert set(tool.input_schema.get("properties", {})) <= {"group"}, name
        assert tool.input_schema.get("required", []) == []
    group = tools(server())["summarize_data_quality"].input_schema["properties"]["group"]
    enum = group.get("enum") or [o for part in group.get("anyOf", []) for o in part.get("enum", [])]
    assert set(enum) == set(pf.GROUPS)


@pytest.mark.parametrize("name,args", [("check_product_categories", {"sql": "select 1"}), ("check_product_categories", {"database": "dataops_sim"}),
                                       ("summarize_data_quality", {"group": "x; DROP TABLE y"}), ("summarize_data_quality", {"table": "ecom_orders"}),
                                       ("summarize_data_quality", {"group": ["categories"]})])
def test_unknown_or_invalid_arguments_are_rejected_before_any_diagnostic_runs(name, args):
    recorded: list = []
    from app.ecommerce.profiling_service import EcommerceProfilingService
    srv = create_profiling_proposal_server(EcommerceProfilingService(connect=sqlite_connect(dirty_db(), record=recorded), clock=lambda: NOW))
    result = call(srv, name, args)
    assert result.is_error and recorded == []                                         # not even a connection was opened


def test_a_tool_call_returns_structured_counts_equal_to_the_oracle():
    result = call(server(), "summarize_data_quality")
    data = result.structured_content
    assert not result.is_error or data["status"] in {"error"}
    assert {e["rule_id"]: e["affected_count"] for e in data["evidence"] if e["type"] == "business_rule"} == EXPECTED
    blob = json.dumps(data)
    for secret in SECRETS:
        assert secret not in blob


@pytest.mark.parametrize("group", pf.GROUPS)
def test_the_group_argument_narrows_the_summary(group):
    data = call(server(), "summarize_data_quality", {"group": group}).structured_content
    assert {e["rule_id"] for e in data["evidence"] if e["type"] == "business_rule"} == {r.id for r in pf.rules_for(group)}


def test_output_is_bounded():
    data = call(server(), "summarize_data_quality").structured_content
    assert len(json.dumps(data)) < 60_000 and len(data["evidence"]) <= len(pf.RULES) + 6


def test_the_proposal_is_not_wired_to_anything():
    assert set(ECOMMERCE_PROFILE.approved_tools) == set(APPROVED) and not set(ECOMMERCE_PROFILE.approved_tools) & set(pf.PROPOSED_TOOLS)
    for rel in ("app/mcp_server/ecommerce/__main__.py", "app/mcp_server/ecommerce/server.py", "app/ecommerce_service/runtime.py",
                "app/ecommerce_service/app.py", "app/agent/profiles.py", "app/main.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "profiling_service" not in text and "create_profiling_proposal_server" not in text, rel


def test_the_release_package_does_not_contain_the_proposal():
    text = (ROOT / "scripts" / "build_ecommerce_service_release.py").read_text(encoding="utf-8")
    assert "proposal" not in text and "profiling" not in text
