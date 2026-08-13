"""캐릭터 quest 자산 (`character-quest-v1` / `character-quest-v2`).

quest는 "누가 어떤 챕터를 어떤 내용으로 겪는가"를 소유한다. 챕터 **구조**는 코드(챕터 모듈
registry)가, 챕터 **순서와 챕터별 프로필**은 이 스펙이 소유한다. 시퀀스와 선행 DAG는 전부
`chapters` 배열 순서에서 파생된다 — `chapters[i]`의 선행은 `chapters[0..i-1]`이다.

`characterId`와 `personaId`는 별개 네임스페이스다 — 실제로 다르다(`han-seoyun` ↔
`han-seoyun-musical`). 둘의 일치를 요구하지 않는다.

`display.order` 키는 **있어야 하고** 값은 정수 또는 `null`이다(저장소의 exact-field 규약).
`null`이면 카탈로그가 `characterId` 사전순으로 정렬한다(§10.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

QUEST_SCHEMA_VERSION = "character-quest-v1"
QUEST_SCHEMA_VERSION_V2 = "character-quest-v2"

_ROOT_FIELDS = frozenset(
    {"schemaVersion", "questRevision", "characterId", "display", "personaRevision", "chapters"}
)
_DISPLAY_FIELDS = frozenset({"name", "tagline", "order"})
_CHAPTER_FIELDS_V1 = frozenset({"chapterId", "profileRevision"})
_CHAPTER_FIELDS_V2 = frozenset(
    {"chapterId", "chapterRevision", "profileRevision"}
)


class QuestSpecError(ValueError):
    """quest 자산의 스키마 위반."""


@dataclass(frozen=True, slots=True)
class QuestChapterBinding:
    chapter_id: str
    profile_revision: str
    # v1 left chapter behavior implicit in code. v2 pins the authored chapter
    # definition and therefore the complete content closure for a run.
    chapter_revision: str | None = None


@dataclass(frozen=True, slots=True)
class QuestSpec:
    schema_version: str
    quest_revision: str
    character_id: str
    display_name: str
    tagline: str
    display_order: int | None
    persona_revision: str
    chapters: tuple[QuestChapterBinding, ...]
    source_digest: str

    def __post_init__(self) -> None:
        if not self.chapters:
            raise QuestSpecError("quest must bind at least one chapter")
        chapter_ids = [binding.chapter_id for binding in self.chapters]
        if len(chapter_ids) != len(set(chapter_ids)):
            raise QuestSpecError("quest chapters must not repeat a chapterId")

    def binding_for(self, chapter_id: str) -> QuestChapterBinding:
        for binding in self.chapters:
            if binding.chapter_id == chapter_id:
                return binding
        raise QuestSpecError(f"chapter is not in this quest: {chapter_id}")

    def chapter_number(self, chapter_id: str) -> int:
        """1-기반 배열 위치. 카탈로그의 `number`가 이 값이다(§9.1)."""

        for index, binding in enumerate(self.chapters):
            if binding.chapter_id == chapter_id:
                return index + 1
        raise QuestSpecError(f"chapter is not in this quest: {chapter_id}")

    def predecessors(self, chapter_id: str) -> tuple[str, ...]:
        """이 챕터보다 앞선 챕터 전부 — carryover 선행 검증의 정본이 된다(§9.4)."""

        index = self.chapter_number(chapter_id) - 1
        return tuple(binding.chapter_id for binding in self.chapters[:index])


def parse_quest(key: str, payload: dict[str, Any], digest: str) -> QuestSpec:
    """저장소 중립 quest 파서. `key == payload["questRevision"]`을 검증한다."""

    _require_exact_fields(payload, _ROOT_FIELDS, "quest")
    schema_version = payload["schemaVersion"]
    if schema_version not in {QUEST_SCHEMA_VERSION, QUEST_SCHEMA_VERSION_V2}:
        raise QuestSpecError(f"unsupported quest schema: {payload['schemaVersion']}")
    if _text(payload["questRevision"], "questRevision") != key:
        raise QuestSpecError("quest file name and questRevision differ")
    display = _object(payload["display"], "display")
    _require_exact_fields(display, _DISPLAY_FIELDS, "display")
    order = display["order"]
    if order is not None and type(order) is not int:
        raise QuestSpecError("display.order must be null or an integer")
    chapters = tuple(
        _binding(value, f"chapters[{index}]", schema_version=schema_version)
        for index, value in enumerate(_list(payload["chapters"], "chapters"))
    )
    return QuestSpec(
        schema_version=schema_version,
        quest_revision=payload["questRevision"],
        character_id=_text(payload["characterId"], "characterId"),
        display_name=_text(display["name"], "display.name"),
        tagline=_text(display["tagline"], "display.tagline"),
        display_order=order,
        persona_revision=_text(payload["personaRevision"], "personaRevision"),
        chapters=chapters,
        source_digest=_text(digest, "digest"),
    )


def _binding(value: object, path: str, *, schema_version: str) -> QuestChapterBinding:
    payload = _object(value, path)
    fields = (
        _CHAPTER_FIELDS_V2
        if schema_version == QUEST_SCHEMA_VERSION_V2
        else _CHAPTER_FIELDS_V1
    )
    _require_exact_fields(payload, fields, path)
    return QuestChapterBinding(
        chapter_id=_text(payload["chapterId"], f"{path}.chapterId"),
        profile_revision=_text(payload["profileRevision"], f"{path}.profileRevision"),
        chapter_revision=(
            _text(payload["chapterRevision"], f"{path}.chapterRevision")
            if schema_version == QUEST_SCHEMA_VERSION_V2
            else None
        ),
    )


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise QuestSpecError(f"{path} fields differ; missing={missing}, unknown={unknown}")


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise QuestSpecError(f"{path} must be an object")
    return value


def _list(value: object, path: str) -> list[object]:
    if not isinstance(value, list):
        raise QuestSpecError(f"{path} must be a list")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QuestSpecError(f"{path} must be non-empty text")
    return value


__all__ = [
    "QUEST_SCHEMA_VERSION",
    "QUEST_SCHEMA_VERSION_V2",
    "QuestChapterBinding",
    "QuestSpec",
    "QuestSpecError",
    "parse_quest",
]
