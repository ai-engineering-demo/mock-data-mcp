"""Build DuckDB from the seed CSV files and open a locked read-only connection."""

import atexit
import logging
import shutil
import tempfile
from pathlib import Path

import duckdb

logger = logging.getLogger(__name__)

SEED_DIR = Path(__file__).resolve().parents[1] / "data" / "seed"
DB_FILE_NAME = "mock.duckdb"

# Explicit column types per table, in CSV column order (see docs/data_dictionary.md).
COLUMN_TYPES: dict[str, dict[str, str]] = {
    "products": {
        "product_id": "VARCHAR",
        "product_name": "VARCHAR",
        "category": "VARCHAR",
    },
    "sales": {
        "sale_id": "VARCHAR",
        "order_id": "VARCHAR",
        "product_id": "VARCHAR",
        "sale_date": "DATE",
        "quantity": "INTEGER",
        "unit_price": "DECIMAL(10,2)",
        "discount_amount": "DECIMAL(10,2)",
        "refund_amount": "DECIMAL(10,2)",
    },
}

# verified_facts A.1 / B.2: block file, URL and extension access, and forbid SET afterwards.
LOCKED_CONFIG = {"enable_external_access": "false", "lock_configuration": "true"}

_connection: duckdb.DuckDBPyConnection | None = None


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _load_table_sql(table: str, csv_path: Path) -> str:
    columns = ", ".join(
        f"{_sql_string(name)}: {_sql_string(col_type)}"
        for name, col_type in COLUMN_TYPES[table].items()
    )
    return (
        f"CREATE TABLE {table} AS SELECT * FROM read_csv("
        f"{_sql_string(str(csv_path))}, header=true, columns={{{columns}}})"
    )


def build_database(seed_dir: Path = SEED_DIR) -> Path:
    """Create a fresh DuckDB file in a new temp directory from the seed CSVs."""
    temp_dir = Path(tempfile.mkdtemp(prefix="mockdb-"))
    atexit.register(shutil.rmtree, temp_dir, ignore_errors=True)
    db_path = temp_dir / DB_FILE_NAME
    try:
        con = duckdb.connect(str(db_path))
        try:
            for table in COLUMN_TYPES:
                con.execute(_load_table_sql(table, seed_dir / f"{table}.csv"))
        finally:
            con.close()
    except (duckdb.Error, OSError) as exc:
        logger.error("Failed to load seed data from %s: %s", seed_dir, exc)
        raise RuntimeError(f"Failed to load seed data from {seed_dir}: {exc}") from exc
    return db_path


def open_read_only(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Open an existing DuckDB file read-only with external access off and config locked."""
    return duckdb.connect(str(db_path), read_only=True, config=dict(LOCKED_CONFIG))


def get_connection() -> duckdb.DuckDBPyConnection:
    """Return the process-wide locked read-only connection, building the DB on first call."""
    global _connection
    if _connection is None:
        _connection = open_read_only(build_database())
    return _connection
