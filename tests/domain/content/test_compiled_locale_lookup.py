from __future__ import annotations

from uuid import UUID

import pytest

from relationship_quest_chat.domain.content.aggregates import (
    CompiledChapterVersion,
    CompiledCharacterVersion,
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
)

_CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
_CHAPTER_UID = UUID("22222222-2222-4222-8222-222222222222")


def _character(*, revision: str) -> CompiledCharacterVersion:
    return CompiledCharacterVersion(
        character_uid=_CHARACTER_UID,
        revision=revision,
        character_slug="tester",
        name=f"name-{revision}",
        tagline=f"tagline-{revision}",
        display_order=1,
        persona={"revision": f"persona-{revision}"},
        sources=(),
        payload_hash=f"hash-{revision}",
    )


def _chapter(*, revision: str) -> CompiledChapterVersion:
    return CompiledChapterVersion(
        chapter_uid=_CHAPTER_UID,
        character_uid=_CHARACTER_UID,
        revision=revision,
        source_chapter_revision=f"src-{revision}",
        chapter_slug="chapter-one",
        number=1,
        title=f"title-{revision}",
        goal=f"goal-{revision}",
        turn_limit=10,
        entry_stage="OPENING",
        kernel_ready=True,
        required_predecessors=(),
        payload={},
        sources=(),
        payload_hash=f"hash-{revision}",
    )


def _character_membership(*, revision: str, locale: str) -> CompiledReleaseCharacter:
    return CompiledReleaseCharacter(
        character_uid=_CHARACTER_UID,
        character_revision=revision,
        display_order=1,
        locale=locale,
    )


def _chapter_membership(*, revision: str, locale: str) -> CompiledReleaseChapter:
    return CompiledReleaseChapter(
        character_uid=_CHARACTER_UID,
        chapter_uid=_CHAPTER_UID,
        chapter_revision=revision,
        generation_profile_revision="gen-r1",
        number=1,
        locale=locale,
    )


def _multi_locale_release() -> CompiledRelease:
    """ko·en이 서로 다른 revision을 나르고, en aggregate를 ko보다 앞에 둔 릴리스.

    옛 구현은 tuple의 첫 일치를 반환해서 locale과 무관하게 en을 골랐다 — 이 순서가
    바로 그 재현 조건이다.
    """

    return CompiledRelease(
        characters=(_character(revision="char-en-r1"), _character(revision="char-ko-r2")),
        chapters=(_chapter(revision="ch-en-r1"), _chapter(revision="ch-ko-r2")),
        generation_profiles=(),
        memberships=(
            _character_membership(revision="char-ko-r2", locale="ko"),
            _character_membership(revision="char-en-r1", locale="en"),
            _chapter_membership(revision="ch-ko-r2", locale="ko"),
            _chapter_membership(revision="ch-en-r1", locale="en"),
        ),
        manifest_hash="hash-for-compiled-locale-lookup-tests",
    )


def test_default_locale_resolves_ko_even_when_en_aggregate_is_first() -> None:
    """기본 인자 locale='ko'는 en이 앞에 있어도 ko membership의 revision을 고른다."""

    release = _multi_locale_release()

    assert release.character(_CHARACTER_UID).revision == "char-ko-r2"
    assert release.chapter(_CHAPTER_UID).revision == "ch-ko-r2"


def test_explicit_locale_resolves_that_memberships_revision() -> None:
    """ko·en을 각각 명시하면 각 membership가 고른 revision이 나온다."""

    release = _multi_locale_release()

    assert release.character(_CHARACTER_UID, locale="ko").revision == "char-ko-r2"
    assert release.character(_CHARACTER_UID, locale="en").revision == "char-en-r1"
    assert release.chapter(_CHAPTER_UID, locale="ko").revision == "ch-ko-r2"
    assert release.chapter(_CHAPTER_UID, locale="en").revision == "ch-en-r1"


def test_missing_locale_raises_keyerror_without_any_language_fallback() -> None:
    """ja membership가 없으면 ko·en이 실려 있어도 KeyError — 다른 언어로 대신 읽지 않는다."""

    release = _multi_locale_release()

    with pytest.raises(KeyError):
        release.character(_CHARACTER_UID, locale="ja")
    with pytest.raises(KeyError):
        release.chapter(_CHAPTER_UID, locale="ja")


def test_membershipless_synthetic_release_resolves_the_only_revision() -> None:
    """membership가 전혀 없는 합성 릴리스는 유일한 버전을 locale과 무관하게 준다."""

    release = CompiledRelease(
        characters=(_character(revision="char-legacy-r1"),),
        chapters=(_chapter(revision="ch-legacy-r1"),),
        generation_profiles=(),
        memberships=(),
        manifest_hash="hash-for-membershipless-lookup-tests",
    )

    assert release.character(_CHARACTER_UID).revision == "char-legacy-r1"
    assert release.chapter(_CHAPTER_UID, locale="en").revision == "ch-legacy-r1"


def test_membershipless_release_with_duplicate_revisions_is_ambiguous() -> None:
    """membership가 없는데 같은 uid 버전이 둘이면 임의 선택하지 않고 KeyError다."""

    release = CompiledRelease(
        characters=(
            _character(revision="char-legacy-r1"),
            _character(revision="char-legacy-r2"),
        ),
        chapters=(
            _chapter(revision="ch-legacy-r1"),
            _chapter(revision="ch-legacy-r2"),
        ),
        generation_profiles=(),
        memberships=(),
        manifest_hash="hash-for-ambiguous-lookup-tests",
    )

    with pytest.raises(KeyError):
        release.character(_CHARACTER_UID)
    with pytest.raises(KeyError):
        release.chapter(_CHAPTER_UID)
