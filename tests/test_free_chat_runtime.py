"""FREE_CHAT 런타임: 턴 예산·정산·assessment가 모두 없는 챕터의 거동."""

from __future__ import annotations

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterRuntimeViolation,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from tests.content_contracts import DATA
from tests.free_chat_contracts import (
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
    PARK_SERA_VIDEO_CALL_UID,
)


def _start(chapter_uid):
    source = FileContentSource(DATA)
    quest = quest_for_character_uid(source, PARK_SERA_CHARACTER_UID)
    content = resolve_quest_chapter(source, quest, chapter_uid)
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "run_x",
        contract=content.contract,
        initial_state=content.definition.initial_state,
        assets=content.assets,
    )
    return runtime, snapshot


def test_free_chat_never_resolves_on_turn_count() -> None:
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    for turn in range(1, 26):
        snap = runtime.commit_dialogue(
            snap, user_message=f"u{turn}", character_dialogue=f"c{turn}"
        )
        assert snap.status is ChapterStatus.ACTIVE
    assert len(snap.dialogue_turns) == 25
    assert snap.settlement_cutoff_turn is None


def test_gated_chapter_still_resolves_at_its_budget() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    for turn in range(1, 11):
        snap = runtime.commit_dialogue(
            snap, user_message=f"u{turn}", character_dialogue=f"c{turn}"
        )
    assert snap.status is ChapterStatus.RESOLVING


def test_end_without_settlement_closes_an_active_free_chat() -> None:
    runtime, snap = _start(PARK_SERA_VIDEO_CALL_UID)
    snap = runtime.commit_dialogue(snap, user_message="u", character_dialogue="c")
    ended = runtime.end_without_settlement(snap)
    assert ended.status is ChapterStatus.COMPLETED
    assert ended.settlement is None
    assert runtime.end_without_settlement(ended).status is ChapterStatus.COMPLETED


def test_end_without_settlement_refuses_gated_chapters() -> None:
    runtime, snap = _start(PARK_SERA_CH3_UID)
    with pytest.raises(ChapterRuntimeViolation, match="requires a settlement"):
        runtime.end_without_settlement(snap)


def test_free_chat_turn_routes_nothing_and_enqueues_no_assessment() -> None:
    """Task 9의 통화 playthrough 헬퍼가 생긴 뒤 활성화한다."""
    pytest.skip("enabled in Task 9")
