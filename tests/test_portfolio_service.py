"""The portfolio service pins only a published read-only database."""

import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import duckdb
import pytest

from app import db
from app.config import ConfigError, load_settings
from scripts.publish_batch import publish_batch


def test_invalid_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_DATA_MODE", "portfoilo")
    with pytest.raises(ConfigError, match="MOCK_DATA_MODE"):
        load_settings()


@pytest.mark.parametrize("version", [None, "../batch-test", "batch-../other", "batch-missing"])
def test_invalid_pointer(tmp_path: Path, version: str | None) -> None:
    pointer = {"data_mode": "portfolio", "data_version": version}
    (tmp_path / "current.json").write_text(json.dumps(pointer))
    with pytest.raises(RuntimeError, match="portfolio"):
        db.open_snapshot(tmp_path)


def test_missing_publication_never_uses_course_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "settings", replace(db.settings, data_mode="portfolio", portfolio_dir=tmp_path))
    monkeypatch.setattr(db, "_connection", None)
    with pytest.raises(RuntimeError, match="current.json"):
        db.get_connection()


def test_extra_table_rejected(tmp_path: Path) -> None:
    batch, ok = publish_batch(db.SEED_DIR, tmp_path)
    assert ok
    with closing(duckdb.connect(str(batch / "portfolio.duckdb"))) as con:
        con.execute("CREATE TABLE extra(id INTEGER)")
    with pytest.raises(RuntimeError, match="Unexpected portfolio tables"):
        db.open_snapshot(tmp_path)
