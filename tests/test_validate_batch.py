"""Portfolio batch validation on immutable seed data and isolated bad inputs."""

import csv
import hashlib
import json
from pathlib import Path

import pytest

from app.db import SEED_DIR
from scripts.validate_batch import REVISION, validate_batch


def read_json(path: Path) -> dict | list:
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


@pytest.fixture
def source(tmp_path: Path) -> Path:
    folder = tmp_path / "input"
    folder.mkdir()
    (folder / "products.csv").write_text(
        "product_id,product_name,category\n"
        "P01,Wireless Mouse,Electronics\n"
        "P02,Bluetooth Speaker,Electronics\n",
        encoding="utf-8",
    )
    (folder / "sales.csv").write_text(
        "sale_id,order_id,product_id,sale_date,quantity,unit_price,discount_amount,refund_amount\n"
        "S0001,O0001,P01,2026-10-01,3,80.00,12.00,0.00\n"
        "S0002,O0001,P02,2026-10-01,3,40.00,0.00,0.00\n",
        encoding="utf-8",
    )
    return folder


def test_seed_and_repeat_load(tmp_path: Path) -> None:
    inputs = {path.name: path.read_bytes() for path in SEED_DIR.glob("*.csv")}
    first, ok = validate_batch(SEED_DIR, tmp_path)
    assert ok
    manifest = read_json(first / "manifest.json")
    assert manifest["status"] == "validated"
    assert manifest["transformation_revision"] == REVISION
    assert manifest["input_sha256"] == {
        Path(name).stem: hashlib.sha256(data).hexdigest() for name, data in inputs.items()
    }
    raw = read_csv(SEED_DIR / "sales.csv")
    clean = read_csv(first / "sales.csv")
    assert len(raw) == 289
    assert len(clean) == len({row["sale_id"] for row in clean}) == 288
    assert clean == [raw[line - 2] for line in manifest["source_lines"]["sales"]]
    assert read_csv(first / "products.csv") == read_csv(SEED_DIR / "products.csv")
    assert raw[109] == raw[110] and raw[109]["sale_id"] == "S0110"
    assert read_json(first / "excluded.json") == [{
        "table": "sales", "source_line": 112, "reason": "identical_sale_copy",
        "values": list(raw[110].values()),
    }]
    second, ok = validate_batch(SEED_DIR, tmp_path)
    assert ok and first != second
    for name in ("products.csv", "sales.csv", "manifest.json", "excluded.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes()
    assert inputs == {path.name: path.read_bytes() for path in SEED_DIR.glob("*.csv")}


def test_conflicting_group_rejects_all_copies(source: Path, tmp_path: Path) -> None:
    good, ok = validate_batch(source, tmp_path)
    assert ok
    sales = source / "sales.csv"
    original = sales.read_bytes()
    row = original.splitlines(keepends=True)[1]
    sales.write_bytes(original + row + row.replace(b"80.00", b"81.00"))
    bad, ok = validate_batch(source, tmp_path)
    assert not ok
    assert not (bad / "sales.csv").exists() and not (bad / "products.csv").exists()
    rejected = read_json(bad / "excluded.json")
    assert [item["source_line"] for item in rejected] == [2, 4, 5]
    assert {item["reason"] for item in rejected} == {"conflicting_sale_id"}
    assert read_csv(good / "sales.csv") == read_csv(source / "sales.csv")[:2]


@pytest.mark.parametrize(("table", "old", "new", "reason"), [
    ("sales", "P01", "P99", "unknown_product_id"),
    ("sales", "S0001", " ", "missing_sale_id"),
    ("sales", "O0001", "", "missing_order_id"),
    ("sales", "2026-10-01", "2026-02-30", "invalid_sale_date"),
    ("sales", ",3,", ",3.5,", "invalid_quantity"),
    ("sales", ",3,", ",2147483648,", "invalid_quantity"),
    ("sales", "80.00", "80.001", "invalid_unit_price"),
    ("sales", "80.00", "100000000.00", "invalid_unit_price"),
    ("sales", "12.00", "NaN", "invalid_discount_amount"),
    ("sales", "80.00,", "", "wrong_column_count"),
    ("products", "P02", "P01", "duplicate_product_id"),
    ("products", "Electronics", "", "missing_category"),
])
def test_bad_row(source: Path, tmp_path: Path, table: str, old: str, new: str, reason: str) -> None:
    path = source / f"{table}.csv"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    batch, ok = validate_batch(source, tmp_path)
    assert not ok
    assert read_json(batch / "manifest.json")["errors"][table] == "invalid_rows"
    issues = read_json(batch / "excluded.json")
    assert any(item["table"] == table and item["reason"] == reason for item in issues)
    if reason == "duplicate_product_id":
        assert [item["source_line"] for item in issues if item["table"] == table] == [2, 3]


@pytest.mark.parametrize(("data", "error"), [
    (b"sale_id\n", "invalid_header"),
    (b"\xff", "invalid_csv"),
    (b'"unfinished', "invalid_csv"),
    ((SEED_DIR / "sales.csv").read_bytes().splitlines()[0], "empty_table"),
])
def test_bad_file(source: Path, tmp_path: Path, data: bytes, error: str) -> None:
    (source / "sales.csv").write_bytes(data)
    batch, ok = validate_batch(source, tmp_path)
    assert not ok
    assert read_json(batch / "manifest.json")["errors"] == {"sales": error}


def test_missing_files(tmp_path: Path) -> None:
    batch, ok = validate_batch(tmp_path / "absent", tmp_path)
    assert not ok
    manifest = read_json(batch / "manifest.json")
    assert manifest["status"] == "rejected"
    assert manifest["errors"] == {"products": "unreadable_input", "sales": "unreadable_input"}
    assert not (batch / "sales.csv").exists()
