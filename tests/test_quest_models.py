"""quest 자산 스키마 (`character-quest-v1`, 설계 §6.1).

**Phase 2에는 `data/quests/` 파일이 없다** — 저작은 Phase 3이다. 여기서는 payload를 손으로
만들어 파서만 고정한다.
"""

from __future__ import annotations

from typing import Any

import pytest

from relationship_quest_chat.domain.quest.models import (
    QUEST_SCHEMA_VERSION,
    QuestSpecError,
    parse_quest,
)

DIGEST = "0" * 64
REVISION = "fixture-quest-v1"


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schemaVersion": QUEST_SCHEMA_VERSION,
        "questRevision": REVISION,
        "characterId": "fixture-character",
        "display": {"name": "픽스처", "tagline": "테스트 전용", "order": 2},
        "personaRevision": "han-seoyun-musical-r5",
        "chapters": [
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p1"},
            {"chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "p2"},
            {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "p3"},
        ],
    }
    payload.update(overrides)
    return payload


def test_parses_the_reference_payload() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.quest_revision == REVISION
    assert quest.character_id == "fixture-character"
    assert quest.display_name == "픽스처"
    assert quest.tagline == "테스트 전용"
    assert quest.display_order == 2
    assert quest.persona_revision == "han-seoyun-musical-r5"
    assert quest.source_digest == DIGEST
    assert tuple(b.chapter_id for b in quest.chapters) == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    )


def test_chapter_number_is_one_based_array_position() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.chapter_number("FIRST_MEETING_CAFE") == 1
    assert quest.chapter_number("SOME_DATE_YAJANG") == 3


def test_predecessors_are_everything_earlier_in_the_array() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.predecessors("FIRST_MEETING_CAFE") == ()
    assert quest.predecessors("SOME_DATE_YAJANG") == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
    )


def test_binding_for_returns_the_chapter_profile_revision() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    assert quest.binding_for("FIRST_DATE_MUSICAL").profile_revision == "p2"


def test_binding_for_rejects_a_chapter_outside_the_quest() -> None:
    quest = parse_quest(REVISION, _payload(), DIGEST)

    with pytest.raises(QuestSpecError, match="chapter is not in this quest"):
        quest.binding_for("UNKNOWN_CHAPTER")


def test_rejects_a_key_that_differs_from_the_payload_revision() -> None:
    with pytest.raises(QuestSpecError, match="file name and questRevision differ"):
        parse_quest("fixture-quest-v2", _payload(), DIGEST)


def test_rejects_an_unsupported_schema_version() -> None:
    with pytest.raises(QuestSpecError, match="unsupported quest schema"):
        parse_quest(REVISION, _payload(schemaVersion="character-quest-v99"), DIGEST)


def test_rejects_unknown_or_missing_root_fields() -> None:
    payload = _payload()
    payload["extra"] = 1

    with pytest.raises(QuestSpecError, match="fields differ"):
        parse_quest(REVISION, payload, DIGEST)


def test_rejects_a_repeated_chapter_id() -> None:
    payload = _payload(
        chapters=[
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p1"},
            {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "p2"},
        ]
    )

    with pytest.raises(QuestSpecError, match="must not repeat a chapterId"):
        parse_quest(REVISION, payload, DIGEST)


def test_rejects_an_empty_chapter_array() -> None:
    with pytest.raises(QuestSpecError, match="at least one chapter"):
        parse_quest(REVISION, _payload(chapters=[]), DIGEST)


def test_display_order_may_be_null_but_the_key_is_required() -> None:
    quest = parse_quest(
        REVISION,
        _payload(display={"name": "픽스처", "tagline": "테스트 전용", "order": None}),
        DIGEST,
    )
    assert quest.display_order is None

    with pytest.raises(QuestSpecError, match="fields differ"):
        parse_quest(REVISION, _payload(display={"name": "a", "tagline": "b"}), DIGEST)


def test_rejects_a_non_integer_display_order() -> None:
    payload = _payload(display={"name": "픽스처", "tagline": "테스트 전용", "order": "2"})

    with pytest.raises(QuestSpecError, match="display.order must be null or an integer"):
        parse_quest(REVISION, payload, DIGEST)
