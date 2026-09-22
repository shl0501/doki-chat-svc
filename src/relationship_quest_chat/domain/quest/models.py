"""캐릭터 quest 자산 (`character-quest-v1` ~ `character-quest-v4`).

quest는 "누가 어떤 챕터를 어떤 내용으로 겪는가"를 소유한다. 챕터 **구조**는 코드(챕터 모듈
registry)가, 챕터 **순서와 챕터별 프로필**은 이 스펙이 소유한다. 시퀀스와 선행 DAG는 전부
`chapters` 배열 순서에서 파생된다 — `chapters[i]`의 선행은 `chapters[0..i-1]`이다.

`display.order` 키는 **있어야 하고** 값은 정수 또는 `null`이다(저장소의 exact-field 규약).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.content.locale_field import without_locale

QUEST_SCHEMA_VERSION = "character-quest-v1"
QUEST_SCHEMA_VERSION_V2 = "character-quest-v2"
QUEST_SCHEMA_VERSION_V3 = "character-quest-v3"
QUEST_SCHEMA_VERSION_V4 = "character-quest-v4"

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)

_ROOT_FIELDS = frozenset(
    {"schemaVersion", "questRevision", "characterId", "display", "personaRevision", "chapters"}
)
_ROOT_FIELDS_V3 = _ROOT_FIELDS | {"characterUid"}
_ROOT_REQUIRED_FIELDS_V4 = frozenset(
    {
        "schemaVersion",
        "questRevision",
        "characterUid",
        "display",
        "personaRevision",
        "chapters",
    }
)
_ROOT_OPTIONAL_FIELDS_V4 = frozenset({"characterSlug"})
_DISPLAY_FIELDS = frozenset({"name", "tagline", "order"})
_CHAPTER_FIELDS_V1 = frozenset({"chapterId", "profileRevision"})
_CHAPTER_FIELDS_V2 = frozenset(
    {"chapterId", "chapterRevision", "profileRevision"}
)
_CHAPTER_FIELDS_V3 = _CHAPTER_FIELDS_V2 | {"chapterUid"}
_CHAPTER_REQUIRED_FIELDS_V4 = frozenset(
    {"chapterUid", "chapterRevision", "profileRevision"}
)
_CHAPTER_OPTIONAL_FIELDS_V4 = frozenset({"chapterSlug"})


class QuestSpecError(ValueError):
    """quest 자산의 스키마 위반."""


@dataclass(frozen=True, slots=True)
class QuestChapterBinding:
    chapter_slug: str | None
    profile_revision: str
    # v1 left chapter behavior implicit in code. v2 pins the authored chapter
    # definition and therefore the complete content closure for a run.
    chapter_revision: str | None = None
    chapter_uid: UUID | None = None


@dataclass(frozen=True, slots=True)
class QuestSpec:
    schema_version: str
    quest_revision: str
    character_slug: str | None
    display_name: str
    tagline: str
    display_order: int | None
    persona_revision: str
    chapters: tuple[QuestChapterBinding, ...]
    source_digest: str
    character_uid: UUID | None = None

    def __post_init__(self) -> None:
        if not self.chapters:
            raise QuestSpecError("quest must bind at least one chapter")
        chapter_uids = [
            binding.chapter_uid
            for binding in self.chapters
            if binding.chapter_uid is not None
        ]
        if len(chapter_uids) != len(set(chapter_uids)):
            raise QuestSpecError("quest chapters must not repeat chapterUid")

    def binding_for(self, chapter_uid: UUID) -> QuestChapterBinding:
        for binding in self.chapters:
            if binding.chapter_uid == chapter_uid:
                return binding
        raise QuestSpecError(f"chapter is not in this quest: {chapter_uid}")

    def chapter_number(self, chapter_uid: UUID) -> int:
        """1-기반 배열 위치. 카탈로그의 `number`가 이 값이다(§9.1)."""

        for index, binding in enumerate(self.chapters):
            if binding.chapter_uid == chapter_uid:
                return index + 1
        raise QuestSpecError(f"chapter is not in this quest: {chapter_uid}")

    def predecessors(self, chapter_uid: UUID) -> tuple[UUID, ...]:
        """이 챕터보다 앞선 챕터 전부 — carryover 선행 검증의 정본이 된다(§9.4)."""

        index = self.chapter_number(chapter_uid) - 1
        return tuple(
            binding.chapter_uid
            for binding in self.chapters[:index]
            if binding.chapter_uid is not None
        )


def parse_quest(key: str, payload: dict[str, Any], digest: str) -> QuestSpec:
    """저장소 중립 quest 파서. `key == payload["questRevision"]`을 검증한다."""
    payload = without_locale(payload)

    if "schemaVersion" not in payload:
        _require_fields(
            payload,
            frozenset({"schemaVersion"}),
            frozenset(payload),
            "quest",
        )
    schema_version = payload.get("schemaVersion")
    if schema_version not in {
        QUEST_SCHEMA_VERSION,
        QUEST_SCHEMA_VERSION_V2,
        QUEST_SCHEMA_VERSION_V3,
        QUEST_SCHEMA_VERSION_V4,
    }:
        raise QuestSpecError(f"unsupported quest schema: {payload['schemaVersion']}")
    if schema_version == QUEST_SCHEMA_VERSION_V4:
        _require_fields(
            payload,
            _ROOT_REQUIRED_FIELDS_V4,
            _ROOT_OPTIONAL_FIELDS_V4,
            "quest",
        )
    else:
        root_fields = (
            _ROOT_FIELDS_V3
            if schema_version == QUEST_SCHEMA_VERSION_V3
            else _ROOT_FIELDS
        )
        _require_exact_fields(payload, root_fields, "quest")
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
    if schema_version in {QUEST_SCHEMA_VERSION, QUEST_SCHEMA_VERSION_V2}:
        chapter_slugs = [binding.chapter_slug for binding in chapters]
        if len(chapter_slugs) != len(set(chapter_slugs)):
            raise QuestSpecError("quest chapters must not repeat a chapterId")
    return QuestSpec(
        schema_version=schema_version,
        quest_revision=payload["questRevision"],
        character_slug=(
            _optional_slug(payload.get("characterSlug"), "characterSlug")
            if schema_version == QUEST_SCHEMA_VERSION_V4
            else _text(payload["characterId"], "characterId")
        ),
        display_name=_text(display["name"], "display.name"),
        tagline=_text(display["tagline"], "display.tagline"),
        display_order=order,
        persona_revision=_text(payload["personaRevision"], "personaRevision"),
        chapters=chapters,
        source_digest=_text(digest, "digest"),
        character_uid=(
            _uuid(payload["characterUid"], "characterUid")
            if schema_version in {QUEST_SCHEMA_VERSION_V3, QUEST_SCHEMA_VERSION_V4}
            else None
        ),
    )


def _binding(value: object, path: str, *, schema_version: str) -> QuestChapterBinding:
    payload = _object(value, path)
    if schema_version == QUEST_SCHEMA_VERSION_V4:
        _require_fields(
            payload,
            _CHAPTER_REQUIRED_FIELDS_V4,
            _CHAPTER_OPTIONAL_FIELDS_V4,
            path,
        )
    elif schema_version == QUEST_SCHEMA_VERSION_V3:
        fields = _CHAPTER_FIELDS_V3
    elif schema_version == QUEST_SCHEMA_VERSION_V2:
        fields = _CHAPTER_FIELDS_V2
    else:
        fields = _CHAPTER_FIELDS_V1
    if schema_version != QUEST_SCHEMA_VERSION_V4:
        _require_exact_fields(payload, fields, path)
    return QuestChapterBinding(
        chapter_slug=(
            _optional_slug(payload.get("chapterSlug"), f"{path}.chapterSlug")
            if schema_version == QUEST_SCHEMA_VERSION_V4
            else _text(payload["chapterId"], f"{path}.chapterId")
        ),
        profile_revision=_text(payload["profileRevision"], f"{path}.profileRevision"),
        chapter_revision=(
            _text(payload["chapterRevision"], f"{path}.chapterRevision")
            if schema_version
            in {
                QUEST_SCHEMA_VERSION_V2,
                QUEST_SCHEMA_VERSION_V3,
                QUEST_SCHEMA_VERSION_V4,
            }
            else None
        ),
        chapter_uid=(
            _uuid(payload["chapterUid"], f"{path}.chapterUid")
            if schema_version in {QUEST_SCHEMA_VERSION_V3, QUEST_SCHEMA_VERSION_V4}
            else None
        ),
    )


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str], path: str) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise QuestSpecError(f"{path} fields differ; missing={missing}, unknown={unknown}")


def _require_fields(
    payload: dict[str, Any],
    required: frozenset[str],
    optional: frozenset[str],
    path: str,
) -> None:
    actual = frozenset(payload)
    missing = sorted(required - actual)
    unknown = sorted(actual - required - optional)
    if missing or unknown:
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


def _optional_slug(value: object, path: str) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise QuestSpecError(f"{path} must be null or text")


def _uuid(value: object, path: str) -> UUID:
    if not isinstance(value, str):
        raise QuestSpecError(f"{path} must be a lowercase RFC 4122 UUID")
    text = value
    if not _UUID_RE.match(text):
        raise QuestSpecError(f"{path} must be a lowercase RFC 4122 UUID")
    return UUID(text)


__all__ = [
    "QUEST_SCHEMA_VERSION",
    "QUEST_SCHEMA_VERSION_V2",
    "QUEST_SCHEMA_VERSION_V3",
    "QUEST_SCHEMA_VERSION_V4",
    "QuestChapterBinding",
    "QuestSpec",
    "QuestSpecError",
    "parse_quest",
]
