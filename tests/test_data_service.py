"""data_service results, limits and error handling on the real seed data (SPEC 3.4-3.6)."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import pytest

from app import data_service, db, sql_guard
from app.config import settings

ROOT = Path(__file__).resolve().parents[1]
SEED_DIR = ROOT / "data" / "seed"
DATA_DICTIONARY = ROOT / "docs" / "data_dictionary.md"

# Large enough to exceed MAX_ROWS: sales has ~300 rows, so the cross join has ~90,000.
HUGE_QUERY = "SELECT a.sale_id, b.sale_id AS other_id FROM sales a CROSS JOIN sales b"
# Cross join of four copies (~8e9 rows) so the aggregate runs longer than the timeout.
SLOW_QUERY = (
    "SELECT sum(a.quantity * b.quantity * c.quantity * d.quantity) "
    "FROM sales a, sales b, sales c, sales d"
)


def assert_error(result: dict[str, Any], code: str) -> None:
    assert result["ok"] is False, result
    assert result["error"]["code"] == code, result
    assert isinstance(result["error"]["message"], str) and result["error"]["message"]


def assert_json_safe(result: dict[str, Any]) -> None:
    json.dumps(result, allow_nan=False)


@pytest.fixture(scope="module")
def seed_sales() -> pd.DataFrame:
    return pd.read_csv(SEED_DIR / "sales.csv").drop_duplicates()


# ---------- valid queries ----------

def test_select_returns_real_rows(seed_sales: pd.DataFrame) -> None:
    result = data_service.execute_readonly_query("SELECT count(*) AS n FROM sales")
    assert result == {
        "ok": True,
        **db.snapshot_metadata(),
        "columns": ["n"],
        "rows": [[len(seed_sales)]],
        "row_count": 1,
        "truncated": False,
    }


def test_join_group_by_matches_pandas(seed_sales: pd.DataFrame) -> None:
    products = pd.read_csv(SEED_DIR / "products.csv")
    merged = seed_sales.merge(products, on="product_id")
    expected = (merged["quantity"] * merged["unit_price"]).groupby(merged["category"]).sum()

    result = data_service.execute_readonly_query(
        "SELECT p.category, sum(s.quantity * s.unit_price) AS gross_revenue "
        "FROM sales s JOIN products p ON p.product_id = s.product_id "
        "GROUP BY p.category ORDER BY p.category"
    )
    assert result["ok"] is True
    assert result["columns"] == ["category", "gross_revenue"]
    assert [row[0] for row in result["rows"]] == sorted(expected.index)
    for category, gross in result["rows"]:
        assert isinstance(gross, float)
        assert gross == pytest.approx(expected[category])


def test_with_query(seed_sales: pd.DataFrame) -> None:
    result = data_service.execute_readonly_query(
        "WITH per_product AS "
        "(SELECT product_id, sum(quantity) AS units FROM sales GROUP BY product_id) "
        "SELECT count(*) AS products_sold FROM per_product"
    )
    assert result["ok"] is True
    assert result["rows"] == [[seed_sales["product_id"].nunique()]]


def test_values_are_json_safe() -> None:
    result = data_service.execute_readonly_query(
        "SELECT sale_date, unit_price, quantity, 1/0 AS ratio FROM sales ORDER BY sale_id LIMIT 1"
    )
    assert result["ok"] is True
    sale_date, unit_price, quantity, ratio = result["rows"][0]
    assert isinstance(sale_date, str) and len(sale_date) == 10  # ISO YYYY-MM-DD
    assert isinstance(unit_price, float)
    assert isinstance(quantity, int)
    assert ratio == "inf"
    assert_json_safe(result)


def test_order_by_inside_query_is_kept() -> None:
    result = data_service.execute_readonly_query(
        "SELECT sale_id FROM sales ORDER BY sale_id DESC; -- newest first"
    )
    ids = [row[0] for row in result["rows"]]
    assert ids == sorted(ids, reverse=True)


# ---------- limits ----------

def test_result_over_max_rows_is_truncated() -> None:
    result = data_service.execute_readonly_query(HUGE_QUERY)
    assert result["ok"] is True
    assert result["truncated"] is True
    assert result["row_count"] == settings.max_rows
    assert len(result["rows"]) == settings.max_rows


def test_result_under_max_rows_is_not_truncated(seed_sales: pd.DataFrame) -> None:
    result = data_service.execute_readonly_query("SELECT * FROM sales")
    assert result["truncated"] is False
    assert result["row_count"] == len(seed_sales)


def test_slow_query_times_out_and_connection_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data_service, "settings", dataclasses.replace(settings, query_timeout_s=1))
    assert_error(data_service.execute_readonly_query(SLOW_QUERY), data_service.QUERY_TIMEOUT)
    assert data_service.execute_readonly_query("SELECT 1 AS one")["rows"] == [[1]]


# ---------- rejections through the service ----------

@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("INSERT INTO sales (sale_id) VALUES ('S9999')", sql_guard.NOT_READ_ONLY),
        ("UPDATE sales SET quantity = 0", sql_guard.NOT_READ_ONLY),
        ("DELETE FROM sales", sql_guard.NOT_READ_ONLY),
        ("DROP TABLE sales", sql_guard.NOT_READ_ONLY),
        ("CREATE TABLE x (a INTEGER)", sql_guard.NOT_READ_ONLY),
        ("ATTACH 'other.duckdb' AS other", sql_guard.NOT_READ_ONLY),
        ("COPY sales TO 'out.csv'", sql_guard.NOT_READ_ONLY),
        ("PRAGMA database_list", sql_guard.NOT_READ_ONLY),
        ("SET threads = 1", sql_guard.NOT_READ_ONLY),
        ("WITH x AS (DELETE FROM sales RETURNING *) SELECT * FROM x", sql_guard.NOT_READ_ONLY),
        ("SELECT 1; DROP TABLE sales", sql_guard.MULTIPLE_OR_EMPTY),
        ("", sql_guard.MULTIPLE_OR_EMPTY),
        ("SELECT * FROM read_csv('/etc/passwd')", sql_guard.FUNCTION_NOT_ALLOWED),
        ("SELECT * FROM read_parquet('data.parquet')", sql_guard.FUNCTION_NOT_ALLOWED),
        ("SELECT * FROM 'https://example.com/a.parquet'", sql_guard.FUNCTION_NOT_ALLOWED),
        ("SELECT * FROM customers", sql_guard.TABLE_NOT_ALLOWED),
        ("SELECT (", sql_guard.PARSE_ERROR),
    ],
)
def test_rejected_queries(sql: str, code: str) -> None:
    result = data_service.execute_readonly_query(sql)
    assert_error(result, code)
    assert set(result) == {"ok", "error"}


def test_table_unchanged_after_rejected_writes(seed_sales: pd.DataFrame) -> None:
    for sql in ["DELETE FROM sales", "DROP TABLE sales", "SELECT 1; DELETE FROM sales"]:
        data_service.execute_readonly_query(sql)
    assert data_service.get_table_schema("sales")["row_count"] == len(seed_sales)


# ---------- database isolation (second layer, without the guard) ----------

@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE x (a INTEGER)",
        "DELETE FROM sales",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SET enable_external_access = true",
        "SET lock_configuration = false",
    ],
)
def test_connection_itself_blocks_writes_files_and_settings(sql: str) -> None:
    with pytest.raises(duckdb.Error):
        db.get_connection().execute(sql)


# ---------- list, schema, sample ----------

def test_list_tables() -> None:
    result = data_service.list_tables()
    assert result["ok"] is True
    assert [table["name"] for table in result["tables"]] == ["products", "sales"]
    assert all(table["description"] for table in result["tables"])


def test_schema_types_and_row_count(seed_sales: pd.DataFrame) -> None:
    result = data_service.get_table_schema("sales")
    assert result["ok"] is True
    assert result["table"] == "sales"
    assert result["description"] == data_service.TABLE_DESCRIPTIONS["sales"]
    assert result["row_count"] == len(seed_sales)
    columns = [(c["name"], c["type"]) for c in result["columns"]]
    assert columns == list(db.COLUMN_TYPES["sales"].items())
    assert all(c["description"] for c in result["columns"])


def test_sample_respects_limit() -> None:
    result = data_service.get_table_sample("products", limit=3)
    assert result["ok"] is True
    assert result["columns"] == list(db.COLUMN_TYPES["products"])
    assert result["row_count"] == 3
    assert result["truncated"] is True


@pytest.mark.parametrize("table", ["customers", "SALES", "sales; DROP TABLE sales", "", None])
def test_unknown_table_in_schema_and_sample(table: Any) -> None:
    assert_error(data_service.get_table_schema(table), sql_guard.TABLE_NOT_ALLOWED)
    assert_error(data_service.get_table_sample(table), sql_guard.TABLE_NOT_ALLOWED)


@pytest.mark.parametrize("limit", [0, -1, settings.sample_max_rows + 1, "5", 2.5, True, None])
def test_sample_rejects_bad_limit(limit: Any) -> None:
    assert_error(data_service.get_table_sample("sales", limit=limit), data_service.INVALID_ARGUMENT)


# ---------- error results never raise ----------

@pytest.mark.parametrize("sql", [None, 123, ["SELECT 1"]])
def test_non_string_sql_returns_error(sql: Any) -> None:
    assert_error(data_service.execute_readonly_query(sql), data_service.INVALID_ARGUMENT)


def test_database_error_is_returned() -> None:
    result = data_service.execute_readonly_query(
        "SELECT * FROM sales WHERE sale_date = 'not a date'"
    )
    assert_error(result, data_service.QUERY_ERROR)


def test_unexpected_exception_is_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise RuntimeError("connection lost")

    monkeypatch.setattr(data_service, "get_connection", broken)
    for result in [
        data_service.execute_readonly_query("SELECT 1"),
        data_service.get_table_schema("sales"),
        data_service.get_table_sample("sales"),
    ]:
        assert_error(result, data_service.INTERNAL_ERROR)
        assert "connection lost" not in result["error"]["message"]


# ---------- descriptions stay in sync with docs/data_dictionary.md ----------

def dictionary_rows(table: str) -> list[tuple[str, str, str]]:
    """(column, type, meaning) rows of the markdown table under '## Table `<table>`'."""
    section = DATA_DICTIONARY.read_text().split(f"## Table `{table}`")[1].split("\n## ")[0]
    rows = []
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 4 and cells[0].startswith("`"):
            rows.append((cells[0].strip("`"), cells[1], cells[2]))
    return rows


@pytest.mark.parametrize("table", ["products", "sales"])
def test_descriptions_match_data_dictionary(table: str) -> None:
    expected = [
        (name, col_type, data_service.COLUMN_DESCRIPTIONS[table][name])
        for name, col_type in db.COLUMN_TYPES[table].items()
    ]
    assert dictionary_rows(table) == expected


def dictionary_measures() -> dict[str, str]:
    """{measure: formula} rows of the markdown table under '## Revenue measures'."""
    section = DATA_DICTIONARY.read_text().split("## Revenue measures")[1].split("\n## ")[0]
    measures = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`"):
            measures[cells[0].strip("`")] = cells[2].strip("`")
    return measures


def test_revenue_formulas_match_data_dictionary() -> None:
    measures = dictionary_measures()
    assert set(measures) == {"gross_revenue", "net_revenue"}
    for measure, formula in measures.items():
        assert f"{measure} = {formula}" in data_service.TABLE_DESCRIPTIONS["sales"]
