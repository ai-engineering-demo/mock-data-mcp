"""The 4 data operations shared by REST and MCP: limits plus structured results/errors.

Every public function returns a plain JSON-safe dict and never raises:
- success: {"ok": True, ...}
- failure: {"ok": False, "error": {"code": str, "message": str}}
"""

import functools
import logging
import math
import threading
from collections.abc import Callable
from datetime import date, time
from decimal import Decimal
from time import perf_counter
from typing import Any

import duckdb

from app import sql_guard
from app.config import settings
from app.db import get_connection, snapshot_metadata

logger = logging.getLogger(__name__)

# Error codes added by this module (sql_guard defines the validation codes).
INVALID_ARGUMENT = "INVALID_ARGUMENT"
QUERY_TIMEOUT = "QUERY_TIMEOUT"
QUERY_ERROR = "QUERY_ERROR"
INTERNAL_ERROR = "INTERNAL_ERROR"

# Single source of descriptions; tests keep docs/data_dictionary.md in sync with it.
TABLE_DESCRIPTIONS: dict[str, str] = {
    "products": "One row per product: identifier, name and category.",
    "sales": (
        "One row per order line (October and November 2026); money values in EUR. "
        "Per line: gross_revenue = quantity * unit_price; "
        "net_revenue = quantity * unit_price - discount_amount - refund_amount. "
        "Totals are sums of the per-line values."
    ),
}
COLUMN_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "products": {
        "product_id": "Product identifier; the key that `sales.product_id` refers to",
        "product_name": "Display name of the product",
        "category": "Product category",
    },
    "sales": {
        "sale_id": "Identifier of the order line",
        "order_id": "Order that the line belongs to",
        "product_id": "Product sold, see `products.product_id`",
        "sale_date": "Date of the sale (`YYYY-MM-DD`)",
        "quantity": "Number of units on the line",
        "unit_price": "List price of one unit, before discount",
        "discount_amount": "Discount for the whole line (not per unit)",
        "refund_amount": (
            "Amount refunded for the whole line (not per unit); "
            "attributed to the original `sale_date`"
        ),
    },
}

# One shared connection: serialize access so the timeout interrupt hits only our query.
_lock = threading.Lock()


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _never_raise(func: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Convert any exception into a structured error result."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            result = func(*args, **kwargs)
            if result["ok"]:
                result.update(snapshot_metadata())
            return result
        except duckdb.InterruptException:
            return _error(
                QUERY_TIMEOUT,
                f"Query stopped after the {settings.query_timeout_s} s time limit",
            )
        except duckdb.Error as exc:
            if settings.data_mode == "portfolio":
                return _error(QUERY_ERROR, "Portfolio query failed. Check the SQL and schema.")
            return _error(QUERY_ERROR, str(exc))
        except Exception as exc:
            if settings.data_mode == "portfolio":
                return _error(INTERNAL_ERROR, "Portfolio data unavailable")
            logger.exception("Unexpected error in %s", func.__name__)
            return _error(INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")

    return wrapper


def _json_value(value: Any) -> Any:
    """Make one DuckDB value JSON-safe: dates as ISO strings, decimals as float."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        # JSON has no inf/nan (e.g. SELECT 1/0 gives inf in DuckDB).
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return str(value)


def _execute(sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Run one statement on the locked connection, interrupting it after the timeout."""
    con = get_connection()
    with _lock:
        timer = threading.Timer(settings.query_timeout_s, con.interrupt)
        timer.start()
        try:
            con.execute(sql)
            columns = [column[0] for column in con.description]
            rows = con.fetchall()
        finally:
            timer.cancel()
    return columns, rows


def _limited_result(sql: str, max_rows: int) -> dict[str, Any]:
    """Run sql wrapped in a LIMIT of max_rows + 1 to detect truncation."""
    # Newlines keep a trailing "-- comment" from swallowing the closing parenthesis.
    body = sql_guard.strip_trailing_semicolons(sql)
    columns, rows = _execute(f"SELECT * FROM (\n{body}\n) AS q LIMIT {max_rows + 1}")
    kept = rows[:max_rows]
    return {
        "ok": True,
        "columns": columns,
        "rows": [[_json_value(value) for value in row] for row in kept],
        "row_count": len(kept),
        "truncated": len(rows) > max_rows,
    }


def _unknown_table(table: Any) -> dict[str, Any] | None:
    if isinstance(table, str) and table in sql_guard.ALLOWED_TABLES:
        return None
    allowed = ", ".join(sorted(sql_guard.ALLOWED_TABLES))
    if settings.data_mode == "portfolio":
        return _error(sql_guard.TABLE_NOT_ALLOWED, f"Unknown table. Use one of: {allowed}")
    return _error(sql_guard.TABLE_NOT_ALLOWED, f"Unknown table {table!r}. Use one of: {allowed}")


LOG_ARGS_MAX_CHARS = 200


def logged_call(
    interface: str, operation: str, func: Callable[..., dict[str, Any]], **kwargs: Any
) -> dict[str, Any]:
    """Call one operation and write one log line (SPEC 3.7); never logs result rows."""
    start = perf_counter()
    result = func(**kwargs)
    status = "ok" if result.get("ok") else result["error"]["code"]
    logger.info(
        "interface=%s operation=%s status=%s duration_ms=%.1f args=%s",
        interface,
        operation,
        status,
        (perf_counter() - start) * 1000,
        repr(kwargs)[:LOG_ARGS_MAX_CHARS],
    )
    return result


@_never_raise
def list_tables() -> dict[str, Any]:
    """List the allowed tables with short descriptions."""
    tables = [
        {"name": name, "description": TABLE_DESCRIPTIONS[name]}
        for name in sorted(sql_guard.ALLOWED_TABLES)
    ]
    return {"ok": True, "tables": tables}


@_never_raise
def get_table_schema(table: str) -> dict[str, Any]:
    """Table description, columns (name, DuckDB type, description) and total row count."""
    if (error := _unknown_table(table)) is not None:
        return error
    _, described = _execute(f"DESCRIBE {table}")
    # DESCRIBE columns: column_name, column_type, null, key, default, extra.
    columns = [
        {"name": name, "type": col_type, "description": COLUMN_DESCRIPTIONS[table].get(name, "")}
        for name, col_type, *_ in described
    ]
    _, count_rows = _execute(f"SELECT count(*) FROM {table}")
    return {
        "ok": True,
        "table": table,
        "description": TABLE_DESCRIPTIONS[table],
        "columns": columns,
        "row_count": count_rows[0][0],
    }


@_never_raise
def get_table_sample(table: str, limit: int = 5) -> dict[str, Any]:
    """First `limit` rows of one table (1..SAMPLE_MAX_ROWS)."""
    if (error := _unknown_table(table)) is not None:
        return error
    maximum = settings.sample_max_rows
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= maximum:
        return _error(
            INVALID_ARGUMENT, f"limit must be an integer from 1 to {maximum}, got {limit!r}"
        )
    return _limited_result(f"SELECT * FROM {table}", limit)


@_never_raise
def execute_readonly_query(sql: str) -> dict[str, Any]:
    """Validate one read-only SELECT and return at most MAX_ROWS rows."""
    if not isinstance(sql, str):
        return _error(INVALID_ARGUMENT, f"sql must be a string, got {type(sql).__name__}")
    guard = sql_guard.validate(sql)
    if not guard.ok:
        if settings.data_mode == "portfolio":
            return _error(guard.code, "Use a read-only SELECT on products and sales.")
        return _error(guard.code, guard.message)
    return _limited_result(sql, settings.max_rows)
