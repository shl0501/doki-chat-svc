from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    AggregateVersionRef,
    ChapterCatalogItem,
    RunContentBundle,
)


@dataclass(frozen=True, slots=True)
class CharacterSummary:
    character_uid: UUID
    character_slug: str | None
    name: str
    tagline: str
    display_order: int
    #: 이 릴리스가 그 캐릭터로 나르는 콘텐츠 언어의 정렬 집합. 최소 기본 언어 하나다.
    available_locales: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CharacterDetail:
    character_uid: UUID
    character_slug: str | None
    name: str
    tagline: str
    display_order: int
    chapters: tuple[ChapterCatalogItem, ...]
    #: 이 릴리스가 그 캐릭터로 나르는 콘텐츠 언어의 정렬 집합. 최소 기본 언어 하나다.
    available_locales: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CatalogPage:
    items: tuple[CharacterSummary, ...]
    next_cursor: str | None


class CatalogRepository(Protocol):
    def list_characters(self, *, limit: int = 20, cursor: str | None = None) -> CatalogPage: ...

    def character_detail(
        self, character_uid: UUID, *, release_id: str | None = None
    ) -> CharacterDetail: ...

    def current_head(self) -> str | None: ...


class RunContentRepository(Protocol):
    def run_content(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        release_id: str | None = None,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> RunContentBundle: ...

    def pinned_run_content(self, ref: AggregateVersionRef) -> RunContentBundle: ...


class ContentRepository(CatalogRepository, RunContentRepository, Protocol):
    pass


__all__ = [
    "CatalogPage",
    "CatalogRepository",
    "CharacterDetail",
    "CharacterSummary",
    "ContentRepository",
    "RunContentRepository",
]
