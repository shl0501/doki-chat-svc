"""Content locale axis — manifest가 정하는 컴파일과 publish 게이트.

compile 은 인자가 아니라 pointer manifest 의 locale 마다 트리를 풀어 챕터×locale
membership 을 만든다. publish 는 그 위에서 두 게이트로 발행을 판정한다:
(1) 한 캐릭터의 모든 챕터가 같은 locale 집합이 아니면 부분 발행이라 거절하고,
(2) 기본 언어가 아닌 발행은 그 언어 membership 이 있어야 할 뿐 아니라 챕터 revision 이
기본 언어와 갈라져야 한다 — 매니페스트가 en pointer 를 ko revision 에 그대로 걸면
membership 은 생기지만 내용은 ko 라서, 존재만 보면 ko payload 를 en 으로 발행한다.
DB 가 필요 없는 경계라 비-PG 게이트에서 전부 검증한다.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.content_cli.compiler import (
    AggregateCompileError,
    AggregateCompiler,
    _ReleaseAccumulator,
)
from relationship_quest_chat.content_cli.loader import LoadedTreeContentSource, load_data_tree
from relationship_quest_chat.content_cli.publish import (
    ContentPublishError,
    locale_incomplete_characters,
    publish,
)
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    LOCALE_TOKEN_PATTERN,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
    canonical_hash,
)
from relationship_quest_chat.domain.content.resolvers import list_quests
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.content_tree import (
    LOCALE_FIXTURE_PERSONA_REVISION,
    LOCALE_FIXTURE_QUEST_REVISION,
    build_multi_locale_tree,
)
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


def _character_memberships(compiled):
    return tuple(
        item for item in compiled.memberships if isinstance(item, CompiledReleaseCharacter)
    )


_EN_QUEST_REVISION = LOCALE_FIXTURE_QUEST_REVISION
#: 다른 캐릭터(lee-haeun)의 활성 chapterUid. 소유자 맵 검사에만 쓴다.
_OTHER_CHARACTER_UID = UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a")


def _multi_locale_tree(
    tmp_path: Path, *, locale: str = "en", authored: bool = True
) -> Path:
    """공용 헬퍼의 얇은 별칭 — PG 레인도 같은 트리를 쓴다."""

    return build_multi_locale_tree(tmp_path, locale=locale, authored=authored)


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


def test_two_locales_give_the_character_one_membership_per_locale(
    tmp_path: Path,
) -> None:
    ko_only = _compile()
    compiled = _compile(_multi_locale_tree(tmp_path))

    characters = _character_memberships(compiled)
    # 키는 (characterUid, locale)이다 — 번역된 캐릭터만 행이 하나 늘어난다.
    assert len(characters) == len({(item.character_uid, item.locale) for item in characters})
    assert len(characters) == len(_character_memberships(ko_only)) + 1
    localized = [item for item in characters if item.character_uid == ACTIVE_CHARACTER_UID]
    assert sorted(item.locale for item in localized) == ["en", "ko"]
    ko = next(item for item in localized if item.locale == "ko")
    en = next(item for item in localized if item.locale == "en")
    assert ko.character_revision != en.character_revision
    assert ko.display_order == en.display_order
    # 언어 중립 자산(frame·bundle·model config)이 같으므로 profile은 revision으로 합쳐진다.
    assert len(compiled.generation_profiles) == len(ko_only.generation_profiles)


def test_a_localized_character_version_carries_its_own_persona(tmp_path: Path) -> None:
    """persona는 캐릭터 버전 payload에 실린다 — locale마다 버전이 따로 있어야 갈린다."""

    compiled = _compile(_multi_locale_tree(tmp_path))

    memberships = {
        item.locale: item
        for item in _character_memberships(compiled)
        if item.character_uid == ACTIVE_CHARACTER_UID
    }
    versions = {
        locale: next(
            item
            for item in compiled.characters
            if item.character_uid == ACTIVE_CHARACTER_UID
            and item.revision == membership.character_revision
        )
        for locale, membership in memberships.items()
    }
    assert versions["en"].persona["revision"] == LOCALE_FIXTURE_PERSONA_REVISION
    assert versions["ko"].persona["revision"] != LOCALE_FIXTURE_PERSONA_REVISION
    assert versions["en"].persona != versions["ko"].persona


def test_the_default_locale_manifest_keeps_its_pre_locale_fingerprint() -> None:
    """ko 전용 릴리스의 manifest_hash는 캐릭터 locale 축이 생기기 전과 같아야 한다.

    캐릭터 membership material에 locale을 넣으면 ko 지문이 통째로 움직여 서빙 wire
    고정이 깨진다. 그래서 locale은 정렬 키로만 쓰고 material 리스트는 그대로 둔다 —
    여기서는 locale 축이 없던 시절의 material을 손으로 다시 만들어 해시를 비교한다.
    """

    compiled = _compile()

    characters = _character_memberships(compiled)
    assert characters
    assert all(item.locale == DEFAULT_CONTENT_LOCALE for item in characters)
    pre_locale_material = {
        "aggregates": compiled.manifest_material()["aggregates"],
        "memberships": sorted(
            [
                ["character", str(item.character_uid), item.character_revision, item.display_order]
                for item in characters
            ]
            + [item.material() for item in _chapter_memberships(compiled)]
        ),
    }
    assert compiled.manifest_hash == canonical_hash(pre_locale_material)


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


def test_run_content_pins_the_localized_character_version(tmp_path: Path) -> None:
    """캐릭터 membership도 locale 축이다 — en run은 en persona를 읽어야 한다."""

    compiled = _compile(_multi_locale_tree(tmp_path))
    repository = CompiledContentRepository(compiled)

    ko = repository.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="ko"
    )
    en = repository.run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, locale="en"
    )

    assert ko.ref.character_version_id != en.ref.character_version_id
    assert en.character.persona.revision == LOCALE_FIXTURE_PERSONA_REVISION
    assert ko.character.persona.revision != en.character.persona.revision
    assert ko.character.character_uid == en.character.character_uid


def test_catalog_lists_one_row_per_character_from_the_default_locale(tmp_path: Path) -> None:
    """카탈로그는 locale당 한 행이 아니라 캐릭터당 한 행이고, 표시값은 ko다(Task 4 전)."""

    ko_only = CompiledContentRepository(_compile())
    repository = CompiledContentRepository(_compile(_multi_locale_tree(tmp_path)))

    page = repository.list_characters(limit=100)
    baseline = ko_only.list_characters(limit=100)

    assert [item.character_uid for item in page.items] == [
        item.character_uid for item in baseline.items
    ]
    localized = next(
        item for item in page.items if item.character_uid == ACTIVE_CHARACTER_UID
    )
    ko_row = next(
        item for item in baseline.items if item.character_uid == ACTIVE_CHARACTER_UID
    )
    assert localized.name == ko_row.name
    assert repository.character_detail(ACTIVE_CHARACTER_UID).name == ko_row.name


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


def test_chapter_owner_map_rejects_a_conflict_written_by_another_locale() -> None:
    """locale 루프는 소유자 맵 하나를 공유한다 — 앞선 언어가 적은 주인과 다르면 거절한다.

    파일 트리에서는 _validate_all_chapter_owners가 트리의 모든 quest 정의를 먼저 훑어
    같은 충돌을 잡으므로(아래 테스트), 컴파일러 자체의 이 불변식은 quest 하나를 직접
    풀어 확인한다.
    """

    tree = load_data_tree(DATA_DIR)
    source = LoadedTreeContentSource(tree)
    definitions = {(item.kind, item.revision): item.payload for item in tree.definitions}
    model_configs = GenerationModelConfigSelection.application_policy()
    quest = next(
        item for item in list_quests(source) if item.character_uid == ACTIVE_CHARACTER_UID
    )
    release = _ReleaseAccumulator()
    # 앞선 locale이 이 챕터의 주인을 다른 캐릭터로 적어 둔 상태.
    release.chapter_owners[ACTIVE_CH1_UID] = _OTHER_CHARACTER_UID

    with pytest.raises(AggregateCompileError, match="chapter owner changed"):
        AggregateCompiler(DATA_DIR)._compile_quest(
            quest,
            locale="en",
            source=source,
            definitions=definitions,
            selected_payloads={
                role: definitions["model_config", revision]
                for role, revision in model_configs.by_role()
            },
            model_configs=model_configs,
            release=release,
        )


def test_a_localized_quest_may_not_claim_another_characters_chapter(tmp_path: Path) -> None:
    data_dir = _multi_locale_tree(tmp_path)
    quest_path = data_dir / "quests" / f"{_EN_QUEST_REVISION}.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    # 다른 캐릭터(lee-haeun)가 소유한 chapterUid. 트리 전체 소유자 검사가 먼저 잡는다.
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


def test_publish_rejects_a_locale_pointer_aimed_at_the_default_revision(tmp_path: Path) -> None:
    """en pointer가 ko revision을 그대로 가리키면 membership은 생겨도 내용은 ko다."""

    data_dir = _multi_locale_tree(tmp_path, authored=False)
    compiled = _compile(data_dir)
    shadowed = [
        item
        for item in _chapter_memberships(compiled)
        if item.locale == "en" and item.character_uid == ACTIVE_CHARACTER_UID
    ]
    ko_revisions = {
        item.chapter_uid: item.chapter_revision
        for item in _chapter_memberships(compiled)
        if item.locale == "ko"
    }
    # 존재 검사만으로는 통과하는 매니페스트다 — en membership이 실제로 있다.
    assert shadowed
    assert all(ko_revisions[item.chapter_uid] == item.chapter_revision for item in shadowed)

    with pytest.raises(ContentPublishError, match="resolves no en content"):
        publish(
            data_dir=data_dir,
            engine=_UnusedEngine(),  # type: ignore[arg-type]
            model_configs=GenerationModelConfigSelection.application_policy(),
            locale="en",
        )


def test_publish_accepts_a_locale_whose_chapters_diverge_from_the_default(tmp_path: Path) -> None:
    """분기한 트리는 게이트를 지나야 한다 — engine에 닿는 것이 통과의 증거다."""

    data_dir = _multi_locale_tree(tmp_path)

    with pytest.raises(AssertionError, match="publish touched the engine"):
        publish(
            data_dir=data_dir,
            engine=_UnusedEngine(),  # type: ignore[arg-type]
            model_configs=GenerationModelConfigSelection.application_policy(),
            locale="en",
        )
