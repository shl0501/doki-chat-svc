"""파일 source와 pg source의 동치 계약 (설계 §12.3, §12.2-2).

같은 revision에 **같은 스펙**이 나와야 한다 — 이것이 "DB로 옮겼더니 내용이 달라졌다" 클래스를
구조적으로 막는 지점이다. digest 동일성은 두 층에서 본다.

* **포트 반환값**(`raw()`의 두 번째 요소): 5개 kind 전부.
* **스펙 필드**(`source_digest`): persona / relationship_profile / model_config **3개만**.
  `ChapterPromptAssets`에는 `source_digest` 필드가 없다(§5.2). `QuestSpec`은 필드 자체는 있지만
  `test_resolved_specs_match`의 dataclass 동등성이 이미 포함해 검증하므로 별도 케이스로 늘리지
  않는다.

모든 테스트는 명시적 character/chapter UUID를 가진 v4 pack fixture 하나를 file/PG source에
동일하게 공급한다. pointer, exact binding/definition/asset revision, 최종 prompt bytes까지 같은
fixture closure에서 비교하므로 authored slug/key가 조회 입력으로 끼어들지 않는다.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.content import resolvers
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput
from relationship_quest_chat.ports.content_registry import CONTENT_KINDS
from tests.content_contracts import split_compiler
from tests.support.character_pack_template import (
    TemplateCharacterIds,
    materialize_character_pack_template,
)

pytestmark = pytest.mark.pg

FIXTURE_IDS = TemplateCharacterIds(
    character_id="registry-contract-character",
    persona_revision="registry-contract-persona-r1",
    quest_revision="registry-contract-quest-r1",
    chapter_ids=(
        "REGISTRY_CONTRACT_FIRST_MEETING",
        "REGISTRY_CONTRACT_FIRST_DATE",
        "REGISTRY_CONTRACT_SOME_DATE",
    ),
    profile_revisions=(
        "registry-contract-first-meeting-profile-r1",
        "registry-contract-first-date-profile-r1",
        "registry-contract-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "registry-contract-first-meeting-definition-r1",
        "registry-contract-first-date-definition-r1",
        "registry-contract-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "registry-contract-first-meeting-asset-r1",
        "registry-contract-first-date-asset-r1",
        "registry-contract-some-date-asset-r1",
    ),
    character_uid=UUID("70000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("70000000-0000-4000-8000-000000000101"),
        UUID("70000000-0000-4000-8000-000000000102"),
        UUID("70000000-0000-4000-8000-000000000103"),
    ),
)

CASES: tuple[tuple[str, str], ...] = (
    ("persona", "han-seoyun-musical-r5"),
    ("relationship_profile", "han-seoyun-first-meeting-r1"),
    ("quest", FIXTURE_IDS.quest_revision),
    ("chapter_definition", "first-date-musical-v5"),
    ("chapter_asset", "first-date-musical-context-v1"),
    ("activity", "musical-v1"),
    # `sources`가 만드는 합성 트리(`tests/content_fixtures.COPIED_FILES`)에 실제로 들어 있는
    # 번들이어야 한다. c9173f9가 그 트리를 `...r5-v5`로 옮겼으므로 이 pin도 따라간다 —
    # 이 케이스의 목적은 "같은 revision이 file/pg 두 source에서 같게 나오는가"이지 특정
    # 역사적 revision의 보존이 아니다. `...r5-v2`의 역사적 커버리지는 실 `data/` 트리를
    # 직접 읽는 `tests/test_assessor_v3_prompt.py`가 계속 고정한다.
    ("split_prompt_bundle", "first-date-musical-r5-v5"),
    ("model_config", "dialogue-gemini-3-6-flash-minimal-v1"),
    ("prompt_frame", "split-frame-r5-v1"),
)

RESOLVERS = {
    "persona": resolvers.resolve_persona_v5,
    "relationship_profile": resolvers.resolve_relationship_profile,
    "quest": resolvers.resolve_quest,
    "chapter_definition": resolvers.resolve_chapter_definition,
    "chapter_asset": resolvers.resolve_chapter_assets,
    "activity": resolvers.resolve_activity,
    "split_prompt_bundle": resolvers.resolve_split_prompt_bundle,
    "model_config": resolvers.resolve_model_config,
    "prompt_frame": resolvers.resolve_prompt_frame,
}

DIGEST_CARRYING_KINDS = ("persona", "relationship_profile", "model_config")

def _dialogue_prompt_input(
    *, chapter_key: str, scene_key: str, user_display_name: str | None = None
) -> DialoguePromptInput:
    """턴 1, 사용자 발화 1개, 빈 history.

    `tests/test_modular_split_prompting.py`의 `_dialogue_input`이 쓰는 최소 입력과 같다.
    """

    return DialoguePromptInput(
        chapter_key=chapter_key,
        scene_key=scene_key,
        meeting_context=None,
        history=(),
        current_user_message="현재 사용자 발화",
        prior_chapter_transcripts=(),
        user_display_name=user_display_name,
    )


@pytest.fixture()
def sources(pg_content_clean, tmp_path: Path):
    """합성 픽스처 트리 하나를 두 어댑터로 각각 읽는다 — quest를 포함한 5개 kind 전부를 다룬다."""

    data_dir = materialize_character_pack_template(tmp_path, ids=FIXTURE_IDS)
    publish(data_dir=data_dir, engine=pg_content_clean)
    return FileContentSource(data_dir), PostgresContentSource(pg_content_clean)


def test_every_content_kind_has_a_case() -> None:
    assert {kind for kind, _ in CASES} == set(CONTENT_KINDS)


@pytest.mark.parametrize(("kind", "revision"), CASES, ids=[kind for kind, _ in CASES])
def test_raw_payload_and_digest_match(sources, kind: str, revision: str) -> None:
    file_source, pg_source = sources

    assert file_source.raw(kind, revision) == pg_source.raw(kind, revision)


@pytest.mark.parametrize(("kind", "revision"), CASES, ids=[kind for kind, _ in CASES])
def test_resolved_specs_match(sources, kind: str, revision: str) -> None:
    file_source, pg_source = sources
    resolve = RESOLVERS[kind]

    assert resolve(file_source, revision) == resolve(pg_source, revision)


@pytest.mark.parametrize("kind", DIGEST_CARRYING_KINDS)
def test_spec_source_digest_matches_across_sources(sources, kind: str) -> None:
    file_source, pg_source = sources
    revision = next(rev for candidate, rev in CASES if candidate == kind)
    resolve = RESOLVERS[kind]

    from_file = resolve(file_source, revision).source_digest
    from_db = resolve(pg_source, revision).source_digest

    # Langfuse managed prompt 메타데이터로 나가는 값이다 — 여기서 갈라지면 왕복 검증이
    # 정상 데이터에서도 전량 실패한다(설계 §5.2).
    assert from_file == from_db == file_source.raw(kind, revision)[1]


def test_pointer_reads_match(sources) -> None:
    file_source, pg_source = sources

    assert file_source.list_pointers("quest") == pg_source.list_pointers("quest")
    assert file_source.list_pointers("chapter_asset") == pg_source.list_pointers("chapter_asset")
    assert (
        file_source.pointer("quest", str(FIXTURE_IDS.character_uid))
        == pg_source.pointer("quest", str(FIXTURE_IDS.character_uid))
        == FIXTURE_IDS.quest_revision
    )


def test_quest_and_chapter_asset_helpers_match(sources) -> None:
    file_source, pg_source = sources

    file_quest = resolvers.quest_for_character_uid(file_source, FIXTURE_IDS.character_uid)
    pg_quest = resolvers.quest_for_character_uid(pg_source, FIXTURE_IDS.character_uid)
    assert file_quest == pg_quest
    file_chapter = resolvers.resolve_quest_chapter(
        file_source, file_quest, FIXTURE_IDS.chapter_uids[2]
    )
    pg_chapter = resolvers.resolve_quest_chapter(
        pg_source, pg_quest, FIXTURE_IDS.chapter_uids[2]
    )
    assert file_chapter.definition.chapter_key == FIXTURE_IDS.chapter_ids[2]
    assert file_chapter.definition == pg_chapter.definition
    asset_revision = file_chapter.definition.scene.chapter_asset_revision
    assert resolvers.resolve_chapter_assets(file_source, asset_revision) == (
        resolvers.resolve_chapter_assets(pg_source, asset_revision)
    )
    assert resolvers.list_quests(file_source) == resolvers.list_quests(pg_source)


def test_both_sources_compile_byte_identical_dialogue_prompts(sources) -> None:
    """파일 source와 pg source로 해석한 콘텐츠가 **같은 프롬프트 바이트**를 만든다.

    설계 §12.2-2. 스펙 dataclass 동등성만으로는 부족하다 — 컴파일러는 `source_digest`를
    metadata에 싣고 리스트 필드를 순서대로 렌더하므로, 직렬화 경로가 달라지면 스펙이 같아도
    프롬프트가 달라질 수 있다.
    """

    file_source, pg_source = sources
    compiler = split_compiler(writer_register="v2")
    file_quest = resolvers.quest_for_character_uid(file_source, FIXTURE_IDS.character_uid)
    pg_quest = resolvers.quest_for_character_uid(pg_source, FIXTURE_IDS.character_uid)
    file_chapter = resolvers.resolve_quest_chapter(
        file_source, file_quest, FIXTURE_IDS.chapter_uids[0]
    )
    pg_chapter = resolvers.resolve_quest_chapter(
        pg_source, pg_quest, FIXTURE_IDS.chapter_uids[0]
    )
    assert file_chapter.definition.chapter_key == FIXTURE_IDS.chapter_ids[0]
    assert pg_chapter.definition.chapter_key == FIXTURE_IDS.chapter_ids[0]
    asset_revision = file_chapter.definition.scene.chapter_asset_revision
    assert asset_revision == pg_chapter.definition.scene.chapter_asset_revision
    assets_file = resolvers.resolve_chapter_assets(file_source, asset_revision)
    assets_pg = resolvers.resolve_chapter_assets(pg_source, asset_revision)

    compiled = []
    for source, quest, chapter, assets in (
        (file_source, file_quest, file_chapter, assets_file),
        (pg_source, pg_quest, pg_chapter, assets_pg),
    ):
        contract = chapter.contract
        compiled.append(
            compiler.compile_dialogue(
                persona=resolvers.resolve_persona_v5(source, quest.persona_revision),
                relationship_profile=resolvers.resolve_relationship_profile(
                    source, quest.chapters[0].profile_revision
                ),
                contract=contract,
                assets=assets,
                prompt_input=_dialogue_prompt_input(
                    chapter_key=contract.chapter_key,
                    scene_key=contract.scene_key,
                    user_display_name="차성우",
                ),
                required_predecessors=(),
            )
        )

    assert compiled[0].messages == compiled[1].messages
    assert compiled[0].prompt_version == compiled[1].prompt_version
    assert compiled[0].persona_digest == compiled[1].persona_digest
