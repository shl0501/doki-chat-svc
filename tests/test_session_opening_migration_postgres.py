"""Opening generation singleton migration contract."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.storage.postgres.schema import generation_jobs

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MIGRATION = _REPO_ROOT / "migrations" / "versions" / "0017_opening_generation_singleton.py"


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "opening_generation_singleton_migration", _MIGRATION
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_opening_generation_singleton_revision_chain() -> None:
    module = _load_migration()

    assert module.revision == "0017_opening_gen_singleton"
    assert module.down_revision == "0016_inline_generation"


def test_schema_declares_opening_run_singleton_index() -> None:
    index = next(
        item for item in generation_jobs.indexes if item.name == "uq_generation_jobs_opening_run"
    )

    assert index.unique is True
    assert [column.name for column in index.columns] == ["run_id"]
    where = index.dialect_options["postgresql"]["where"]
    assert where is not None
    assert str(where).replace(" ", "") == "turn_no=0" or "turn_no = 0" in str(where)


@pytest.mark.pg
def test_opening_singleton_index_exists_at_head(pg_clean) -> None:
    import sqlalchemy as sa

    inspector = sa.inspect(pg_clean)
    indexes = {
        item["name"]: item for item in inspector.get_indexes("generation_jobs", schema="runtime")
    }
    opening = indexes["uq_generation_jobs_opening_run"]
    assert opening["unique"] is True
    assert tuple(opening["column_names"]) == ("run_id",)
    predicate = opening["dialect_options"]["postgresql_where"]
    assert "turn_no" in predicate and "0" in predicate
