"""`data/quests/`의 현행 quest 자산 2종 — pin 문자열과 교차 참조 정본.

이 파일이 고정하는 것은 두 가지다.

1. 두 quest가 실제 존재하는 persona/relationship profile revision과 챕터 모듈을 지목한다
   (`validate_tree`가 §6.2 검증 7개를 한 번에 돌린다).
2. pin 문자열 자체 — 서빙 arm(`poc_api`)과 평가 arm(`evaluation/cli.py`)이 이후
   태스크에서 이 값을 유일한 정본으로 읽으므로, 오타가 여기서 먼저 걸려야 한다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    quest_for_character,
)

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"


def _source() -> FileContentSource:
    return FileContentSource(DATA)


def _pointer_current_quest_payload(character_id: str) -> dict[str, Any]:
    """pointer-현행 quest revision과 그 원문 JSON을, 코드가 아니라 트리에서 직접 읽는다.

    `tests/test_file_content_source.py::test_quest_pointers_come_from_the_authored_tree`와
    같은 raw-JSON 패턴이다 — revision 리터럴을 테스트에 박으면 다음 재발급(`bump`)마다
    이 파일을 다시 고쳐야 한다.
    """

    manifest = json.loads(
        (DATA / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    quest_revision = next(
        item["revision"]
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["key"] == character_id and item["state"] == "ACTIVE"
    )
    return json.loads((DATA / "quests" / f"{quest_revision}.json").read_text(encoding="utf-8"))


def test_han_seoyun_quest_pins_the_r5_wire() -> None:
    quest = quest_for_character(_source(), "han-seoyun")
    payload = _pointer_current_quest_payload("han-seoyun")

    assert quest.quest_revision == payload["questRevision"]
    assert quest.schema_version == "character-quest-v2"
    assert quest.character_id == "han-seoyun"
    assert quest.display_name == "한서윤"
    assert quest.tagline == "뮤지컬을 좋아하는 북 디자이너"
    assert quest.display_order == 1
    # characterId('han-seoyun')와 personaId('han-seoyun-musical')는 별개 네임스페이스다.
    assert quest.persona_revision == "han-seoyun-musical-r6"
    assert [(b.chapter_id, b.profile_revision) for b in quest.chapters] == [
        ("FIRST_MEETING_CAFE", "han-seoyun-first-meeting-r2"),
        ("FIRST_DATE_MUSICAL", "han-seoyun-first-date-r2"),
        ("SOME_DATE_YAJANG", "han-seoyun-some-date-r2"),
    ]
    assert [b.chapter_revision for b in quest.chapters] == [
        binding["chapterRevision"] for binding in payload["chapters"]
    ]


def test_wang_dagyeong_quest_pins_its_own_persona_and_profiles() -> None:
    quest = quest_for_character(_source(), "wang-dagyeong")
    payload = _pointer_current_quest_payload("wang-dagyeong")

    assert quest.quest_revision == payload["questRevision"]
    assert quest.schema_version == "character-quest-v2"
    assert quest.character_id == "wang-dagyeong"
    assert quest.display_name == "왕다경"
    assert quest.tagline == "겁 없고 직설적인 감사팀 회계사"
    assert quest.display_order == 2
    assert quest.persona_revision == "wang-dagyeong-r2"
    assert [(b.chapter_id, b.profile_revision) for b in quest.chapters] == [
        ("WANG_FIRST_MEETING_NIGHT_STORE", "wang-dagyeong-first-meeting-night-store-r2"),
        ("WANG_FIRST_DATE_PHOTO_BOOTH", "wang-dagyeong-first-date-photo-booth-r2"),
        ("WANG_SOME_DATE_POJANG", "wang-dagyeong-some-date-pojang-r2"),
    ]
    assert [b.chapter_revision for b in quest.chapters] == [
        binding["chapterRevision"] for binding in payload["chapters"]
    ]


def test_catalog_order_is_deterministic() -> None:
    assert [quest.character_id for quest in list_quests(_source())] == [
        "han-seoyun",
        "wang-dagyeong",
        "moon-haewon",
    ]


def test_chapter_numbers_and_predecessors_come_from_the_array() -> None:
    quest = quest_for_character(_source(), "han-seoyun")

    assert quest.chapter_number("FIRST_MEETING_CAFE") == 1
    assert quest.chapter_number("SOME_DATE_YAJANG") == 3
    assert quest.predecessors("FIRST_MEETING_CAFE") == ()
    assert quest.predecessors("SOME_DATE_YAJANG") == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
    )


def test_real_data_tree_passes_every_cross_reference_rule() -> None:
    """§6.2 검증 7개(챕터 모듈 존재, profile validate_for, PersonaSpecV5 강제,
    스테이지 체인 연속, next_chapter_id 정합, 캐릭터당 quest 1개, chapterId 유일)를
    실제 `data/` 트리에 그대로 돌린다."""

    validate_tree(load_data_tree(DATA))


def test_quest_sequences_agree_with_the_legacy_predecessor_table() -> None:
    """§9.4: 선행 정본이 두 곳으로 갈라지지 않게 못 박는다.

    `_REQUIRED_PREDECESSOR_CHAPTER_IDS`는 평가·레거시 호출자를 위해 남지만, 한서윤
    quest에서 유도한 선행 목록과 **반드시** 같아야 한다. 왕다경은 전용 chapterId를
    쓰므로 이 글로벌 테이블의 대상이 아니다.
    """

    from relationship_quest_chat.domain.chapter.transcript import (
        required_predecessor_chapter_ids,
    )

    quest = quest_for_character(_source(), "han-seoyun")
    for binding in quest.chapters:
        assert quest.predecessors(binding.chapter_id) == (
            required_predecessor_chapter_ids(binding.chapter_id)
        ), (quest.character_id, binding.chapter_id)
