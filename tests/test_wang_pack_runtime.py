"""Exact archived Wang Dagyeong runtime behavior.

Wang is no longer served by an active v4 Quest, so these tests never borrow an
active character/chapter UID. They resolve the immutable Wang Quest revision and
exercise its authored definitions directly through the real chapter runtime helpers.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.run_support import (
    CHAPTER_OPENING_LINE,
    resolve_meeting_context,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.module_registry import (
    UnknownChapterModule,
    chapter_module,
)
from tests.content_contracts import (
    ARCHIVED_WANG_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
)

_WANG_QUEST = archived_quest_spec(ARCHIVED_WANG_QUEST_REVISION)
_WANG_CH1_CONTENT = archived_chapter_content(
    ARCHIVED_WANG_QUEST_REVISION,
    "WANG_FIRST_MEETING_NIGHT_STORE",
)
_WANG_CH2_CONTENT = archived_chapter_content(
    ARCHIVED_WANG_QUEST_REVISION,
    "WANG_FIRST_DATE_PHOTO_BOOTH",
)


def test_wang_catalog_is_the_exact_archived_photo_pack() -> None:
    assert _WANG_QUEST.quest_revision == ARCHIVED_WANG_QUEST_REVISION
    assert [
        _WANG_CH1_CONTENT.definition.chapter_key,
        _WANG_CH2_CONTENT.definition.chapter_key,
    ] == [
        "WANG_FIRST_MEETING_NIGHT_STORE",
        "WANG_FIRST_DATE_PHOTO_BOOTH",
    ]
    assert _WANG_CH1_CONTENT.binding.chapter_revision == (
        _WANG_CH1_CONTENT.definition.chapter_revision
    )
    assert _WANG_CH2_CONTENT.binding.chapter_revision == (
        _WANG_CH2_CONTENT.definition.chapter_revision
    )
    assert _WANG_CH1_CONTENT.definition.display.title == "친해지기"
    assert (
        _WANG_CH1_CONTENT.definition.display.goal_summary
        == "대화를 나누고 다음 만남을 신청해 수락받는다"
    )


def test_wang_exact_first_chapter_starts_through_the_real_runtime_without_a_module() -> None:
    with pytest.raises(UnknownChapterModule):
        chapter_module(_WANG_CH1_CONTENT.definition.chapter_key)

    snapshot = ChapterRuntime().start(
        "run-wang-archived-opening",
        contract=_WANG_CH1_CONTENT.contract,
        assets=_WANG_CH1_CONTENT.assets,
        initial_state=_WANG_CH1_CONTENT.definition.initial_state,
        opening_dialogue=CHAPTER_OPENING_LINE,
    )

    assert snapshot.contract.chapter_key == "WANG_FIRST_MEETING_NIGHT_STORE"
    assert snapshot.opening_dialogue == CHAPTER_OPENING_LINE
    assert snapshot.state == _WANG_CH1_CONTENT.definition.initial_state


def test_wang_exact_quest_rejects_a_han_authored_chapter_key() -> None:
    with pytest.raises(LookupError, match="chapter key is not in quest"):
        archived_chapter_content(
            ARCHIVED_WANG_QUEST_REVISION,
            "FIRST_MEETING_CAFE",
        )


def test_wang_first_meeting_defaults_to_chance_encounter_from_pinned_definition() -> None:
    result = resolve_meeting_context(
        _WANG_CH1_CONTENT.definition.chapter_key,
        None,
        authored_contexts=_WANG_CH1_CONTENT.definition.scene.meeting_contexts,
    )

    assert result is MeetingContext.CHANCE_ENCOUNTER


def test_wang_first_meeting_keeps_explicit_arranged_introduction() -> None:
    result = resolve_meeting_context(
        _WANG_CH1_CONTENT.definition.chapter_key,
        "ARRANGED_INTRODUCTION",
        authored_contexts=_WANG_CH1_CONTENT.definition.scene.meeting_contexts,
    )

    assert result is MeetingContext.ARRANGED_INTRODUCTION


def test_wang_later_chapter_drops_meeting_context_from_pinned_definition() -> None:
    result = resolve_meeting_context(
        _WANG_CH2_CONTENT.definition.chapter_key,
        "CHANCE_ENCOUNTER",
        authored_contexts=_WANG_CH2_CONTENT.definition.scene.meeting_contexts,
    )

    assert result is None
