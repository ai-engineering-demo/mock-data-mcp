"""Standalone MCP client check against the running container (MAC-04).

Lists the tools, runs one aggregate query and prints row_count and the first rows.

Run: .venv/bin/python scripts/mcp_client_check.py [MCP_URL]
"""

import asyncio
import sys

from mcp import Client

DEFAULT_URL = "http://127.0.0.1:8000/mcp"
FIRST_ROWS = 5
AGGREGATE_SQL = (
    "SELECT strftime(s.sale_date, '%Y-%m') AS month, p.category, "
    "count(*) AS order_lines, "
    "sum(s.quantity * s.unit_price - s.discount_amount - s.refund_amount) AS net_revenue "
    "FROM sales s JOIN products p ON p.product_id = s.product_id "
    "GROUP BY month, p.category ORDER BY month, p.category"
)


async def check(url: str) -> bool:
    """Print the tool list and the query result; return False if the query failed."""
    async with Client(url) as client:
        tools = (await client.list_tools()).tools
        print(f"tools ({len(tools)}): {', '.join(tool.name for tool in tools)}")
        result = await client.call_tool("execute_readonly_query", {"sql": AGGREGATE_SQL})
    data = result.structured_content
    if result.is_error or not data or not data.get("ok"):
        print(f"query failed: {data or result.content}")
        return False
    print(f"row_count: {data['row_count']} (truncated: {data['truncated']})")
    print(f"columns: {data['columns']}")
    for row in data["rows"][:FIRST_ROWS]:
        print(row)
    return True


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    print(f"url: {url}")
    return 0 if asyncio.run(check(url)) else 1


if __name__ == "__main__":
    sys.exit(main())
