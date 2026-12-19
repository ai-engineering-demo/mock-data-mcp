"""Validate a local CSV batch and stage clean inputs without publishing them."""

import argparse
import csv
import hashlib
import io
import json
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.schema import COLUMN_TYPES

ROOT = Path(__file__).resolve().parents[1]
REVISION = "1"
DUPLICATE = "identical_sale_copy"


@dataclass(frozen=True)
class Row:
    line: int
    values: tuple[str, ...]


def read_rows(table: str, data: bytes) -> list[Row]:
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != list(COLUMN_TYPES[table]):
        raise ValueError("invalid_header")
    rows: list[Row] = []
    while True:
        start = reader.line_num + 1
        values = next(reader, None)
        if values is None:
            break
        rows.append(Row(start, tuple(values)))
    if not rows:
        raise ValueError("empty_table")
    return rows


def valid_type(value: str, kind: str) -> bool:
    if kind == "VARCHAR":
        return True
    if kind == "INTEGER":
        return bool(re.fullmatch(r"[+-]?[0-9]+", value)) and -(2**31) <= int(value) < 2**31
    if kind == "DECIMAL(10,2)":
        return bool(re.fullmatch(r"[+-]?[0-9]{1,8}(?:\.[0-9]{1,2})?", value))
    if kind == "DATE":
        return date.fromisoformat(value).isoformat() == value
    raise RuntimeError(f"Unsupported schema type: {kind}")


def row_error(table: str, row: Row) -> str | None:
    schema = COLUMN_TYPES[table]
    if len(row.values) != len(schema):
        return "wrong_column_count"
    for (name, kind), value in zip(schema.items(), row.values, strict=True):
        if not value.strip():
            return f"missing_{name}"
        if name.endswith("_id") and value != value.strip():
            return f"invalid_{name}"
        try:
            if not valid_type(value, kind):
                return f"invalid_{name}"
        except ValueError:
            return f"invalid_{name}"
    return None


def classify(table: str, rows: list[Row], product_ids: set[str] | None) -> dict[int, str]:
    groups: dict[str, list[Row]] = defaultdict(list)
    rejected: dict[int, str] = {}
    product_index = list(COLUMN_TYPES[table]).index("product_id")
    for row in rows:
        error = row_error(table, row)
        if error:
            rejected[row.line] = error
        elif table == "sales" and product_ids is not None and row.values[product_index] not in product_ids:
            rejected[row.line] = "unknown_product_id"
        if row.values and row.values[0].strip():
            groups[row.values[0]].append(row)

    for group in groups.values():
        if len(group) < 2:
            continue
        if table == "products":
            rejected.update((row.line, "duplicate_product_id") for row in group)
        elif any(row.values != group[0].values for row in group[1:]):
            rejected.update((row.line, "conflicting_sale_id") for row in group)
        elif group[0].line not in rejected:
            rejected.update((row.line, DUPLICATE) for row in group[1:])
    return rejected


def write_json(path: Path, content: object) -> None:
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def validate_batch(source: Path, output: Path) -> tuple[Path, bool]:
    output.mkdir(parents=True, exist_ok=True)
    batch = Path(tempfile.mkdtemp(prefix="batch-", dir=output))
    versions: dict[str, str] = {}
    errors: dict[str, str] = {}
    excluded: list[dict[str, object]] = []
    clean: dict[str, list[Row]] = {}
    for table in ("products", "sales"):
        try:
            data = (source / f"{table}.csv").read_bytes()
            versions[table] = hashlib.sha256(data).hexdigest()
            rows = read_rows(table, data)
        except OSError:
            errors[table] = "unreadable_input"
            continue
        except (UnicodeError, csv.Error):
            errors[table] = "invalid_csv"
            continue
        except ValueError as exc:
            errors[table] = str(exc)
            continue

        products = {row.values[0] for row in clean["products"]} if "products" in clean else None
        rejected = classify(table, rows, products)
        clean[table] = [row for row in rows if row.line not in rejected]
        for row in rows:
            if row.line in rejected:
                excluded.append({"table": table, "source_line": row.line,
                                 "reason": rejected[row.line], "values": row.values})
        if any(reason != DUPLICATE for reason in rejected.values()):
            errors[table] = "invalid_rows"

    write_json(batch / "excluded.json", excluded)
    if not errors:
        for table, rows in clean.items():
            with (batch / f"{table}.csv").open("w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(COLUMN_TYPES[table])
                writer.writerows(row.values for row in rows)
    # Only a final validated manifest identifies usable staging files.
    write_json(batch / "manifest.json", {
        "status": "rejected" if errors else "validated",
        "transformation_revision": REVISION,
        "input_sha256": versions,
        "errors": errors,
        "source_lines": {} if errors else {
            table: [row.line for row in rows] for table, rows in clean.items()
        },
    })
    return batch, not errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "data" / "seed")
    args = parser.parse_args()
    batch, valid = validate_batch(args.source, ROOT / "outputs" / "portfolio")
    print(f"{'validated' if valid else 'rejected'} {batch / 'manifest.json'}")
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
