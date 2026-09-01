from __future__ import annotations

from typing import Any
from uuid import UUID

from relationship_quest_chat.application.errors import (
    CatalogUnresolvable,
    CharacterNotFound,
)
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.domain.content.resolvers import list_quests, resolve_quest_chapter
from relationship_quest_chat.domain.quest.models import QuestSpec
from relationship_quest_chat.ports.content_registry import ContentSourceError


class CatalogService:
    def __init__(self, handle: RunHandle) -> None:
        self._handle = handle

    def list_characters(self) -> list[dict[str, Any]]:
        """`GET /v1/characters`의 본문 — quest 정의 × chapter definition 표시 메타.

        캐릭터 표시 문구와 **챕터 순서·`number`**는 quest가 소유한다(`number`는 quest
        `chapters` 배열의 1-기반 인덱스). 챕터 메타(title/goal/turnLimit/entryStage/
        kernelReady)는 pin된 `ChapterDefinition`에서만 온다. `chapterRevision`이 없는
        바인딩(historical quest-v1)은 카탈로그에서 빼고, 그 캐릭터 전체를 500 내지
        않는다. 정렬은 `list_quests()`가 이미 확정한 것을 그대로 쓴다.

        quest pointer가 가리키는 정의 자체를 못 읽거나, pin된 chapter definition을
        resolve하지 못하면 예외가 그대로 올라가 라우트에서 500이 된다 — publish
        검증을 통과한 상태에서는 성립할 수 없는 조건이라 조용히 감추면 안 된다.
        """

        try:
            return [
                self._catalog_entry(quest) for quest in list_quests(self._handle._content_source)
            ]
        except (ContentSourceError, ValueError) as exc:
            raise CatalogUnresolvable(str(exc)) from exc

    def character_catalog(self, character_uid: UUID) -> dict[str, Any]:
        """Resolve one character catalog through its canonical UID pointer."""

        try:
            quest, _ = self._handle.quest_with_release(character_uid)
            return self._catalog_entry(quest)
        except CharacterNotFound:
            raise
        except (ContentSourceError, ValueError) as exc:
            raise CatalogUnresolvable(str(exc)) from exc

    def _catalog_entry(self, quest: QuestSpec) -> dict[str, Any]:
        chapters: list[dict[str, Any]] = []
        for number, binding in enumerate(quest.chapters, start=1):
            if binding.chapter_revision is None or binding.chapter_uid is None:
                raise ValueError("active Quest binding is missing canonical identity")
            resolved = resolve_quest_chapter(
                self._handle._content_source, quest, binding.chapter_uid
            )
            definition = resolved.definition
            chapter_entry = {
                "chapterUid": str(binding.chapter_uid),
                "chapterSlug": binding.chapter_slug,
                "chapterRevision": binding.chapter_revision,
                "number": number,
                "title": definition.display.title,
                "goal": definition.display.goal_summary,
                "turnLimit": definition.turn_limit,
                "entryStage": definition.entry_stage.value,
                "kernelReady": definition.display.kernel_ready,
            }
            chapters.append(chapter_entry)
        if quest.character_uid is None:
            raise ValueError("active Quest is missing character_uid")
        entry = {
            "characterUid": str(quest.character_uid),
            "characterSlug": quest.character_slug,
            "name": quest.display_name,
            "tagline": quest.tagline,
            "chapters": chapters,
        }
        return entry
