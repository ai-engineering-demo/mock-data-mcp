"""Pin a published DuckDB snapshot on a locked read-only connection."""

import json
import re
from pathlib import Path

import duckdb

from app.config import settings
from app.schema import COLUMN_TYPES


SEED_DIR = Path(__file__).resolve().parents[1] / "data" / "seed"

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
    if not isinstance(manifest, dict):
        raise RuntimeError("Invalid portfolio pointer")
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
        _connection, _version = open_snapshot(settings.portfolio_dir)
    return _connection


def snapshot_metadata() -> dict[str, str]:
    get_connection()
    if _version is None:
        raise RuntimeError("No version pinned")
    return {"data_version": _version}
