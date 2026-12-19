"""Check portfolio publication without touching the service or existing snapshots."""

import csv
import json
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import duckdb
import pytest

from app.db import SEED_DIR, open_read_only
from scripts.publish_batch import ReconciliationError, monthly_breakdown, publish_batch, reconcile
from scripts.validate_batch import write_json


def current(output: Path) -> Path:
    pointer = json.loads((output / "current.json").read_text())
    assert pointer["data_mode"] == "portfolio"
    return output / pointer["data_version"]


def contents(batch: Path) -> dict[str, list[tuple]]:
    with closing(open_read_only(batch / "portfolio.duckdb")) as con:
        assert con.execute("SHOW TABLES").fetchall() == [("products",), ("sales",)]
        return {
            table: con.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
            for table in ("products", "sales")
        }


def test_reload_matches_independent_grouping(tmp_path: Path) -> None:
    first, ok = publish_batch(SEED_DIR, tmp_path)
    assert ok and current(tmp_path) == first
    with (SEED_DIR / "products.csv").open() as file:
        products = {row["product_id"]: row["category"] for row in csv.DictReader(file)}
    expected = defaultdict(Decimal)
    seen = set()
    with (SEED_DIR / "sales.csv").open() as file:
        for row in csv.DictReader(file):
            if row["sale_id"] in seen:
                continue
            seen.add(row["sale_id"])
            key = row["sale_date"][:7], products[row["product_id"]]
            expected[key] += (int(row["quantity"]) * Decimal(row["unit_price"])
                              - Decimal(row["discount_amount"]) - Decimal(row["refund_amount"]))
    with (first / "monthly_revenue.csv").open() as file:
        rows = list(csv.DictReader(file))
    actual = [(r["sale_month"], r["category"], Decimal(r["net_revenue"])) for r in rows]
    assert actual == [(month, group, amount) for (month, group), amount in sorted(expected.items())]
    original = contents(first)
    assert len(original["sales"]) == len(seen)
    second, ok = publish_batch(SEED_DIR, tmp_path)
    assert ok and current(tmp_path) == second and first != second
    assert contents(first) == contents(second) == original
    assert json.loads((first / "publication.json").read_text())["status"] == "published"
    assert (first / "monthly_revenue.csv").read_bytes() == (second / "monthly_revenue.csv").read_bytes()


@pytest.mark.parametrize("failure", ["conflict", "reconcile", "replace", "interrupt"])
def test_failed_load_preserves_previous_snapshot(tmp_path: Path, failure: str) -> None:
    previous, ok = publish_batch(SEED_DIR, tmp_path)
    assert ok
    before = contents(previous)
    if failure == "conflict":
        source = tmp_path / "input"
        source.mkdir()
        (source / "products.csv").write_bytes((SEED_DIR / "products.csv").read_bytes())
        sales = (SEED_DIR / "sales.csv").read_bytes()
        (source / "sales.csv").write_bytes(sales + sales.splitlines()[1].replace(b"80.00", b"81.00") + b"\n")
        failed, ok = publish_batch(source, tmp_path)
        assert not ok and not (failed / "portfolio.duckdb").exists()
    elif failure == "interrupt":
        with patch("scripts.publish_batch.os.replace", side_effect=KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                publish_batch(SEED_DIR, tmp_path)
    else:
        target = "reconcile" if failure == "reconcile" else "os.replace"
        error = ReconciliationError("monthly_total_mismatch") if failure == "reconcile" else OSError()
        with patch(f"scripts.publish_batch.{target}", side_effect=error):
            failed, ok = publish_batch(SEED_DIR, tmp_path)
        assert not ok
        assert json.loads((failed / "failure.json").read_text())["stage"] == (
            "build" if failure == "reconcile" else "publish"
        )
    assert current(tmp_path) == previous
    assert contents(previous) == before


@pytest.mark.parametrize("products", ["('B')", "('A'), ('A')"])
def test_unmatched_or_multiplied_line(products: str) -> None:
    with closing(duckdb.connect()) as con:
        con.execute("CREATE TABLE sales AS SELECT 'line' AS sale_id, 'A' AS product_id")
        con.execute(f"CREATE TABLE products AS SELECT * FROM (VALUES {products}) AS p(product_id)")
        with pytest.raises(ReconciliationError, match="invalid_product_join"):
            monthly_breakdown(con)


def test_history_error_after_publication(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    def fail_history(path: Path, content: object) -> None:
        if path.name == "publication.json":
            raise OSError()
        write_json(path, content)

    with patch("scripts.publish_batch.write_json", side_effect=fail_history):
        batch, ok = publish_batch(SEED_DIR, tmp_path)
    assert ok and current(tmp_path) == batch
    assert "could not save publication history" in caplog.text
    assert contents(batch)["sales"]


def test_one_cent_mismatch_or_missing_month() -> None:
    for direct in ({"2026-10": Decimal("1.01")}, {"2026-11": Decimal("1.00")}):
        with pytest.raises(ReconciliationError, match="monthly_total_mismatch"):
            reconcile([("2026-10", "Example", Decimal("1.00"))], direct)
