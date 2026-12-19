"""Build and reconcile one local portfolio snapshot before switching readers."""

import argparse
import csv
import logging
import os
from collections import defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import duckdb

from app.db import SEED_DIR, load_table_sql, open_read_only
from app.schema import COLUMN_TYPES
from scripts.validate_batch import ROOT, validate_batch, write_json

MONTH = "strftime(sale_date, '%Y-%m')"
NET = "quantity * unit_price - discount_amount - refund_amount"
type CategoryRow = tuple[str, str, Decimal]


class ReconciliationError(Exception):
    """The candidate snapshot failed a data integrity check."""


def reconcile(rows: list[CategoryRow], direct: dict[str, Decimal]) -> None:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for month, _, amount in rows:
        totals[month] += amount
    if not direct or totals != direct:
        raise ReconciliationError("monthly_total_mismatch")


def monthly_breakdown(con: duckdb.DuckDBPyConnection) -> list[CategoryRow]:
    invalid = con.execute("""
        SELECT s.sale_id
        FROM sales s LEFT JOIN products p ON s.product_id = p.product_id
        GROUP BY s.sale_id
        HAVING count(*) <> 1 OR count(p.product_id) <> 1
        LIMIT 1
    """).fetchone()
    if invalid is not None:
        raise ReconciliationError("invalid_product_join")

    rows = con.execute(f"""
        SELECT {MONTH} AS sale_month, category, sum({NET}) AS net_revenue
        FROM sales JOIN products USING (product_id)
        GROUP BY 1, 2 ORDER BY 1, 2
    """).fetchall()
    direct = con.execute(f"SELECT {MONTH}, sum({NET}) FROM sales GROUP BY 1").fetchall()
    reconcile(rows, dict(direct))
    return rows


def build_snapshot(batch: Path) -> None:
    database = batch / "portfolio.duckdb"
    with closing(duckdb.connect(str(database))) as con:
        for table in COLUMN_TYPES:
            con.execute(load_table_sql(table, batch / f"{table}.csv"))

    # Reopen the closed file with the same restrictions as the serving process.
    with closing(open_read_only(database)) as reader:
        rows = monthly_breakdown(reader)
    with (batch / "monthly_revenue.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("sale_month", "category", "net_revenue"))
        writer.writerows(rows)


def publish_batch(source: Path, output: Path) -> tuple[Path, bool]:
    batch, valid = validate_batch(source, output)
    if not valid:
        return batch, False

    stage = "build"
    try:
        build_snapshot(batch)
        stage = "publish"
        candidate = batch / "current.next"
        write_json(candidate, {"data_mode": "portfolio", "data_version": batch.name})
        # The batch lives under output. A single rename commits the snapshot.
        os.replace(candidate, output / "current.json")
    except (OSError, duckdb.Error, ReconciliationError) as exc:
        reason = str(exc) if isinstance(exc, ReconciliationError) else type(exc).__name__
        write_json(batch / "failure.json", {"stage": stage, "reason": reason})
        return batch, False
    # A history write cannot roll back a successful pointer switch.
    try:
        write_json(batch / "publication.json", {"status": "published", "data_version": batch.name})
    except OSError:
        logging.warning("Published %s but could not save publication history", batch.name)
    return batch, True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SEED_DIR)
    args = parser.parse_args()
    batch, published = publish_batch(args.source, ROOT / "outputs" / "portfolio")
    print(f"{'published' if published else 'not published'} {batch}")
    return 0 if published else 1


if __name__ == "__main__":
    raise SystemExit(main())
