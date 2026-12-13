"""MCP over real Streamable HTTP against a server started in the test (SPEC 6, G1, G3)."""

import asyncio
import json
import socket
import threading
import time
from collections.abc import Generator
from typing import Any

import httpx
import pytest
import uvicorn
from mcp import Client

from app import data_service, sql_guard
from app.main import create_app

HOST = "127.0.0.1"
EXPECTED_TOOLS = {"list_tables", "get_table_schema", "get_table_sample", "execute_readonly_query"}
MAX_DESCRIPTION_WORDS = 80  # SPEC 4
AGGREGATE_SQL = (
    "SELECT p.category, sum(s.quantity * s.unit_price) AS gross_revenue "
    "FROM sales s JOIN products p ON p.product_id = s.product_id "
    "GROUP BY p.category ORDER BY p.category"
)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def base_url() -> Generator[str]:
    """Run the combined app with uvicorn in a background thread on a free local port."""
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(), host=HOST, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://{HOST}:{port}"
    server.should_exit = True
    thread.join(timeout=10)


def list_tools(base_url: str) -> list[Any]:
    async def run() -> list[Any]:
        async with Client(f"{base_url}/mcp") as client:
            return (await client.list_tools()).tools

    return asyncio.run(run())


def call_tool(base_url: str, name: str, arguments: dict[str, Any]) -> Any:
    async def run() -> Any:
        async with Client(f"{base_url}/mcp") as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(run())


def tool_result(base_url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """structured_content of a successful tool call; also checks the text copy matches."""
    result = call_tool(base_url, name, arguments)
    assert result.is_error is False, result
    assert json.loads(result.content[0].text) == result.structured_content
    return result.structured_content


# ---------- tool list ----------

def test_exactly_four_tools(base_url: str) -> None:
    tools = list_tools(base_url)
    assert len(tools) == 4
    assert {tool.name for tool in tools} == EXPECTED_TOOLS


def test_descriptions_are_short(base_url: str) -> None:
    for tool in list_tools(base_url):
        assert tool.description
        assert len(tool.description.split()) < MAX_DESCRIPTION_WORDS, tool.name


def test_typed_arguments(base_url: str) -> None:
    schemas = {tool.name: tool.input_schema for tool in list_tools(base_url)}
    assert schemas["list_tables"].get("properties", {}) == {}
    assert schemas["get_table_schema"]["required"] == ["table"]
    assert schemas["get_table_schema"]["properties"]["table"]["type"] == "string"
    sample = schemas["get_table_sample"]
    assert sample["required"] == ["table"]
    assert sample["properties"]["limit"]["type"] == "integer"
    assert sample["properties"]["limit"]["default"] == 5
    assert schemas["execute_readonly_query"]["required"] == ["sql"]
    assert schemas["execute_readonly_query"]["properties"]["sql"]["type"] == "string"


# ---------- REST and MCP return identical results (G3) ----------

@pytest.mark.parametrize(
    ("tool", "arguments", "method", "path", "request_kwargs"),
    [
        ("execute_readonly_query", {"sql": AGGREGATE_SQL}, "POST", "/query",
         {"json": {"sql": AGGREGATE_SQL}}),
        ("execute_readonly_query", {"sql": "DROP TABLE sales"}, "POST", "/query",
         {"json": {"sql": "DROP TABLE sales"}}),
        ("list_tables", {}, "GET", "/tables", {}),
        ("get_table_schema", {"table": "sales"}, "GET", "/tables/sales/schema", {}),
        ("get_table_sample", {"table": "products", "limit": 3}, "GET",
         "/tables/products/sample", {"params": {"limit": 3}}),
    ],
)
def test_rest_and_mcp_identical(
    base_url: str,
    tool: str,
    arguments: dict[str, Any],
    method: str,
    path: str,
    request_kwargs: dict[str, Any],
) -> None:
    rest_body = httpx.request(method, f"{base_url}{path}", timeout=10, **request_kwargs).json()
    assert tool_result(base_url, tool, arguments) == rest_body


def test_aggregate_query_returns_real_rows(base_url: str) -> None:
    result = tool_result(base_url, "execute_readonly_query", {"sql": AGGREGATE_SQL})
    assert result == data_service.execute_readonly_query(AGGREGATE_SQL)
    assert result["ok"] is True
    assert result["columns"] == ["category", "gross_revenue"]
    assert result["row_count"] == 4


# ---------- errors are returned, not raised ----------

@pytest.mark.parametrize(
    ("tool", "arguments", "code"),
    [
        ("get_table_schema", {"table": "customers"}, sql_guard.TABLE_NOT_ALLOWED),
        ("get_table_sample", {"table": "sales", "limit": 0}, data_service.INVALID_ARGUMENT),
        ("execute_readonly_query", {"sql": "SELECT 1; DROP TABLE sales"},
         sql_guard.MULTIPLE_OR_EMPTY),
    ],
)
def test_tool_errors_are_structured(
    base_url: str, tool: str, arguments: dict[str, Any], code: str
) -> None:
    result = tool_result(base_url, tool, arguments)
    assert result["ok"] is False
    assert result["error"]["code"] == code
