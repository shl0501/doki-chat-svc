from __future__ import annotations

from typing import Any

from relationship_quest_chat.application.errors import (
    CatalogUnresolvable,
    CharacterNotFound,
)
from relationship_quest_chat.application.run_handle import RunHandle
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.domain.content.resolvers import list_quests, resolve_quest_chapter
from relationship_quest_chat.domain.quest.models import QuestSpec
from relationship_quest_chat.ports.content_registry import ContentSourceError


class CatalogService:
    def __init__(self, handle: RunHandle) -> None:
        self._handle = handle

    def list_characters(self) -> list[dict[str, Any]]:
        """`GET /v1/characters`의 본문 — quest 정의(콘텐츠) × 챕터 모듈 registry(코드).

        소유권이 갈린다. 캐릭터 표시 문구와 **챕터 순서·`number`**는 quest가, 챕터 메타는
        모듈이 소유한다(`number`는 quest `chapters` 배열의 1-기반 인덱스이므로 모듈에
        없다). 정렬은 `list_quests()`가 이미 확정한 것을 그대로 쓴다 — 여기서 다시
        정렬하면 정본이 둘이 된다.

        해석 실패는 삼키지 않는다. quest pointer가 가리키는 정의를 못 읽거나 챕터 모듈이
        없으면 그 캐릭터만 빼는 대신 예외가 그대로 올라가 라우트에서 500이 된다 —
        publish 검증(§6.2)을 통과한 상태에서는 성립할 수 없는 조건이라 조용히 감추면
        "왜 안 보이지"가 어디서도 관측되지 않는다.
        """

        try:
            return [
                self._catalog_entry(quest)
                for quest in list_quests(self._handle._content_source)
            ]
        except (ContentSourceError, ValueError) as exc:
            raise CatalogUnresolvable(str(exc)) from exc

    def character_catalog(self, character_id: str) -> dict[str, Any]:
        """`GET /v1/characters/{characterId}` — 그 캐릭터 quest pointer와 챕터만 해석한다."""

        try:
            quest, _ = self._handle.quest_with_release(character_id)
            return self._catalog_entry(quest)
        except CharacterNotFound:
            raise
        except (ContentSourceError, ValueError) as exc:
            raise CatalogUnresolvable(str(exc)) from exc

    def _catalog_entry(self, quest: QuestSpec) -> dict[str, Any]:
        chapters: list[dict[str, Any]] = []
        for number, binding in enumerate(quest.chapters, start=1):
            resolved = (
                resolve_quest_chapter(self._handle._content_source, quest, binding.chapter_id)
                if binding.chapter_revision is not None
                else None
            )
            module = chapter_module(binding.chapter_id) if resolved is None else None
            chapters.append(
                {
                    "chapterId": binding.chapter_id,
                    "number": number,
                    "title": (
                        resolved.definition.display.title
                        if resolved is not None
                        else module.title
                    ),
                    "goal": (
                        resolved.definition.display.goal_summary
                        if resolved is not None
                        else module.goal_summary
                    ),
                    "turnLimit": (
                        resolved.definition.turn_limit
                        if resolved is not None
                        else module.turn_limit
                    ),
                    "entryStage": (
                        resolved.definition.entry_stage.value
                        if resolved is not None
                        else module.entry_stage.value
                    ),
                    "kernelReady": (
                        resolved.definition.display.kernel_ready
                        if resolved is not None
                        else module.kernel_ready
                    ),
                }
            )
        return {
            "characterId": quest.character_id,
            "name": quest.display_name,
            "tagline": quest.tagline,
            "chapters": chapters,
        }
