from __future__ import annotations

from typing import Any
from uuid import UUID

from relationship_quest_chat.ports.content_repository import CatalogRepository


class CatalogService:
    def __init__(self, repository: CatalogRepository) -> None:
        self._repository = repository

    def list_characters(
        self, limit: int = 20, cursor: str | None = None
    ) -> dict[str, Any]:
        page = self._repository.list_characters(limit=limit, cursor=cursor)
        return {
            "items": [
                {
                    "characterUid": str(item.character_uid),
                    "characterSlug": item.character_slug,
                    "name": item.name,
                    "tagline": item.tagline,
                    "displayOrder": item.display_order,
                    "availableLocales": list(item.available_locales),
                }
                for item in page.items
            ],
            "nextCursor": page.next_cursor,
        }

    def character_catalog(self, character_uid: UUID) -> dict[str, Any]:
        detail = self._repository.character_detail(character_uid)
        return {
            "characterUid": str(detail.character_uid),
            "characterSlug": detail.character_slug,
            "name": detail.name,
            "tagline": detail.tagline,
            "displayOrder": detail.display_order,
            "availableLocales": list(detail.available_locales),
            "chapters": [
                {
                    "chapterUid": str(chapter.chapter_uid),
                    "chapterSlug": chapter.chapter_slug,
                    "chapterRevision": chapter.source_chapter_revision,
                    "number": chapter.number,
                    "title": chapter.title,
                    "goal": chapter.goal,
                    "turnLimit": chapter.turn_limit,
                    "entryStage": chapter.entry_stage,
                    "kernelReady": chapter.kernel_ready,
                    "mode": chapter.mode,
                    "backgrounds": list(chapter.backgrounds),
                }
                for chapter in detail.chapters
            ],
        }
