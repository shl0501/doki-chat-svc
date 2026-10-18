"""Task 4 catalog application contract; Task 8 owns the HTTP wire route."""

from __future__ import annotations

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.application.catalog import CatalogService
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from tests.support.active_content import active_chapter_revisions
from tests.support.content import ACTIVE_CHARACTER_UID
from tests.support.content_tree import build_multi_locale_tree
from tests.support.http_app import install_app
from tests.support.paths import DATA_DIR
from tests.support.pointer_manifest import load_ko_tree

DATA = DATA_DIR
CHARACTER_UID = ACTIVE_CHARACTER_UID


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
                    "availableLocales": ["ko"],
                }
            ],
            "nextCursor": "opaque-next-page",
        }


def _service() -> CatalogService:
    compiled = AggregateCompiler(DATA).compile(
        load_ko_tree(DATA), GenerationModelConfigSelection.defaults()
    )
    return CatalogService(CompiledContentRepository(compiled))


def _multi_locale_service(tmp_path) -> CatalogService:
    """ko 실트리에 en quest pointer 하나를 얹은 tmp 트리의 카탈로그."""

    data_dir = build_multi_locale_tree(tmp_path, localized_prompt_chain=True)
    compiled = AggregateCompiler(data_dir).compile(
        load_data_tree(data_dir), GenerationModelConfigSelection.defaults()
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
        "tagline": "필름카메라를 좋아하는 사진학과 대학생",
        "displayOrder": 1,
        "availableLocales": ["ko"],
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


def test_ko_only_catalog_exposes_available_locales_as_ko() -> None:
    """ko-only 릴리스는 모든 캐릭터가 ["ko"]다 — 다른 필드는 그대로다."""

    service = _service()
    page = service.list_characters(limit=100, cursor=None)
    detail = service.character_catalog(CHARACTER_UID)

    assert [item["availableLocales"] for item in page["items"]] == [["ko"]] * len(
        page["items"]
    )
    assert detail["availableLocales"] == ["ko"]


def test_multi_locale_release_lists_sorted_locales_only_for_that_character(
    tmp_path,
) -> None:
    """en을 저작한 캐릭터만 ["en","ko"]다. 표시값은 여전히 ko다."""

    service = _multi_locale_service(tmp_path)
    page = service.list_characters(limit=100, cursor=None)
    localized = next(
        item for item in page["items"] if item["characterUid"] == str(CHARACTER_UID)
    )
    others = [
        item for item in page["items"] if item["characterUid"] != str(CHARACTER_UID)
    ]

    assert localized["availableLocales"] == ["en", "ko"]
    assert localized["name"] == "이서연"
    assert all(item["availableLocales"] == ["ko"] for item in others)
    assert service.character_catalog(CHARACTER_UID)["availableLocales"] == ["en", "ko"]


def test_character_list_route_returns_page_and_forwards_opaque_pagination(monkeypatch) -> None:
    store = _CatalogRouteStore()
    response = install_app(monkeypatch, store=store).get(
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
                "availableLocales": ["ko"],
            }
        ],
        "nextCursor": "opaque-next-page",
    }
    assert "chapters" not in response.json()["items"][0]
    assert store.calls == [(100, "opaque-current-page")]


def test_character_list_route_defaults_limit_to_twenty(monkeypatch) -> None:
    store = _CatalogRouteStore()
    response = install_app(monkeypatch, store=store).get("/v1/characters")

    assert response.status_code == 200
    assert store.calls == [(20, None)]
