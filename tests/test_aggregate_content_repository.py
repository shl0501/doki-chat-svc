from __future__ import annotations

import base64
import json
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.aggregate_repository import (
    CHARACTER_DETAIL_QUERY,
    LIST_CHARACTERS_QUERY,
    RUN_MEMBERSHIP_QUERY,
    PostgresContentRepository,
)
from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.application.errors import (
    ChapterNotFound,
    CharacterNotFound,
    ContentNotPublished,
    ContentReleaseInvalid,
    InvalidPagination,
)
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.content.aggregates import (
    CompiledRelease,
    GenerationModelConfigSelection,
)

DATA = Path(__file__).parents[1] / "data"
FIRST_CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
FIRST_CHAPTER_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")


@pytest.fixture(scope="module")
def compiled() -> CompiledRelease:
    return AggregateCompiler(DATA).compile(
        load_data_tree(DATA), GenerationModelConfigSelection.defaults()
    )


def test_compiled_catalog_pages_by_display_order_then_uid(compiled: CompiledRelease) -> None:
    repository = CompiledContentRepository(compiled, release_id="release-old")

    first = repository.list_characters(limit=2, cursor=None)
    second = repository.list_characters(limit=2, cursor=first.next_cursor)
    final = repository.list_characters(limit=2, cursor=second.next_cursor)

    ordered = [*first.items, *second.items, *final.items]
    assert [(item.display_order, str(item.character_uid)) for item in ordered] == sorted(
        (item.display_order, str(item.character_uid)) for item in ordered
    )
    assert len(ordered) == 5
    assert first.next_cursor is not None
    assert second.next_cursor is not None
    assert final.next_cursor is None


def test_catalog_default_and_maximum_limits_are_accepted(compiled: CompiledRelease) -> None:
    repository = CompiledContentRepository(compiled)

    default_page = repository.list_characters()
    maximum_page = repository.list_characters(limit=100, cursor=None)

    assert len(default_page.items) == 5
    assert default_page.next_cursor is None
    assert maximum_page == default_page


def test_cursor_pins_the_release_when_head_changes(compiled: CompiledRelease) -> None:
    changed = replace(
        compiled,
        characters=compiled.characters[1:],
        memberships=tuple(
            item
            for item in compiled.memberships
            if getattr(item, "character_uid", None) != compiled.characters[0].character_uid
        ),
    )
    old_head = CompiledContentRepository(
        {"release-old": compiled, "release-new": changed}, head_release_id="release-old"
    )
    new_head = CompiledContentRepository(
        {"release-old": compiled, "release-new": changed}, head_release_id="release-new"
    )
    first = old_head.list_characters(limit=2, cursor=None)

    second = new_head.list_characters(limit=100, cursor=first.next_cursor)

    assert len(first.items) + len(second.items) == 5


@pytest.mark.parametrize("limit", [0, -1, 101])
def test_catalog_rejects_out_of_range_limits(compiled: CompiledRelease, limit: int) -> None:
    repository = CompiledContentRepository(compiled)

    with pytest.raises(InvalidPagination):
        repository.list_characters(limit=limit, cursor=None)


@pytest.mark.parametrize(
    "cursor",
    [
        "not-base64!",
        base64.urlsafe_b64encode(b'{"v":2}').decode().rstrip("="),
        base64.urlsafe_b64encode(
            json.dumps(
                {
                    "v": 1,
                    "releaseId": "release-missing",
                    "displayOrder": 1,
                    "characterUid": str(FIRST_CHARACTER_UID),
                },
                separators=(",", ":"),
            ).encode()
        )
        .decode()
        .rstrip("="),
    ],
)
def test_catalog_rejects_malformed_versioned_or_missing_release_cursor(
    compiled: CompiledRelease, cursor: str
) -> None:
    repository = CompiledContentRepository(compiled)

    with pytest.raises(InvalidPagination):
        repository.list_characters(limit=20, cursor=cursor)


def test_catalog_rejects_a_tampered_cursor(compiled: CompiledRelease) -> None:
    repository = CompiledContentRepository(compiled)
    cursor = repository.list_characters(limit=1, cursor=None).next_cursor
    assert cursor is not None
    tampered = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")

    with pytest.raises(InvalidPagination):
        repository.list_characters(limit=20, cursor=tampered)


def test_character_detail_contains_only_projection_and_sorted_chapter_metadata(
    compiled: CompiledRelease,
) -> None:
    detail = CompiledContentRepository(compiled).character_detail(FIRST_CHARACTER_UID)

    assert detail.character_uid == FIRST_CHARACTER_UID
    assert [chapter.number for chapter in detail.chapters] == [1, 2, 3]
    assert not hasattr(detail, "persona")
    assert all(not hasattr(chapter, "payload") for chapter in detail.chapters)


def test_run_content_materializes_typed_aggregates_and_can_rehydrate_its_pin(
    compiled: CompiledRelease,
) -> None:
    repository = CompiledContentRepository(compiled)

    content = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID
    )
    pinned = repository.pinned_run_content(content.ref)

    assert content.character.character_uid == FIRST_CHARACTER_UID
    assert content.chapter.chapter_uid == FIRST_CHAPTER_UID
    assert content.chapter.definition.chapter_revision == "lee-seoyeon-first-meeting-cafe-v3"
    assert content.generation.prompt_frame.revision
    assert set(content.generation.model_configs) == {
        "dialogue",
        "assessor",
        "final",
        "user_final",
    }
    assert pinned == content


def test_run_content_distinguishes_missing_chapter_membership(
    compiled: CompiledRelease,
) -> None:
    repository = CompiledContentRepository(compiled)

    with pytest.raises(ChapterNotFound):
        repository.run_content(
            character_uid=FIRST_CHARACTER_UID,
            chapter_uid=UUID("ffffffff-ffff-4fff-8fff-ffffffffffff"),
        )


def test_repository_distinguishes_unpublished_and_missing_character(
    compiled: CompiledRelease,
) -> None:
    with pytest.raises(ContentNotPublished):
        CompiledContentRepository({}, head_release_id=None).list_characters()

    with pytest.raises(CharacterNotFound):
        CompiledContentRepository(compiled).run_content(
            character_uid=UUID("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"),
            chapter_uid=FIRST_CHAPTER_UID,
        )


def test_fk_guaranteed_payload_parse_failure_is_content_release_invalid(
    compiled: CompiledRelease,
) -> None:
    corrupt_character = replace(compiled.characters[0], persona={})
    corrupt = replace(
        compiled,
        characters=(corrupt_character, *compiled.characters[1:]),
    )

    with pytest.raises(ContentReleaseInvalid):
        CompiledContentRepository(corrupt).run_content(
            character_uid=FIRST_CHARACTER_UID,
            chapter_uid=FIRST_CHAPTER_UID,
        )


@pytest.mark.pg
def test_postgres_repository_reads_published_catalog_and_runtime_content(
    pg_content_clean,
) -> None:
    publish(data_dir=DATA, engine=pg_content_clean)
    repository = PostgresContentRepository(pg_content_clean)

    page = repository.list_characters(limit=2, cursor=None)
    detail = repository.character_detail(FIRST_CHARACTER_UID)
    runtime = repository.run_content(
        character_uid=FIRST_CHARACTER_UID, chapter_uid=FIRST_CHAPTER_UID
    )

    assert len(page.items) == 2
    assert page.next_cursor is not None
    assert detail.character_uid == FIRST_CHARACTER_UID
    assert [chapter.number for chapter in detail.chapters] == [1, 2, 3]
    assert runtime.chapter.chapter_uid == FIRST_CHAPTER_UID
    assert repository.pinned_run_content(runtime.ref) == runtime


def _plan_indexes(node: dict) -> set[str]:
    indexes = {node["Index Name"]} if "Index Name" in node else set()
    for child in node.get("Plans", []):
        indexes.update(_plan_indexes(child))
    return indexes


@pytest.mark.pg
def test_postgres_catalog_queries_project_no_payloads_and_can_use_membership_indexes(
    pg_content_clean,
) -> None:
    report = publish(data_dir=DATA, engine=pg_content_clean)
    selected = {column.name for column in LIST_CHARACTERS_QUERY.selected_columns}
    detail_selected = {column.name for column in CHARACTER_DETAIL_QUERY.selected_columns}
    assert "persona" not in selected | detail_selected
    assert "payload" not in selected | detail_selected

    with pg_content_clean.connect() as connection:
        connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
        list_plan = connection.execute(
            sa.text(
                "EXPLAIN (FORMAT JSON) "
                + str(
                    LIST_CHARACTERS_QUERY.params(
                        release_id=report.release_id,
                        after_order=0,
                        after_uid=UUID("00000000-0000-0000-0000-000000000000"),
                    ).compile(
                        dialect=pg_content_clean.dialect,
                        compile_kwargs={"literal_binds": True},
                    )
                )
            )
        ).scalar_one()[0]["Plan"]
        membership_plan = connection.execute(
            sa.text(
                "EXPLAIN (FORMAT JSON) "
                + str(
                    RUN_MEMBERSHIP_QUERY.params(
                        release_id=report.release_id,
                        character_uid=FIRST_CHARACTER_UID,
                        chapter_uid=FIRST_CHAPTER_UID,
                    ).compile(
                        dialect=pg_content_clean.dialect,
                        compile_kwargs={"literal_binds": True},
                    )
                )
            )
        ).scalar_one()[0]["Plan"]

    assert "idx_release_characters_page" in _plan_indexes(list_plan)
    assert "uq_release_characters_snapshot_target" in _plan_indexes(membership_plan)
    assert "idx_release_chapters_character" in _plan_indexes(membership_plan)
