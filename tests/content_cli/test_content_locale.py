"""Content locale axis — compile stamping and the publish gates.

compile 은 membership 에 locale 을 스탬프하고 publish 는 두 게이트로 발행을 판정한다:
(1) 한 캐릭터의 모든 챕터가 같은 locale 집합이 아니면 부분 발행이라 거절하고,
(2) 기본 언어가 아닌 발행은 매니페스트가 실제로 그 언어의 revision 을 resolve 해야
한다 — 기본 언어 컴파일과 버전 해시가 동일하면 그 언어 콘텐츠가 존재하지 않는다는
증거고, ko 콘텐츠를 en 스탬프로 발행하는 사고를 막는다. DB 가 필요 없는 경계라
비-PG 게이트에서 전부 검증한다.
"""

from __future__ import annotations

from uuid import UUID

import pytest

from relationship_quest_chat.content_cli.compiler import AggregateCompileError, AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import (
    ContentPublishError,
    locale_incomplete_characters,
    publish,
)
from relationship_quest_chat.domain.content.aggregates import (
    LOCALE_TOKEN_PATTERN,
    CompiledReleaseChapter,
    GenerationModelConfigSelection,
)
from tests.support.paths import DATA_DIR


def _compile_locale(locale: str | None = None):
    kwargs = {} if locale is None else {"locale": locale}
    return AggregateCompiler(DATA_DIR).compile(
        load_data_tree(DATA_DIR),
        GenerationModelConfigSelection.application_policy(),
        **kwargs,
    )


def _chapter_memberships(compiled):
    return tuple(
        item for item in compiled.memberships if isinstance(item, CompiledReleaseChapter)
    )


def test_compile_stamps_the_default_locale_without_an_argument() -> None:
    compiled = _compile_locale()

    memberships = _chapter_memberships(compiled)
    assert memberships
    assert all(item.locale == "ko" for item in memberships)


def test_compile_stamps_the_requested_locale_on_memberships() -> None:
    compiled = _compile_locale("en")

    memberships = _chapter_memberships(compiled)
    assert memberships
    assert all(item.locale == "en" for item in memberships)


def test_compile_rejects_an_unsupported_locale_token() -> None:
    """토큰 문법은 SUPPORTED_CONTENT_LOCALES 확장점 하나로만 열린다."""

    with pytest.raises(AggregateCompileError, match="unsupported content locale: zz"):
        _compile_locale("zz")


@pytest.mark.parametrize("token", ["ko", "en", "ja", "pt-BR", "yue-Hant"])
def test_locale_token_pattern_accepts_well_formed_tokens(token: str) -> None:
    assert LOCALE_TOKEN_PATTERN.match(token) is not None


@pytest.mark.parametrize("token", ["ko\n", "KO", "k", "xx-INVALID!", "", "ko-"])
def test_locale_token_pattern_rejects_malformed_tokens(token: str) -> None:
    """migration 0025의 Postgres check와 같은 판정이어야 한다 — 끝의 개행도 거절한다."""

    assert LOCALE_TOKEN_PATTERN.match(token) is None


def _membership(
    character_uid: UUID,
    chapter_uid: UUID,
    locale: str,
) -> CompiledReleaseChapter:
    return CompiledReleaseChapter(
        character_uid=character_uid,
        chapter_uid=chapter_uid,
        chapter_revision="r1",
        generation_profile_revision="g1",
        number=1,
        locale=locale,
    )


_CHARACTER_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
_CHARACTER_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
_CHAPTER_1 = UUID("11111111-1111-4111-8111-111111111111")
_CHAPTER_2 = UUID("22222222-2222-4222-8222-222222222222")
_CHAPTER_3 = UUID("33333333-3333-4333-8333-333333333333")


def test_locale_incomplete_characters_reports_a_mixed_locale_set() -> None:
    memberships = (
        _membership(_CHARACTER_A, _CHAPTER_1, "ko"),
        _membership(_CHARACTER_A, _CHAPTER_1, "en"),
        _membership(_CHARACTER_A, _CHAPTER_2, "ko"),
    )

    assert locale_incomplete_characters(memberships) == (_CHARACTER_A,)


def test_locale_incomplete_characters_accepts_uniform_characters() -> None:
    memberships = (
        _membership(_CHARACTER_A, _CHAPTER_1, "ko"),
        _membership(_CHARACTER_A, _CHAPTER_2, "ko"),
        _membership(_CHARACTER_B, _CHAPTER_1, "en"),
    )

    assert locale_incomplete_characters(memberships) == ()


def test_locale_incomplete_characters_sorts_by_uid() -> None:
    memberships = (
        _membership(_CHARACTER_B, _CHAPTER_1, "ko"),
        _membership(_CHARACTER_B, _CHAPTER_1, "en"),
        _membership(_CHARACTER_B, _CHAPTER_2, "ko"),
        _membership(_CHARACTER_A, _CHAPTER_2, "ko"),
        _membership(_CHARACTER_A, _CHAPTER_2, "en"),
        _membership(_CHARACTER_A, _CHAPTER_3, "ko"),
    )

    assert locale_incomplete_characters(memberships) == (_CHARACTER_A, _CHARACTER_B)


class _UnusedEngine:
    """publish 는 게이트에서 끝나야 한다 — engine 에 손대면 즉시 실패한다."""

    def __getattr__(self, name: str):
        raise AssertionError(f"publish touched the engine before the locale gate: {name}")


def test_publish_rejects_a_non_default_locale_with_no_locale_content() -> None:
    with pytest.raises(ContentPublishError, match="resolves no en content"):
        publish(
            data_dir=DATA_DIR,
            engine=_UnusedEngine(),  # type: ignore[arg-type]
            model_configs=GenerationModelConfigSelection.application_policy(),
            locale="en",
        )
