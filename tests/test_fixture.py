"""Fixture properties from SPEC 3.4, checked on the committed seed CSV."""

from pathlib import Path

import pandas as pd
import pytest

SEED_DIR = Path(__file__).resolve().parents[1] / "data" / "seed"
OCTOBER, NOVEMBER = 10, 11
# SPEC 3.4: the duplicate must enlarge the naive decline by at least 2 percentage points.
MIN_EXTRA_NAIVE_DECLINE = 0.02


@pytest.fixture(scope="module")
def products() -> pd.DataFrame:
    return pd.read_csv(SEED_DIR / "products.csv")


@pytest.fixture(scope="module")
def sales() -> pd.DataFrame:
    frame = pd.read_csv(SEED_DIR / "sales.csv", parse_dates=["sale_date"])
    frame["month"] = frame["sale_date"].dt.month
    frame["gross_revenue"] = frame["quantity"] * frame["unit_price"]
    frame["net_revenue"] = (
        frame["gross_revenue"] - frame["discount_amount"] - frame["refund_amount"]
    )
    return frame


def monthly_totals(frame: pd.DataFrame) -> pd.DataFrame:
    columns = ["gross_revenue", "discount_amount", "refund_amount", "net_revenue"]
    return frame.groupby("month")[columns].sum()


def net_decline(frame: pd.DataFrame) -> float:
    net = monthly_totals(frame)["net_revenue"]
    return float((net[OCTOBER] - net[NOVEMBER]) / net[OCTOBER])


def test_categories_and_products(products: pd.DataFrame, sales: pd.DataFrame) -> None:
    assert len(products) == 12
    assert products["product_id"].is_unique
    per_category = products.groupby("category")["product_id"].nunique()
    assert len(per_category) == 4
    assert (per_category == 3).all()
    assert sales["product_id"].isin(products["product_id"]).all()


def test_unit_price_fixed_per_product(sales: pd.DataFrame) -> None:
    assert (sales.groupby("product_id")["unit_price"].nunique() == 1).all()


def test_two_months_of_one_year(sales: pd.DataFrame) -> None:
    assert sales["sale_date"].dt.year.nunique() == 1
    assert set(sales["month"]) == {OCTOBER, NOVEMBER}
    rows_per_month = sales.drop_duplicates().groupby("month").size()
    assert rows_per_month.between(140, 160).all()


def test_no_nulls(products: pd.DataFrame, sales: pd.DataFrame) -> None:
    assert not products.isna().any().any()
    assert not sales.isna().any().any()


def test_exactly_one_duplicated_row_in_october(sales: pd.DataFrame) -> None:
    repeated = sales[sales.duplicated(keep=False)]
    assert len(repeated) == 2
    assert (repeated["month"] == OCTOBER).all()
    assert sales.drop_duplicates()["sale_id"].is_unique


def test_net_revenue_decline(sales: pd.DataFrame) -> None:
    assert 0.10 <= net_decline(sales.drop_duplicates()) <= 0.20


def test_decline_decomposition(sales: pd.DataFrame) -> None:
    totals = monthly_totals(sales.drop_duplicates())
    delta = totals.loc[NOVEMBER] - totals.loc[OCTOBER]
    assert delta["net_revenue"] == pytest.approx(
        delta["gross_revenue"] - delta["discount_amount"] - delta["refund_amount"]
    )
    assert delta["discount_amount"] >= 0.60 * -delta["net_revenue"]
    assert abs(delta["gross_revenue"]) <= 0.05 * totals.loc[OCTOBER, "gross_revenue"]


def test_refunds_nonzero_and_stable(sales: pd.DataFrame) -> None:
    refunds = monthly_totals(sales.drop_duplicates())["refund_amount"]
    assert (refunds > 0).all()
    assert abs(refunds[NOVEMBER] - refunds[OCTOBER]) <= 0.15 * refunds[OCTOBER]


def test_duplicate_enlarges_naive_decline(sales: pd.DataFrame) -> None:
    extra = net_decline(sales) - net_decline(sales.drop_duplicates())
    assert extra >= MIN_EXTRA_NAIVE_DECLINE
