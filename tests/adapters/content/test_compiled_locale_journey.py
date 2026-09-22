from __future__ import annotations

from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.compiled_repository import _journey_chapters
from relationship_quest_chat.application.errors import ContentReleaseInvalid
from relationship_quest_chat.domain.content.aggregates import (
    CompiledChapterVersion,
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
)

_CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
_CH1_UID = UUID("22222222-2222-4222-8222-222222222222")
_CH2_UID = UUID("33333333-3333-4333-8333-333333333333")


def _chapter(
    chapter_uid: UUID, *, revision: str, number: int, title: str
) -> CompiledChapterVersion:
    return CompiledChapterVersion(
        chapter_uid=chapter_uid,
        character_uid=_CHARACTER_UID,
        revision=revision,
        source_chapter_revision=f"src-{revision}",
        chapter_slug=f"chapter-{number}",
        number=number,
        title=title,
        goal=f"goal-{revision}",
        turn_limit=10,
        entry_stage="OPENING",
        kernel_ready=True,
        required_predecessors=(),
        payload={
            "chapterDefinition": {
                "runtime": {"mode": "CHAPTER"},
                "scene": {"backgrounds": {}},
            }
        },
        sources=(),
        payload_hash=f"hash-{revision}",
    )


def _chapter_membership(
    chapter_uid: UUID, *, revision: str, number: int, locale: str
) -> CompiledReleaseChapter:
    return CompiledReleaseChapter(
        character_uid=_CHARACTER_UID,
        chapter_uid=chapter_uid,
        chapter_revision=revision,
        generation_profile_revision="gen-r1",
        number=number,
        locale=locale,
    )


def _character_membership(*, revision: str, locale: str) -> CompiledReleaseCharacter:
    return CompiledReleaseCharacter(
        character_uid=_CHARACTER_UID,
        character_revision=revision,
        display_order=1,
        locale=locale,
    )


def _release(
    *,
    chapters: tuple[CompiledChapterVersion, ...],
    memberships: tuple[CompiledReleaseCharacter | CompiledReleaseChapter, ...],
) -> CompiledRelease:
    return CompiledRelease(
        characters=(),
        chapters=chapters,
        generation_profiles=(),
        memberships=memberships,
        manifest_hash="hash-for-compiled-locale-journey-tests",
    )


def _partial_en_release() -> CompiledRelease:
    """ch1은 ko·en 두 언어를, ch2는 ko만 나르는 incomplete en 릴리스."""

    return _release(
        chapters=(
            _chapter(_CH1_UID, revision="ch1-ko-r1", number=1, title="전시회"),
            _chapter(_CH1_UID, revision="ch1-en-r1", number=1, title="Exhibition (EN)"),
            _chapter(_CH2_UID, revision="ch2-ko-r1", number=2, title="카페"),
        ),
        memberships=(
            _character_membership(revision="char-ko-r1", locale="ko"),
            _character_membership(revision="char-en-r1", locale="en"),
            _chapter_membership(_CH1_UID, revision="ch1-ko-r1", number=1, locale="ko"),
            _chapter_membership(_CH1_UID, revision="ch1-en-r1", number=1, locale="en"),
            _chapter_membership(_CH2_UID, revision="ch2-ko-r1", number=2, locale="ko"),
        ),
    )


def test_en_journey_fails_instead_of_leaking_the_ko_only_chapter() -> None:
    """ch2는 ko membership만 있다 — en 여정은 ko 제목/revision으로 완성되지 않는다.

    옛 fallback은 locale 필터에 없는 챕터를 항상 통과시켜 ch2의 ko 제목·revision을
    그대로 en 여정에 실었다. 이제 해당 membership가 실재하는 한 incomplete en은
    ContentReleaseInvalid로 실패해서 아무 journey도 반환하지 않는다.
    """

    release = _partial_en_release()

    # 대조군 — ko 여정에는 ch2가 ko 제목·revision으로 들어온다. 이게 en 쪽으로
    # 새어선 안 되는 값이다.
    ko_journey = _journey_chapters(release, _CHARACTER_UID, locale="ko")
    leaked = next(item for item in ko_journey if item.chapter_uid == _CH2_UID)
    assert leaked.title == "카페"
    assert leaked.source_chapter_revision == "src-ch2-ko-r1"

    with pytest.raises(ContentReleaseInvalid, match="has no en membership"):
        _journey_chapters(release, _CHARACTER_UID, locale="en")


def test_en_journey_selects_en_revisions_when_every_chapter_has_en_membership() -> None:
    """완전한 en 릴리스는 en 제목만 고르고 ko 버전을 중복으로 실지 않는다."""

    release = _release(
        chapters=(
            _chapter(_CH1_UID, revision="ch1-ko-r1", number=1, title="전시회"),
            _chapter(_CH1_UID, revision="ch1-en-r1", number=1, title="Exhibition (EN)"),
            _chapter(_CH2_UID, revision="ch2-ko-r1", number=2, title="카페"),
            _chapter(_CH2_UID, revision="ch2-en-r1", number=2, title="Cafe (EN)"),
        ),
        memberships=(
            _chapter_membership(_CH1_UID, revision="ch1-ko-r1", number=1, locale="ko"),
            _chapter_membership(_CH1_UID, revision="ch1-en-r1", number=1, locale="en"),
            _chapter_membership(_CH2_UID, revision="ch2-ko-r1", number=2, locale="ko"),
            _chapter_membership(_CH2_UID, revision="ch2-en-r1", number=2, locale="en"),
        ),
    )

    journey = _journey_chapters(release, _CHARACTER_UID, locale="en")

    assert [item.chapter_uid for item in journey] == [_CH1_UID, _CH2_UID]
    assert [item.title for item in journey] == ["Exhibition (EN)", "Cafe (EN)"]
    assert [item.source_chapter_revision for item in journey] == [
        "src-ch1-en-r1",
        "src-ch2-en-r1",
    ]


def test_membershipless_synthetic_release_keeps_include_all_compatibility() -> None:
    """chapter membership이 전혀 없는 합성 릴리스는 요청 locale과 무관하게 그대로 지나간다."""

    release = _release(
        chapters=(
            _chapter(_CH1_UID, revision="ch1-ko-r1", number=1, title="전시회"),
            _chapter(_CH2_UID, revision="ch2-ko-r1", number=2, title="카페"),
        ),
        memberships=(),
    )

    journey = _journey_chapters(release, _CHARACTER_UID, locale="en")

    assert [item.chapter_uid for item in journey] == [_CH1_UID, _CH2_UID]


@pytest.mark.parametrize("has_other_revision", [False, True])
def test_journey_rejects_membership_whose_selected_revision_is_missing(has_other_revision):
    release = _release(
        chapters=(
            (_chapter(_CH1_UID, revision="other-r1", number=1, title="Other"),)
            if has_other_revision
            else ()
        ),
        memberships=(_chapter_membership(_CH1_UID, revision="missing-r1", number=1, locale="en"),),
    )
    with pytest.raises(ContentReleaseInvalid, match="missing revision"):
        _journey_chapters(release, _CHARACTER_UID, locale="en")
