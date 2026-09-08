"""Task 4 catalog application contract; Task 8 owns the HTTP wire route."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.application.catalog import CatalogService
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from tests.support.active_content import active_chapter_revisions

DATA = Path(__file__).parents[1] / "data"
CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")


class _CatalogRouteStore:
    def __init__(self) -> None:
        self.calls: list[tuple[int, str | None]] = []

    def list_characters(
        self, *, limit: int = 20, cursor: str | None = None
    ) -> dict[str, object]:
        self.calls.append((limit, cursor))
        return {
            "items": [
                {
                    "characterUid": str(CHARACTER_UID),
                    "characterSlug": "lee-seoyeon",
                    "name": "이서연",
                    "tagline": "차분하게 속도를 맞추는 편집 디자이너",
                    "displayOrder": 1,
                }
            ],
            "nextCursor": "opaque-next-page",
        }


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
    assert [chapter["number"] for chapter in detail["chapters"]] == [1, 2, 3, 4]
    assert detail["chapters"][0]["chapterRevision"] == (
        active_chapter_revisions(CHARACTER_UID)[0]
    )
    assert "persona" not in detail
    assert all("payload" not in chapter for chapter in detail["chapters"])


def test_character_list_route_returns_page_and_forwards_opaque_pagination(monkeypatch) -> None:
    store = _CatalogRouteStore()
    monkeypatch.setattr(app_module, "_store", store)

    response = TestClient(app_module.app).get(
        "/v1/characters", params={"limit": "100", "cursor": "opaque-current-page"}
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "characterUid": str(CHARACTER_UID),
                "characterSlug": "lee-seoyeon",
                "name": "이서연",
                "tagline": "차분하게 속도를 맞추는 편집 디자이너",
                "displayOrder": 1,
            }
        ],
        "nextCursor": "opaque-next-page",
    }
    assert "chapters" not in response.json()["items"][0]
    assert store.calls == [(100, "opaque-current-page")]


def test_character_list_route_defaults_limit_to_twenty(monkeypatch) -> None:
    store = _CatalogRouteStore()
    monkeypatch.setattr(app_module, "_store", store)

    response = TestClient(app_module.app).get("/v1/characters")

    assert response.status_code == 200
    assert store.calls == [(20, None)]
