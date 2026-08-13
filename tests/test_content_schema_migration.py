from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_migration_creates_content_tables(pg_engine) -> None:
    names = set(sa.inspect(pg_engine).get_table_names(schema="content"))

    assert {"content_definitions", "content_pointers"} <= names


def test_chapter_runs_has_normalized_provenance_only(pg_engine) -> None:
    columns = {
        column["name"]: column
        for column in sa.inspect(pg_engine).get_columns("chapter_runs", schema="runtime")
    }

    assert columns["content_release_id"]["nullable"] is False
    assert "content_revisions" not in columns


def test_content_pointers_foreign_key_targets_definitions(pg_engine) -> None:
    keys = sa.inspect(pg_engine).get_foreign_keys("content_pointers", schema="content")

    by_columns = {tuple(key["constrained_columns"]): key for key in keys}
    assert by_columns[("kind", "revision")]["referred_table"] == "content_definitions"
    assert by_columns[("kind",)]["referred_table"] == "content_pointer_kinds"
    assert by_columns[("updated_by_release_id",)]["referred_table"] == "content_releases"


def test_pointer_insert_without_a_definition_is_rejected(pg_engine) -> None:
    with pytest.raises(sa.exc.IntegrityError):  # noqa: PT012 - FK는 flush 시점에 터진다
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO content_pointers (kind, key, revision) "
                    "VALUES ('quest', 'fixture-orphan', 'fixture-orphan-quest-v1')"
                )
            )
