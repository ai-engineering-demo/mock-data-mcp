"""SQL guard rules from SPEC 3.4: allowed queries and every rejection code."""

import pytest

from app import sql_guard
from app.sql_guard import validate

VALID_QUERIES = [
    "SELECT * FROM sales",
    "SELECT product_id, category FROM products WHERE category = 'Office';",
    "WITH monthly AS (SELECT date_trunc('month', sale_date) AS month, quantity FROM sales) "
    "SELECT month, sum(quantity) FROM monthly GROUP BY month",
    "SELECT p.category, s.quantity FROM sales AS s "
    "JOIN products AS p ON p.product_id = s.product_id",
    "SELECT p.category, sum(s.quantity * s.unit_price) AS gross_revenue FROM sales s "
    "JOIN products p ON p.product_id = s.product_id GROUP BY p.category ORDER BY 2 DESC",
    "SELECT product_id FROM sales UNION SELECT product_id FROM products",
    'SELECT count(*) FROM "sales"',
    "SELECT count(*) FROM SALES -- trailing comment",
    "SELECT count(*) FROM sales; -- comment after the terminator",
    "WITH c AS (SELECT * FROM sales) SELECT * FROM (SELECT * FROM c) t",
    "WITH a AS (SELECT * FROM sales), b AS (SELECT * FROM a) SELECT * FROM b",
]

WRITE_OR_ADMIN_STATEMENTS = [
    "INSERT INTO sales (sale_id) VALUES ('S9999')",
    "UPDATE sales SET quantity = 0",
    "DELETE FROM sales",
    "DROP TABLE sales",
    "CREATE TABLE x (a INTEGER)",
    "ATTACH 'other.duckdb' AS other",
    "COPY sales TO 'out.csv'",
    "PRAGMA database_list",
    "SET threads = 1",
]

FILE_OR_FUNCTION_SOURCES = [
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_parquet('data.parquet')",
    "SELECT * FROM read_csv_auto('x.csv')",
    "SELECT * FROM read_text('/etc/hostname')",
    "SELECT * FROM 'https://example.com/a.parquet'",
    "SELECT * FROM 'data.csv'",
    'SELECT * FROM "data.csv"',
    "SELECT * FROM sales WHERE sale_id IN (SELECT * FROM read_csv('x.csv'))",
    "SELECT read_csv('x.csv')",
    "SELECT * FROM range(10)",
    "SELECT * FROM duckdb_settings()",
    "SELECT * FROM unnest([1, 2, 3])",
    "SELECT * FROM unnest([1, 2]) AS t(x)",
    "SELECT * FROM products, LATERAL unnest([1, 2])",
    "SELECT * FROM products JOIN unnest([1]) AS u ON true",
    "SELECT * FROM products, unnest([1, 2])",
]

UNKNOWN_TABLES = [
    "SELECT * FROM customers",
    "SELECT * FROM duckdb_tables",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM main.sales",
    "WITH c AS (SELECT * FROM sales) SELECT * FROM c JOIN orders o ON o.id = c.order_id",
    # A CTE defined inside a subquery is not visible outside it.
    "SELECT * FROM (WITH c AS (SELECT * FROM sales) SELECT * FROM c) t JOIN c ON true",
]


@pytest.mark.parametrize("sql", VALID_QUERIES)
def test_valid_queries_pass(sql: str) -> None:
    result = validate(sql)
    assert result.ok, result
    assert result.code == sql_guard.OK


@pytest.mark.parametrize("sql", WRITE_OR_ADMIN_STATEMENTS)
def test_write_and_admin_statements_rejected(sql: str) -> None:
    result = validate(sql)
    assert not result.ok
    assert result.code == sql_guard.NOT_READ_ONLY


@pytest.mark.parametrize(
    "sql",
    [
        "WITH x AS (DELETE FROM sales RETURNING *) SELECT * FROM x",
        "WITH x AS (INSERT INTO sales (sale_id) VALUES ('S9') RETURNING *) SELECT * FROM x",
        "WITH x AS (UPDATE sales SET quantity = 0 RETURNING *) SELECT * FROM x",
        "SELECT * FROM sales WHERE sale_id IN "
        "(WITH d AS (DELETE FROM sales RETURNING sale_id) SELECT sale_id FROM d)",
    ],
)
def test_writes_nested_in_select_rejected(sql: str) -> None:
    result = validate(sql)
    assert not result.ok
    assert result.code == sql_guard.NOT_READ_ONLY


@pytest.mark.parametrize(
    "sql",
    ["SELECT 1; DROP TABLE sales", "SELECT 1; SELECT 2", "", ";", "  ;  ;", "-- only a comment"],
)
def test_multiple_or_empty_statements_rejected(sql: str) -> None:
    result = validate(sql)
    assert not result.ok
    assert result.code == sql_guard.MULTIPLE_OR_EMPTY


@pytest.mark.parametrize("sql", FILE_OR_FUNCTION_SOURCES)
def test_file_url_and_table_functions_rejected(sql: str) -> None:
    result = validate(sql)
    assert not result.ok
    assert result.code == sql_guard.FUNCTION_NOT_ALLOWED


@pytest.mark.parametrize("sql", UNKNOWN_TABLES)
def test_unknown_tables_rejected(sql: str) -> None:
    result = validate(sql)
    assert not result.ok
    assert result.code == sql_guard.TABLE_NOT_ALLOWED


@pytest.mark.parametrize("sql", ["SELECT (", "SELECT 'unterminated"])
def test_parse_errors_reported(sql: str) -> None:
    result = validate(sql)
    assert not result.ok
    assert result.code == sql_guard.PARSE_ERROR
    assert result.message
    assert "\x1b[" not in result.message  # no terminal escape codes


def test_parse_error_message_has_location() -> None:
    result = validate("SELECT (")
    assert "line 1, col 8" in result.message


@pytest.mark.parametrize(
    ("sql", "body"),
    [
        ("SELECT 1", "SELECT 1"),
        ("SELECT 1;", "SELECT 1"),
        ("SELECT 1 ;; -- note", "SELECT 1 "),
        ("SELECT ';' AS s;", "SELECT ';' AS s"),
        ("SELECT 1 -- no terminator;", "SELECT 1 -- no terminator;"),
    ],
)
def test_strip_trailing_semicolons(sql: str, body: str) -> None:
    assert sql_guard.strip_trailing_semicolons(sql) == body
