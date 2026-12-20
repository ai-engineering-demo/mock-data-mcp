"""REST routes through the combined app, in-process (SPEC 3.4 rest.py, MAC-03)."""

from collections.abc import Generator
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import data_service, sql_guard
from app.config import settings
from app.main import create_app

SEED_DIR = Path(__file__).resolve().parents[1] / "data" / "seed"

MONTHLY_NET_SQL = (
    "SELECT strftime(sale_date, '%Y-%m') AS month, "
    "sum(quantity * unit_price - discount_amount - refund_amount) AS net_revenue "
    "FROM sales GROUP BY month ORDER BY month"
)


@pytest.fixture(scope="module")
def client() -> Generator[TestClient]:
    # The context manager runs the lifespan (snapshot pinning + MCP session manager).
    with TestClient(create_app()) as test_client:
        yield test_client


def assert_error(body: dict[str, Any], code: str) -> None:
    assert body["ok"] is False, body
    assert body["error"]["code"] == code, body
    assert body["error"]["message"]


def test_health(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_tables(client: TestClient) -> None:
    response = client.get("/tables")
    assert response.status_code == 200
    assert response.json() == data_service.list_tables()


def test_schema(client: TestClient) -> None:
    response = client.get("/tables/sales/schema")
    assert response.status_code == 200
    assert response.json() == data_service.get_table_schema("sales")


def test_sample(client: TestClient) -> None:
    response = client.get("/tables/products/sample", params={"limit": 3})
    assert response.status_code == 200
    body = response.json()
    assert body == data_service.get_table_sample("products", limit=3)
    assert body["row_count"] == 3


def test_sample_default_limit(client: TestClient) -> None:
    assert client.get("/tables/sales/sample").json()["row_count"] == 5


def test_aggregate_query_matches_pandas(client: TestClient) -> None:
    sales = pd.read_csv(SEED_DIR / "sales.csv", parse_dates=["sale_date"]).drop_duplicates()
    net = sales["quantity"] * sales["unit_price"] - sales["discount_amount"] - sales["refund_amount"]
    expected = net.groupby(sales["sale_date"].dt.strftime("%Y-%m")).sum()

    response = client.post("/query", json={"sql": MONTHLY_NET_SQL})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["columns"] == ["month", "net_revenue"]
    assert [row[0] for row in body["rows"]] == list(expected.index)
    for month, net_revenue in body["rows"]:
        assert net_revenue == pytest.approx(expected[month])


def test_huge_query_is_truncated(client: TestClient) -> None:
    body = client.post(
        "/query", json={"sql": "SELECT a.sale_id FROM sales a CROSS JOIN sales b"}
    ).json()
    assert body["truncated"] is True
    assert body["row_count"] == settings.max_rows


# ---------- validation errors: HTTP 200 with ok:false ----------

@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("DROP TABLE sales", sql_guard.NOT_READ_ONLY),
        ("SELECT 1; DELETE FROM sales", sql_guard.MULTIPLE_OR_EMPTY),
        ("SELECT * FROM read_csv('/etc/passwd')", sql_guard.FUNCTION_NOT_ALLOWED),
        ("SELECT * FROM customers", sql_guard.TABLE_NOT_ALLOWED),
        ("SELECT (", sql_guard.PARSE_ERROR),
    ],
)
def test_rejected_query_is_200_with_error(client: TestClient, sql: str, code: str) -> None:
    response = client.post("/query", json={"sql": sql})
    assert response.status_code == 200
    assert_error(response.json(), code)


@pytest.mark.parametrize("limit", [0, settings.sample_max_rows + 1])
def test_sample_limit_out_of_range_is_200_with_error(client: TestClient, limit: int) -> None:
    response = client.get("/tables/sales/sample", params={"limit": limit})
    assert response.status_code == 200
    assert_error(response.json(), data_service.INVALID_ARGUMENT)


# ---------- unknown table: 404 ----------

@pytest.mark.parametrize("path", ["/tables/customers/schema", "/tables/customers/sample"])
def test_unknown_table_is_404(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert_error(response.json(), sql_guard.TABLE_NOT_ALLOWED)


# ---------- malformed requests: 400 ----------

@pytest.mark.parametrize(
    "kwargs",
    [
        {"content": "not json", "headers": {"content-type": "application/json"}},
        {"json": {}},
        {"json": {"sql": 123}},
        {"json": ["SELECT 1"]},
    ],
)
def test_malformed_query_body_is_400(client: TestClient, kwargs: dict[str, Any]) -> None:
    response = client.post("/query", **kwargs)
    assert response.status_code == 400
    assert_error(response.json(), data_service.INVALID_ARGUMENT)


@pytest.mark.parametrize("limit", ["abc", "2.5"])
def test_non_integer_sample_limit_is_400(client: TestClient, limit: str) -> None:
    response = client.get("/tables/sales/sample", params={"limit": limit})
    assert response.status_code == 400
    assert_error(response.json(), data_service.INVALID_ARGUMENT)
