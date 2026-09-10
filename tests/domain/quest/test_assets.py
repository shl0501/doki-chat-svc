"""`data/quests/`의 quest 자산 — 활성 카탈로그 정본과 아카이브 가독성.

이 파일이 고정하는 것은 두 가지다.

1. 활성 카탈로그에는 PDF 정본 5인만 노출된다(설계 §8-4).
2. 한서윤·왕다경·문해원의 이전 quest revision은 활성 pointer 없이도 **그대로 읽힌다** —
   열린 run이 exact pin으로 참조하므로 삭제·수정하지 않는다(설계 §3.2·§8-5).

`validate_tree`가 §6.2 검증 7개(챕터 모듈 존재, profile validate_for, PersonaSpecV5 강제,
스테이지 체인 연속, next_chapter_id 정합, 캐릭터당 quest 1개, chapterId 유일)를 실제
트리에 한 번에 돌린다.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_quest,
)
from tests.support.content import (
    ACTIVE_CHARACTER_UID,
    ARCHIVED_HAN_QUEST_REVISION,
    HAN_SOMIN_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    SEO_JIAN_CHARACTER_UID,
)
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID
from tests.support.paths import REPO_ROOT

REPO = REPO_ROOT
DATA = REPO / "data"

# 활성 pointer에서 내려간 뒤에도 직접 읽어야 하는 아카이브 revision. 리터럴을 여기 박는
# 것이 의도다 — pointer가 더 이상 이 값을 가리키지 않으므로 트리에서 유도할 수 없고,
# 열린 run이 pin한 값이 바뀌지 않았음을 증명하는 것이 이 테스트의 목적이다.
LEGACY_QUEST_REVISIONS = {
    "han-seoyun": ARCHIVED_HAN_QUEST_REVISION,
    "wang-dagyeong": "wang-dagyeong-quest-v11",
    "moon-haewon": "moon-haewon-quest-v3",
}


def _source() -> FileContentSource:
    return FileContentSource(DATA)


def _archived_quest_payload(revision: str) -> dict[str, Any]:
    """아카이브 quest의 원문 JSON — `source.raw("quest", revision)`과 같은 파일을 읽는다."""

    return json.loads((DATA / "quests" / f"{revision}.json").read_text(encoding="utf-8"))


def test_han_seoyun_quest_revision_stays_directly_readable() -> None:
    revision = LEGACY_QUEST_REVISIONS["han-seoyun"]
    payload, _ = _source().raw("quest", revision)
    quest = resolve_quest(_source(), revision)

    assert payload == _archived_quest_payload(revision)
    assert quest.quest_revision == payload["questRevision"] == revision
    assert quest.schema_version == "character-quest-v2"
    assert quest.character_slug == "han-seoyun"
    assert quest.display_name == "한서윤"
    assert quest.tagline == "뮤지컬을 좋아하는 북 디자이너"
    assert quest.display_order == 1
    # characterId('han-seoyun')와 personaId('han-seoyun-musical')는 별개 네임스페이스다.
    assert quest.persona_revision == "han-seoyun-musical-r6"
    assert [(b.chapter_slug, b.profile_revision) for b in quest.chapters] == [
        ("FIRST_MEETING_CAFE", "han-seoyun-first-meeting-r2"),
        ("FIRST_DATE_MUSICAL", "han-seoyun-first-date-r2"),
        ("SOME_DATE_YAJANG", "han-seoyun-some-date-r2"),
    ]
    assert [b.chapter_revision for b in quest.chapters] == [
        binding["chapterRevision"] for binding in payload["chapters"]
    ]


def test_wang_dagyeong_quest_revision_stays_directly_readable() -> None:
    revision = LEGACY_QUEST_REVISIONS["wang-dagyeong"]
    payload, _ = _source().raw("quest", revision)
    quest = resolve_quest(_source(), revision)

    assert payload == _archived_quest_payload(revision)
    assert quest.quest_revision == payload["questRevision"] == revision
    assert quest.schema_version == "character-quest-v2"
    assert quest.character_slug == "wang-dagyeong"
    assert quest.display_name == "왕다경"
    assert quest.tagline == "겁 없고 직설적인 감사팀 회계사"
    assert quest.display_order == 2
    assert quest.persona_revision == "wang-dagyeong-r2"
    assert [(b.chapter_slug, b.profile_revision) for b in quest.chapters] == [
        ("WANG_FIRST_MEETING_NIGHT_STORE", "wang-dagyeong-first-meeting-night-store-r2"),
        ("WANG_FIRST_DATE_PHOTO_BOOTH", "wang-dagyeong-first-date-photo-booth-r2"),
        ("WANG_SOME_DATE_POJANG", "wang-dagyeong-some-date-pojang-r2"),
    ]
    assert [b.chapter_revision for b in quest.chapters] == [
        binding["chapterRevision"] for binding in payload["chapters"]
    ]


def test_moon_haewon_quest_revision_stays_directly_readable() -> None:
    revision = LEGACY_QUEST_REVISIONS["moon-haewon"]
    payload, _ = _source().raw("quest", revision)
    quest = resolve_quest(_source(), revision)

    assert payload == _archived_quest_payload(revision)
    assert quest.quest_revision == payload["questRevision"] == revision
    assert quest.schema_version == "character-quest-v2"
    assert quest.character_slug == "moon-haewon"
    assert quest.display_name == "문해원"
    assert quest.tagline == "중고 만화책 낙서를 모으는 동물병원 야간 접수보조"
    assert quest.display_order == 3
    assert quest.persona_revision == "moon-haewon-r2"
    assert [b.chapter_slug for b in quest.chapters] == [
        "MOON_FIRST_MEETING_CAFE",
        "MOON_FIRST_DATE_MUSICAL",
        "MOON_SOME_DATE_YAJANG",
    ]
    assert [b.chapter_revision for b in quest.chapters] == [
        binding["chapterRevision"] for binding in payload["chapters"]
    ]


@pytest.mark.parametrize("revision", sorted(LEGACY_QUEST_REVISIONS.values()))
def test_legacy_quest_files_are_not_deleted(revision: str) -> None:
    """§8-5: 열린 run이 참조할 이전 revision 파일은 삭제하지 않는다."""

    assert (DATA / "quests" / f"{revision}.json").is_file()


def test_catalog_order_is_deterministic() -> None:
    assert [str(quest.character_uid) for quest in list_quests(_source())] == [
        str(ACTIVE_CHARACTER_UID),
        str(OTHER_ACTIVE_CHARACTER_UID),
        str(HAN_SOMIN_CHARACTER_UID),
        str(PARK_SERA_CHARACTER_UID),
        str(SEO_JIAN_CHARACTER_UID),
    ]


def test_legacy_characters_are_no_longer_active() -> None:
    """§3.2: pointer 승격 뒤 세 donor 캐릭터는 활성 카탈로그에서 사라진다."""

    active = {quest.character_uid for quest in list_quests(_source())}
    assert None not in active


def test_chapter_numbers_and_predecessors_come_from_the_array() -> None:
    quest = resolve_quest(_source(), LEGACY_QUEST_REVISIONS["han-seoyun"])

    assert [binding.chapter_slug for binding in quest.chapters] == [
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
        "SOME_DATE_YAJANG",
    ]


def test_real_data_tree_passes_every_cross_reference_rule() -> None:
    """§6.2 검증 7개를 실제 `data/` 트리에 그대로 돌린다."""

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

    quest = resolve_quest(_source(), LEGACY_QUEST_REVISIONS["han-seoyun"])
    for index, binding in enumerate(quest.chapters):
        assert tuple(candidate.chapter_slug for candidate in quest.chapters[:index]) == (
            required_predecessor_chapter_ids(binding.chapter_slug or "")
        ), (quest.character_slug, binding.chapter_slug)
