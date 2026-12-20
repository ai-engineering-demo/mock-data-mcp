"""Use an isolated publication for service tests on a fresh checkout."""

from collections.abc import Iterator
from dataclasses import replace

import pytest

from app import db
from scripts.publish_batch import publish_batch


@pytest.fixture(scope="session", autouse=True)
def published_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    root = tmp_path_factory.mktemp("snapshots")
    _, published = publish_batch(db.SEED_DIR, root)
    assert published
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(db, "settings", replace(db.settings, portfolio_dir=root))
        patch.setattr(db, "_connection", None)
        patch.setattr(db, "_version", None)
        yield
        if db._connection is not None:
            db._connection.close()
