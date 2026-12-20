"""Build DuckDB from the seed CSV files and open a locked read-only connection."""

import atexit
import json
import logging
import re
import shutil
import tempfile
from pathlib import Path

import duckdb

from app.config import settings
from app.schema import COLUMN_TYPES

logger = logging.getLogger(__name__)

SEED_DIR = Path(__file__).resolve().parents[1] / "data" / "seed"
DB_FILE_NAME = "mock.duckdb"

# verified_facts A.1 / B.2: block file, URL and extension access, and forbid SET afterwards.
LOCKED_CONFIG = {"enable_external_access": "false", "lock_configuration": "true"}

_connection: duckdb.DuckDBPyConnection | None = None
_version: str | None = None


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def load_table_sql(table: str, csv_path: Path) -> str:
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
                con.execute(load_table_sql(table, seed_dir / f"{table}.csv"))
        finally:
            con.close()
    except (duckdb.Error, OSError) as exc:
        logger.error("Failed to load seed data from %s: %s", seed_dir, exc)
        raise RuntimeError(f"Failed to load seed data from {seed_dir}: {exc}") from exc
    return db_path


def open_read_only(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Open an existing DuckDB file read-only with external access off and config locked."""
    return duckdb.connect(str(db_path), read_only=True, config=dict(LOCKED_CONFIG))


def open_snapshot(root: Path) -> tuple[duckdb.DuckDBPyConnection, str]:
    """Resolve the publication exactly once, refusing malformed or incomplete snapshots."""
    pointer = root / "current.json"
    try:
        manifest = json.loads(pointer.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("Cannot read portfolio current.json. Publish a batch first.") from None
    if not isinstance(manifest, dict) or manifest.get("data_mode") != "portfolio":
        raise RuntimeError("Invalid portfolio publication mode")
    version = manifest.get("data_version")
    if not isinstance(version, str) or not re.fullmatch(r"batch-[a-zA-Z0-9_-]+", version):
        raise RuntimeError("Invalid portfolio version")
    database = root / version / "portfolio.duckdb"
    if database.parent.is_symlink() or database.is_symlink() or not database.is_file():
        raise RuntimeError("Published portfolio database is missing or invalid")
    try:
        con = open_read_only(database)
        try:
            if con.execute("SHOW TABLES").fetchall() != [(name,) for name in sorted(COLUMN_TYPES)]:
                raise RuntimeError("Unexpected portfolio tables")
            for table, schema in COLUMN_TYPES.items():
                columns = con.execute(f"DESCRIBE {table}").fetchall()
                if [row[:2] for row in columns] != list(schema.items()):
                    raise RuntimeError(f"Invalid portfolio schema for {table}")
        except Exception:
            con.close()
            raise
    except duckdb.Error:
        raise RuntimeError("Cannot open the published portfolio database read-only") from None
    return con, version


def get_connection() -> duckdb.DuckDBPyConnection:
    """Pin one database until the service process exits."""
    global _connection, _version
    if _connection is None:
        if settings.data_mode == "portfolio":
            _connection, _version = open_snapshot(settings.portfolio_dir)
        else:
            _connection = open_read_only(build_database())
    return _connection


def snapshot_metadata() -> dict[str, str]:
    if settings.data_mode == "course":
        return {}
    get_connection()
    if _version is None:
        raise RuntimeError("No portfolio version pinned")
    return {"data_mode": "portfolio", "data_version": _version}
