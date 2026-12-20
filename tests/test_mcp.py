"""MCP over real Streamable HTTP against a server started in the test (SPEC 6, G1, G3)."""

import asyncio
import json
import socket
import threading
import time
from collections.abc import Generator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import duckdb
import httpx
import pytest
import uvicorn
from mcp import Client

from app import data_service, db, sql_guard
from app.main import create_app
from scripts.publish_batch import publish_batch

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


def test_portfolio_mcp_and_rest(base_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise all four tools on the same connection, including a change on disk."""
    batch, published = publish_batch(db.SEED_DIR, tmp_path)
    assert published
    config = replace(db.settings, data_mode="portfolio", portfolio_dir=tmp_path)
    monkeypatch.setattr(db, "settings", config)
    monkeypatch.setattr(data_service, "settings", config)
    monkeypatch.setattr(db, "_connection", None)
    monkeypatch.setattr(db, "_version", None)
    sql = "SELECT sale_id FROM sales GROUP BY sale_id HAVING COUNT(*) > 1"
    with closing(db.get_connection()) as con, httpx.Client(base_url=base_url) as rest:
        newer, ok = publish_batch(db.SEED_DIR, tmp_path)
        assert ok and newer != batch
        assert {tool.name for tool in list_tools(base_url)} == EXPECTED_TOOLS
        calls = [
            ("list_tables", {}, rest.get("/tables")),
            ("get_table_schema", {"table": "sales"}, rest.get("/tables/sales/schema")),
            ("get_table_sample", {"table": "sales"}, rest.get("/tables/sales/sample")),
            ("execute_readonly_query", {"sql": sql}, rest.post("/query", json={"sql": sql})),
        ]
        for tool, args, response in calls:
            result = tool_result(base_url, tool, args)
            assert result == response.json()
            assert result["ok"] and result["data_mode"] == "portfolio"
            assert result["data_version"] == batch.name
            assert str(tmp_path) not in json.dumps(result)
        assert calls[-1][2].json()["rows"] == []
        for forbidden in (
            "DELETE FROM sales",
            "SELECT * FROM read_csv('https://example.invalid/data.csv')",
            f"SELECT * FROM read_json('{batch / 'excluded.json'}')",
        ):
            result = tool_result(base_url, "execute_readonly_query", {"sql": forbidden})
            assert not result["ok"]
            assert str(tmp_path) not in json.dumps(result)
        with pytest.raises(duckdb.Error):
            con.execute("DELETE FROM sales")
    new_connection, version = db.open_snapshot(tmp_path)
    new_connection.close()
    assert version == newer.name
