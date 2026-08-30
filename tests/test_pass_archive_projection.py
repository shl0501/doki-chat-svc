"""`pass_archive_of` — 완료된 PASS를 아카이브로 투영하고 전사 손상은 드러낸다.

정산 전용 finalize는 종단 쌍을 남기지 않지만, 그것도 정상적으로 완료된 PASS다
(Task 5). 따라서 두 완료 모양 모두 아카이브를 만들어야 하고, `None`은 "PASS로
완료되지 않았다"는 뜻으로만 남는다. 손상된 전사(반쯤 쓰인 종단 쌍, 턴 번호 불연속,
계약과 어긋난 target stage)는 조용히 `None`이 되지 않고 그대로 올라와야 한다.
"""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from relationship_quest_chat.application.assessment_input import pass_archive_of
from relationship_quest_chat.domain.chapter.contract import first_meeting_contract
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.chapter.transcript import ChapterTranscriptViolation
from tests.test_chapter_transcript import _completed_pass_snapshot

CHAPTER_UID = UUID("10000000-0000-4000-8000-000000000001")


def _legacy_completed_pass():
    """COMPLETED PASS with the legacy terminal proposal/final-dialogue pair."""

    return _completed_pass_snapshot(first_meeting_contract(), run_id="run-archive")


def _settlement_only_completed_pass():
    """The shape settlement-only finalize produces: PASS, COMPLETED, no terminal pair."""

    legacy = _legacy_completed_pass()
    return replace(legacy, final_proposal=None, final_character_dialogue=None)


def test_legacy_terminal_pair_still_projects_an_archive() -> None:
    archive = pass_archive_of(
        _legacy_completed_pass(), "quest-1", chapter_uid=CHAPTER_UID
    )

    assert archive is not None
    assert archive.chapter_uid == CHAPTER_UID


def test_settlement_only_pass_projects_its_ordinary_dialogue_archive() -> None:
    """정산 전용 완료도 계보 원천이다 — 평범한 턴만으로 아카이브가 만들어진다."""

    snapshot = _settlement_only_completed_pass()

    archive = pass_archive_of(snapshot, "quest-1", chapter_uid=CHAPTER_UID)

    assert archive is not None
    assert archive.chapter_uid == CHAPTER_UID
    assert len(archive.messages) == len(snapshot.dialogue_turns) * 2


def test_half_written_terminal_pair_is_corruption_not_expected_absence() -> None:
    """제안만 있고 최종 대사가 없는 COMPLETED는 정산 전용 모양이 아니다 — 손상이다.

    두 필드가 **함께** 비어 있어야 정산 전용이다. 한쪽만 남은 것은 완료 write가
    반쯤 적용됐다는 뜻이므로 조용히 `None`이 되어선 안 된다.
    """

    half_written = replace(_legacy_completed_pass(), final_character_dialogue=None)

    with pytest.raises(ChapterTranscriptViolation):
        pass_archive_of(half_written, "quest-1", chapter_uid=CHAPTER_UID)


def test_non_contiguous_turns_still_raise() -> None:
    """턴 번호가 끊긴 전사는 종단 쌍이 멀쩡해도 손상이다 — 관측성을 유지한다."""

    legacy = _legacy_completed_pass()
    corrupted = replace(legacy, dialogue_turns=legacy.dialogue_turns[1:])

    with pytest.raises(ChapterTranscriptViolation):
        pass_archive_of(corrupted, "quest-1", chapter_uid=CHAPTER_UID)


def test_settlement_target_stage_mismatch_still_raises() -> None:
    """정산이 계약과 다른 stage를 가리키면 손상이다 — 종단 쌍 유무와 무관하다."""

    legacy = _legacy_completed_pass()
    assert legacy.settlement is not None
    corrupted = replace(
        legacy, settlement=replace(legacy.settlement, target_stage=None)
    )

    with pytest.raises(ChapterTranscriptViolation):
        pass_archive_of(corrupted, "quest-1", chapter_uid=CHAPTER_UID)


def test_non_completed_and_non_pass_still_answer_none() -> None:
    """기존 두 갈래는 그대로 — 예외가 아니라 답이다."""

    legacy = _legacy_completed_pass()

    assert (
        pass_archive_of(
            replace(legacy, status=ChapterStatus.RESOLVING),
            "q",
            chapter_uid=CHAPTER_UID,
        )
        is None
    )
    assert (
        pass_archive_of(replace(legacy, settlement=None), "q", chapter_uid=CHAPTER_UID)
        is None
    )
