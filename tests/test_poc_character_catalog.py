"""Task 4 catalog application contract; Task 8 owns the HTTP wire route."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.application.catalog import CatalogService
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection

DATA = Path(__file__).parents[1] / "data"
CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")


def _service() -> CatalogService:
    compiled = AggregateCompiler(DATA).compile(
        load_data_tree(DATA), GenerationModelConfigSelection.defaults()
    )
    return CatalogService(CompiledContentRepository(compiled))


def test_catalog_service_converts_the_typed_page_to_camel_case() -> None:
    page = _service().list_characters(limit=2, cursor=None)

    assert set(page) == {"items", "nextCursor"}
    assert len(page["items"]) == 2
    assert page["nextCursor"] is not None
    assert page["items"][0] == {
        "characterUid": str(CHARACTER_UID),
        "characterSlug": "lee-seoyeon",
        "name": "이서연",
        "tagline": "차분하게 속도를 맞추는 편집 디자이너",
        "displayOrder": 1,
    }
    assert "chapters" not in page["items"][0]


def test_catalog_service_converts_detail_without_runtime_payloads() -> None:
    detail = _service().character_catalog(CHARACTER_UID)

    assert detail["characterUid"] == str(CHARACTER_UID)
    assert detail["displayOrder"] == 1
    assert [chapter["number"] for chapter in detail["chapters"]] == [1, 2, 3]
    assert detail["chapters"][0]["chapterRevision"] == (
        "lee-seoyeon-first-meeting-cafe-v3"
    )
    assert "persona" not in detail
    assert all("payload" not in chapter for chapter in detail["chapters"])
