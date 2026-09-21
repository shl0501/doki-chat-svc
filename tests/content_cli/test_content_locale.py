"""Content locale axis — compile stamping and the publish gates.

compile 은 membership 에 locale 을 스탬프하고 publish 는 두 게이트로 발행을 판정한다:
(1) 한 캐릭터의 모든 챕터가 같은 locale 집합이 아니면 부분 발행이라 거절하고,
(2) 기본 언어가 아닌 발행은 매니페스트가 실제로 그 언어의 revision 을 resolve 해야
한다 — 기본 언어 컴파일과 버전 해시가 동일하면 그 언어 콘텐츠가 존재하지 않는다는
증거고, ko 콘텐츠를 en 스탬프로 발행하는 사고를 막는다. DB 가 필요 없는 경계라
비-PG 게이트에서 전부 검증한다.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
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
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
)
from tests.support.active_content import active_quest_revision
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.paths import DATA_DIR


def _compile(data_dir: Path = DATA_DIR):
    return AggregateCompiler(data_dir).compile(
        load_data_tree(data_dir),
        GenerationModelConfigSelection.application_policy(),
    )


def _chapter_memberships(compiled):
    return tuple(
        item for item in compiled.memberships if isinstance(item, CompiledReleaseChapter)
    )


_EN_QUEST_REVISION = "lee-seoyeon-quest-locale-fixture-en-v1"


def _multi_locale_tree(tmp_path: Path, *, locale: str = "en") -> Path:
    """ko 실트리를 복사해 두 번째 locale quest pointer 하나를 얹은 v2 manifest 트리.

    en revision을 새로 저작하지 않는다 — quest revision 이름만 갈라도 챕터 aggregate
    revision이 quest를 source로 물어 locale마다 달라진다. 실제 en 자산 저작은 Task 7이다.
    """

    data_dir = tmp_path / "data"
    shutil.copytree(DATA_DIR, data_dir)
    ko_revision = active_quest_revision(ACTIVE_CHARACTER_UID)
    payload = json.loads((data_dir / "quests" / f"{ko_revision}.json").read_text(encoding="utf-8"))
    payload["questRevision"] = _EN_QUEST_REVISION
    (data_dir / "quests" / f"{_EN_QUEST_REVISION}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    pointers_dir = data_dir / "pointers"
    v1 = json.loads((pointers_dir / "content-pointers-v1.json").read_text(encoding="utf-8"))
    entries = [{**entry, "locale": "ko"} for entry in v1["pointers"]]
    entries.append(
        {
            "kind": "quest",
            "key": str(ACTIVE_CHARACTER_UID),
            "state": "ACTIVE",
            "revision": _EN_QUEST_REVISION,
            "locale": locale,
        }
    )
    (pointers_dir / "content-pointers-v2.json").write_text(
        json.dumps(
            {"schemaVersion": "content-pointer-manifest-v2", "pointers": entries},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (pointers_dir / "content-pointers-v1.json").unlink()
    return data_dir


def test_compile_stamps_the_default_locale_without_an_argument() -> None:
    compiled = _compile()

    memberships = _chapter_memberships(compiled)
    assert memberships
    assert all(item.locale == "ko" for item in memberships)


def test_two_locales_share_chapter_uids_and_diverge_revisions(tmp_path: Path) -> None:
    compiled = _compile(_multi_locale_tree(tmp_path))

    by_chapter: dict[UUID, list[CompiledReleaseChapter]] = {}
    for item in _chapter_memberships(compiled):
        by_chapter.setdefault(item.chapter_uid, []).append(item)
    localized = {
        chapter_uid: items
        for chapter_uid, items in by_chapter.items()
        if items[0].character_uid == ACTIVE_CHARACTER_UID
    }
    assert localized
    for items in localized.values():
        assert sorted(item.locale for item in items) == ["en", "ko"]
        ko = next(item for item in items if item.locale == "ko")
        en = next(item for item in items if item.locale == "en")
        assert ko.chapter_revision != en.chapter_revision
        assert ko.number == en.number
        assert ko.character_uid == en.character_uid


def test_two_locales_keep_one_character_membership_and_share_generation_profiles(
    tmp_path: Path,
) -> None:
    ko_only = _compile()
    compiled = _compile(_multi_locale_tree(tmp_path))

    characters = [
        item for item in compiled.memberships if isinstance(item, CompiledReleaseCharacter)
    ]
    assert len(characters) == len({item.character_uid for item in characters})
    assert len(characters) == len(
        [item for item in ko_only.memberships if isinstance(item, CompiledReleaseCharacter)]
    )
    # 언어 중립 자산(frame·bundle·model config)이 같으므로 profile은 revision으로 합쳐진다.
    assert len(compiled.generation_profiles) == len(ko_only.generation_profiles)


def test_locales_by_character_reports_the_sorted_locale_set(tmp_path: Path) -> None:
    compiled = _compile(_multi_locale_tree(tmp_path))

    locales = compiled.locales_by_character()

    assert locales[ACTIVE_CHARACTER_UID] == ("en", "ko")
    assert all(value == ("ko",) for uid, value in locales.items() if uid != ACTIVE_CHARACTER_UID)


def test_run_content_returns_a_different_bundle_per_locale(tmp_path: Path) -> None:
    """캐시 키는 membership이 고른 version id다 — locale이 다르면 챕터 version이 다르다."""

    compiled = _compile(_multi_locale_tree(tmp_path))
    repository = CompiledContentRepository(compiled)

    ko = repository.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="ko"
    )
    en = repository.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="en"
    )

    assert ko.ref.chapter_version_id != en.ref.chapter_version_id
    assert ko.chapter.revision != en.chapter.revision
    assert ko.chapter.chapter_uid == en.chapter.chapter_uid


def test_compile_rejects_a_tree_without_active_pointers() -> None:
    tree = replace(load_data_tree(DATA_DIR), pointers=())

    with pytest.raises(AggregateCompileError, match="no active quest pointers"):
        AggregateCompiler(DATA_DIR).compile(
            tree, GenerationModelConfigSelection.application_policy()
        )


def test_compile_rejects_an_unsupported_locale_token(tmp_path: Path) -> None:
    """토큰 문법은 SUPPORTED_CONTENT_LOCALES 확장점 하나로만 열린다."""

    with pytest.raises(AggregateCompileError, match="unsupported content locale: zz"):
        _compile(_multi_locale_tree(tmp_path, locale="zz"))


def test_chapter_owner_must_match_across_locales(tmp_path: Path) -> None:
    data_dir = _multi_locale_tree(tmp_path)
    quest_path = data_dir / "quests" / f"{_EN_QUEST_REVISION}.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    # 다른 캐릭터가 소유한 chapterUid — 소유자 맵은 locale 축 바깥이라 거절해야 한다.
    quest["chapters"][0]["chapterUid"] = "4a0d2292-c644-42ad-852f-97a892854fdd"
    quest_path.write_text(
        json.dumps(quest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(AggregateCompileError, match="chapter owner changed"):
        _compile(data_dir)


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
