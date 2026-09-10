from __future__ import annotations

from dataclasses import replace

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.chapter.contract import ChapterMode
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.relationship.models import Stage
from tests.support.content import DATA
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH2_UID,
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)


def _content():
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    return quest, resolve_quest_chapter(source, quest, PARK_SERA_VIDEO_CALL_UID)


def test_park_sera_quest_binds_the_video_call_as_fourth_chapter() -> None:
    quest, content = _content()
    assert [b.chapter_uid for b in quest.chapters][-1] == PARK_SERA_VIDEO_CALL_UID
    assert quest.predecessors(PARK_SERA_VIDEO_CALL_UID) == (
        PARK_SERA_CH1_UID,
        PARK_SERA_CH2_UID,
        PARK_SERA_CH3_UID,
    )
    assert content.contract.mode is ChapterMode.FREE_CHAT
    assert content.contract.entry_stage is Stage.DATING
    assert content.contract.turn_limit is None
    assert content.contract.next_chapter_id is None


def test_video_call_resolves_three_backgrounds_with_place_only_assets() -> None:
    _quest, content = _content()
    assert set(content.background_assets) == {"CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"}
    assert content.assets is content.background_assets["HOTEL_LOUNGE"] or (
        content.assets.chapter_asset_id
        == content.background_assets["HOTEL_LOUNGE"].chapter_asset_id
    )
    for assets in content.background_assets.values():
        assert assets.chapter_key == "PARK_SERA_VIDEO_CALL"
        assert assets.relationship_canon == ()
        assert "통화" in assets.scene_facts[0]
        assert not any("썸" in fact or "고백" in fact for fact in assets.scene_facts)


def test_third_chapter_settlement_still_names_no_next_chapter() -> None:
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    ch3 = resolve_quest_chapter(source, quest, PARK_SERA_CH3_UID)
    assert ch3.contract.next_chapter_id is None


def test_real_tree_validates_and_compiles_with_background_assets() -> None:
    tree = load_data_tree(DATA)
    validate_tree(tree)
    release = AggregateCompiler(DATA).compile(tree, GenerationModelConfigSelection.defaults())
    chapter = next(c for c in release.chapters if c.chapter_uid == PARK_SERA_VIDEO_CALL_UID)
    assert chapter.turn_limit is None
    assert chapter.number == 4
    assert set(chapter.payload["backgroundAssets"]) == {"CLUB", "HOTEL_CAFE", "HOTEL_LOUNGE"}
    assert chapter.payload["splitPromptBundle"]["assessment"] is None


def test_successor_scan_skips_a_gate_less_chapter_in_the_middle() -> None:
    """게이트 없는 챕터가 중간에 끼어도 다음 관문은 그 **뒤의** 게이트 챕터다.

    `compiled_repository._materialize_compiled`와 `chapter_close._next_chapter_uid`는
    이미 앞으로 스캔한다. resolver만 바로 다음 하나를 보고 "다음 없음"이라고 답하면
    같은 릴리스에서 세 곳의 답이 갈라진다. 현재 저작 트리는 통화가 마지막이라 이 순서를
    만들 수 없으므로 quest 바인딩 순서만 바꿔 확인한다.
    """

    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    by_uid = {binding.chapter_uid: binding for binding in quest.chapters}
    reordered = replace(
        quest,
        chapters=(
            by_uid[PARK_SERA_CH1_UID],
            by_uid[PARK_SERA_CH2_UID],
            by_uid[PARK_SERA_VIDEO_CALL_UID],
            by_uid[PARK_SERA_CH3_UID],
        ),
    )

    ch2 = resolve_quest_chapter(source, reordered, PARK_SERA_CH2_UID)
    ch3 = resolve_quest_chapter(source, reordered, PARK_SERA_CH3_UID)

    assert ch2.contract.next_chapter_id == "PARK_SERA_DATE_HOTEL_LOUNGE"
    assert ch3.contract.next_chapter_id is None
