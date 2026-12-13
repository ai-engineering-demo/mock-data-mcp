"""MCP tools that call data_service (SPEC 3.4 mcp_server.py, constraint G1).

Tools are sync functions; the MCP SDK runs sync tools on a worker thread
(mcp/server/mcpserver/utilities/func_metadata.py), so a slow query does not block the event loop.
Every tool returns `dict[str, Any]` so the result also arrives as structured_content
(verified_facts B.5).
"""

from typing import Any

from mcp.server.mcpserver import MCPServer

from app import data_service
from app.config import settings

INTERFACE = "mcp"
SERVER_NAME = "mock-data-platform"

LIST_TABLES_DESCRIPTION = (
    "List the tables you can query (products, sales) with a description of each "
    "(grain, currency, revenue formulas). "
    "No arguments. Start here, then call get_table_schema. "
    'Example result: {"ok": true, "tables": [{"name": "products", "description": "..."}]}'
)
GET_TABLE_SCHEMA_DESCRIPTION = (
    "Describe one table: what one row means and the revenue formulas, every column with "
    "its DuckDB type and meaning, plus the total row count. Allowed tables: products, "
    "sales; any other name returns error code TABLE_NOT_ALLOWED. "
    'Example: get_table_schema(table="sales")'
)


def _sample_description() -> str:
    return (
        "Return the first rows of one table to see real values. "
        f"limit must be an integer from 1 to {settings.sample_max_rows} (default 5), "
        "otherwise error code INVALID_ARGUMENT. Allowed tables: products, sales. "
        "Result fields: columns, rows, row_count, truncated (true if the table has more rows). "
        'Example: get_table_sample(table="products", limit=3)'
    )


def _query_description() -> str:
    return (
        "Run one read-only DuckDB SQL query (SELECT or WITH ... SELECT) on the tables "
        f"products and sales. Returns at most {settings.max_rows} rows; truncated=true means "
        "rows were cut, so aggregate in SQL. Queries stop after "
        f"{settings.query_timeout_s} s. Writes, several statements, other tables and "
        "file/URL functions return an error code and message. Example: SELECT p.category, "
        "SUM(s.quantity * s.unit_price) AS gross_revenue FROM sales s "
        "JOIN products p ON p.product_id = s.product_id GROUP BY p.category"
    )


def create_mcp_server() -> MCPServer:
    """Build a new server with the 4 tools (session_manager.run() works once per instance)."""
    server = MCPServer(name=SERVER_NAME)

    @server.tool(description=LIST_TABLES_DESCRIPTION)
    def list_tables() -> dict[str, Any]:
        return data_service.logged_call(INTERFACE, "list_tables", data_service.list_tables)

    @server.tool(description=GET_TABLE_SCHEMA_DESCRIPTION)
    def get_table_schema(table: str) -> dict[str, Any]:
        return data_service.logged_call(
            INTERFACE, "get_table_schema", data_service.get_table_schema, table=table
        )

    @server.tool(description=_sample_description())
    def get_table_sample(table: str, limit: int = 5) -> dict[str, Any]:
        return data_service.logged_call(
            INTERFACE, "get_table_sample", data_service.get_table_sample, table=table, limit=limit
        )

    @server.tool(description=_query_description())
    def execute_readonly_query(sql: str) -> dict[str, Any]:
        return data_service.logged_call(
            INTERFACE, "execute_readonly_query", data_service.execute_readonly_query, sql=sql
        )

    return server
