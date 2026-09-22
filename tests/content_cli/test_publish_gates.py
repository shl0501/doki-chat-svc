"""publish 앞단의 locale 게이트 3종 — 완전성·콘텐츠 존재·구조 동일성.

한 릴리스가 여러 언어를 한꺼번에 나르게 되면서(migration 0026), 잘못된 다국어
매니페스트가 발행까지 가는 길이 세 갈래 생겼다. 게이트는 그 순서대로 판정한다:

1. 완전성 — 한 캐릭터의 챕터들이 서로 다른 locale 집합을 가지면 부분 발행이다.
2. 콘텐츠 존재 — 비-ko membership 이 chapter/persona/relationship_profile/
   split_prompt_bundle/prompt_frame revision 중 하나라도 ko 와 공유하면, 그 자리는
   한국어 본문이 그 언어로 스탬프된 것이다. character revision 은 quest revision
   하나만 갈려도 달라지므로 자산별로 봐야 이 구멍이 닫힌다.
3. 구조 동일성 — 언어는 문구만 바꾼다. runtime 블록·챕터 구성·프로필의 말투/루프/
   적용 stage·모델 설정과 rule set·frame 의 assessment 블록이 언어마다 다르면 그건
   번역이 아니라 다른 게임이다.

DB 가 필요 없는 경계라 PG 표식이 붙은 하나를 빼고 전부 비-PG 게이트에서 돈다.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.content_cli.compiler import AggregateCompileError
from relationship_quest_chat.content_cli.publish import (
    ContentPublishError,
    _reject_incomplete_locales,
    locale_incomplete_characters,
    locale_membership_gaps,
    publish,
    verify,
)
from relationship_quest_chat.domain.content.aggregates import (
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
)
from scripts.db_ops.content_release import _parser
from tests.support.content import ACTIVE_CHARACTER_UID
from tests.support.content_tree import build_multi_locale_tree
from tests.support.paths import DATA_DIR

_MODEL_CONFIGS = GenerationModelConfigSelection.application_policy()


class _UnusedEngine:
    """publish 는 게이트에서 끝나야 한다 — engine 에 손대면 즉시 실패한다."""

    def __getattr__(self, name: str):
        raise AssertionError(f"publish touched the engine before the locale gate: {name}")


def _publish(data_dir: Path) -> None:
    publish(
        data_dir=data_dir,
        engine=_UnusedEngine(),  # type: ignore[arg-type]
        model_configs=_MODEL_CONFIGS,
    )


def test_publish_rejects_a_runtime_block_that_differs_between_locales(tmp_path: Path) -> None:
    """언어는 문구만 바꾼다 — 턴 수가 갈리면 두 언어가 다른 규칙으로 도는 것이다."""

    data_dir = build_multi_locale_tree(
        tmp_path, localized_prompt_chain=True, runtime_overrides={"turnLimit": 99}
    )

    with pytest.raises(ContentPublishError, match="structural mismatch .*runtime"):
        _publish(data_dir)


def test_publish_rejects_a_locale_pointer_aimed_at_the_default_revision(tmp_path: Path) -> None:
    """en pointer 가 ko revision 을 그대로 가리키면 membership 은 생겨도 내용은 ko 다."""

    data_dir = build_multi_locale_tree(tmp_path, authored=False)

    with pytest.raises(ContentPublishError, match="chapter revision .* is the ko revision"):
        _publish(data_dir)


def test_publish_rejects_a_locale_that_shares_the_default_persona(tmp_path: Path) -> None:
    """quest revision 하나만 갈려도 character revision 은 달라진다.

    그래서 캐릭터 버전 비교로는 "persona 는 아직 한국어"인 트리를 잡지 못한다 —
    자산별 동일성 검사만이 persona 를 이름으로 지목한다.
    """

    data_dir = build_multi_locale_tree(tmp_path, localized_prompt_chain=True, share_persona=True)

    with pytest.raises(ContentPublishError, match="persona revision .* is the ko revision"):
        _publish(data_dir)


def test_publish_rejects_a_locale_missing_only_the_free_chat_chapter(tmp_path: Path) -> None:
    """FREE_CHAT 하나만 그 언어가 없어도 그 캐릭터의 발행은 부분 발행이다."""

    data_dir = build_multi_locale_tree(tmp_path, localized_prompt_chain=True, drop_free_chat=True)

    with pytest.raises(ContentPublishError, match="missing locales"):
        _publish(data_dir)


def test_the_completeness_gate_runs_before_the_existence_gate(tmp_path: Path) -> None:
    """두 게이트에 동시에 걸리는 트리는 완전성 쪽 이름으로 거절돼야 한다.

    저작자가 먼저 고쳐야 하는 것은 "그 언어가 통째로 빠진 챕터"이고, 자산 공유는
    그 다음 문제다. 순서가 뒤집히면 오류 메시지가 두 번째 증상만 가리킨다.
    """

    # 프롬프트 체인은 ko 를 그대로 쓰고(존재 게이트) FREE_CHAT 도 빠진(완전성) 트리.
    data_dir = build_multi_locale_tree(tmp_path, drop_free_chat=True)

    with pytest.raises(ContentPublishError, match="missing locales"):
        _publish(data_dir)


def test_publish_accepts_a_fully_authored_locale_tree(tmp_path: Path) -> None:
    """세 게이트를 지난 트리는 DB 로 넘어가야 한다 — engine 에 닿는 것이 통과의 증거다."""

    data_dir = build_multi_locale_tree(tmp_path, localized_prompt_chain=True)

    with pytest.raises(AssertionError, match="publish touched the engine"):
        _publish(data_dir)


def test_publish_accepts_the_default_locale_tree() -> None:
    """ko 단일 언어 릴리스에는 비교할 상대가 없다 — 게이트 3종이 전부 조용하다."""

    with pytest.raises(AssertionError, match="publish touched the engine"):
        _publish(DATA_DIR)


def test_a_locale_quest_without_chapters_never_reaches_the_gate(tmp_path: Path) -> None:
    """바깥 문 — 챕터를 하나도 묶지 않은 quest 는 컴파일에서 먼저 막힌다.

    캐릭터 membership 은 챕터를 돌기 전에 만들어지므로, 이 트리가 컴파일됐다면 en
    캐릭터 membership 하나에 en 챕터 membership 이 0개인 릴리스가 됐을 것이다.
    안쪽 문(`locale_membership_gaps`)은 그 상태를 직접 판정한다.
    """

    data_dir = build_multi_locale_tree(tmp_path, drop_all_chapters=True)

    with pytest.raises(AggregateCompileError, match="at least one chapter"):
        _publish(data_dir)


def _character_membership(
    character_uid: UUID, locale: str, *, revision: str = "c1"
) -> CompiledReleaseCharacter:
    return CompiledReleaseCharacter(
        character_uid=character_uid,
        character_revision=revision,
        display_order=1,
        locale=locale,
    )


def _release(*memberships) -> CompiledRelease:
    return CompiledRelease(
        characters=(),
        chapters=(),
        generation_profiles=(),
        memberships=tuple(memberships),
        manifest_hash="hash-for-gate-unit-tests",
    )


def test_locale_membership_gaps_reports_a_locale_with_no_chapters() -> None:
    """캐릭터만 그 언어를 나르면 카탈로그가 열리지 않는 언어를 광고하게 된다."""

    release = _release(
        _character_membership(_CHARACTER_A, "ko"),
        _character_membership(_CHARACTER_A, "en"),
        _membership(_CHARACTER_A, _CHAPTER_1, "ko"),
    )

    gap = locale_membership_gaps(release)[0]
    assert gap.character_uid == _CHARACTER_A
    assert gap.character_locales == ("en", "ko")
    assert gap.chapter_locales == ("ko",)
    assert gap.differing == ("en",)


def test_locale_membership_gaps_reports_chapters_without_a_character() -> None:
    """반대 방향도 같다 — 그 언어 캐릭터 버전이 없으면 en run 이 ko persona 를 읽는다."""

    release = _release(
        _character_membership(_CHARACTER_A, "ko"),
        _membership(_CHARACTER_A, _CHAPTER_1, "ko"),
        _membership(_CHARACTER_A, _CHAPTER_1, "en"),
    )

    assert locale_membership_gaps(release)[0].differing == ("en",)


def test_locale_membership_gaps_accepts_agreeing_axes() -> None:
    release = _release(
        _character_membership(_CHARACTER_A, "ko"),
        _character_membership(_CHARACTER_A, "en"),
        _membership(_CHARACTER_A, _CHAPTER_1, "ko"),
        _membership(_CHARACTER_A, _CHAPTER_1, "en"),
        _character_membership(_CHARACTER_B, "ko"),
        _membership(_CHARACTER_B, _CHAPTER_2, "ko"),
    )

    assert locale_membership_gaps(release) == ()


def test_publish_names_the_character_and_the_differing_locales(tmp_path: Path) -> None:
    """게이트 메시지가 캐릭터 slug 와 어느 언어가 갈렸는지를 싣는다."""

    release = _release(
        _character_membership(ACTIVE_CHARACTER_UID, "ko"),
        _character_membership(ACTIVE_CHARACTER_UID, "en"),
        _membership(ACTIVE_CHARACTER_UID, _CHAPTER_1, "ko"),
    )

    with pytest.raises(ContentPublishError, match=r"character and chapter memberships"):
        _reject_incomplete_locales(release)


def _membership(character_uid: UUID, chapter_uid: UUID, locale: str) -> CompiledReleaseChapter:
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


def test_publish_takes_no_locale_argument_and_verify_filters_by_one() -> None:
    """발행 단위는 매니페스트 전체다 — 언어를 고르는 자리는 대조(verify) 쪽에만 남는다."""

    parser = _parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["publish", "--locale", "en"])
    assert parser.parse_args(["verify", "--locale", "en"]).locale == "en"
    assert parser.parse_args(["verify"]).locale is None


@pytest.mark.pg
def test_publishing_one_localized_character_adds_locale_rows_only_for_that_character(
    pg_content_clean, tmp_path: Path
) -> None:
    """en 을 가진 캐릭터만 en membership 행을 얻는다 — 나머지는 ko 그대로다."""

    # content 스키마까지 치우는 fixture 를 쓴다 — 이 테스트가 남긴 두 번째 언어
    # membership 행이 남으면 뒤따르는 migration downgrade 테스트가 ko 전용 키를
    # 복원하지 못한다.
    data_dir = build_multi_locale_tree(tmp_path, localized_prompt_chain=True)

    publish(data_dir=data_dir, engine=pg_content_clean, model_configs=_MODEL_CONFIGS)

    with pg_content_clean.connect() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT character_uid, locale, count(*) AS chapters "
                "FROM content.release_chapters "
                "WHERE release_id = (SELECT release_id FROM content.content_release_head) "
                "GROUP BY character_uid, locale"
            )
        ).all()

    assert {row.character_uid for row in rows if row.locale != "ko"} == {ACTIVE_CHARACTER_UID}
    localized = {
        row.locale: row.chapters for row in rows if row.character_uid == ACTIVE_CHARACTER_UID
    }
    assert localized["en"] == localized["ko"]
    assert verify(data_dir=data_dir, engine=pg_content_clean, model_configs=_MODEL_CONFIGS) == ()
    findings = verify(
        data_dir=data_dir, engine=pg_content_clean, model_configs=_MODEL_CONFIGS, locale="en"
    )
    assert findings == ()
