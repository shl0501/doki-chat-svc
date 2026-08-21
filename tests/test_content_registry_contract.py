"""파일 source와 pg source의 동치 계약 (설계 §12.3, §12.2-2).

같은 revision에 **같은 스펙**이 나와야 한다 — 이것이 "DB로 옮겼더니 내용이 달라졌다" 클래스를
구조적으로 막는 지점이다. digest 동일성은 두 층에서 본다.

* **포트 반환값**(`raw()`의 두 번째 요소): 5개 kind 전부.
* **스펙 필드**(`source_digest`): persona / relationship_profile / model_config **3개만**.
  `ChapterPromptAssets`에는 `source_digest` 필드가 없다(§5.2). `QuestSpec`은 필드 자체는 있지만
  `test_resolved_specs_match`의 dataclass 동등성이 이미 포함해 검증하므로 별도 케이스로 늘리지
  않는다.

`data/quests/`는 Phase 3 저작이므로, quest가 필요한 대부분의 테스트는 tmp 픽스처 트리에서
돈다(`sources` fixture). 마지막 프롬프트 byte-일치 테스트만 예외다 — 그 테스트의 목적은 "실
콘텐츠가 어느 source를 거쳐도 같은 프롬프트가 되는가"이므로 합성 데이터가 아니라 실
`data/`를 그대로 발행해 검증한다(`pg_published` fixture). 그 경로는 quest 없이도 성립하는
persona/profile revision을 직접 지정한다 — quest 자체의 동치성은 이미 `sources` 계열
테스트가 고정한다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.domain.content import resolvers
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput
from relationship_quest_chat.ports.content_registry import CONTENT_KINDS
from tests.content_contracts import split_compiler
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_REVISION,
    build_fixture_data_tree,
)

pytestmark = pytest.mark.pg

REPO = Path(__file__).resolve().parents[1]

CASES: tuple[tuple[str, str], ...] = (
    ("persona", "han-seoyun-musical-r5"),
    ("relationship_profile", "han-seoyun-first-meeting-r1"),
    ("quest", FIXTURE_QUEST_REVISION),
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

# 3b 프롬프트 byte-일치 테스트 전용 — 실 `data/`에는 아직 quest가 없으므로 챕터 1
# (`FIRST_MEETING_CAFE`)이 실제로 pin하는 persona/profile revision을 직접 못박는다. 두
# 값 모두 CASES에도 등장하는 실 저장소 정본이다.
_REAL_CH1_PERSONA_REVISION = "han-seoyun-musical-r5"
_REAL_CH1_PROFILE_REVISION = "han-seoyun-first-meeting-r1"


def _dialogue_prompt_input(
    *, chapter_id: str, scene_key: str, user_display_name: str | None = None
) -> DialoguePromptInput:
    """턴 1, 사용자 발화 1개, 빈 history.

    `tests/test_modular_split_prompting.py`의 `_dialogue_input`이 쓰는 최소 입력과 같다.
    """

    return DialoguePromptInput(
        chapter_id=chapter_id,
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

    data_dir = build_fixture_data_tree(tmp_path)
    publish(data_dir=data_dir, engine=pg_content_clean)
    return FileContentSource(data_dir), PostgresContentSource(pg_content_clean)


@pytest.fixture()
def pg_published(pg_content_clean):
    """실 저장소 `data/`를 pg에 발행하고 그 엔진을 돌려준다 — 3b 전용.

    `sources`는 quest가 없는 실 `data/`의 한계를 피하려고 합성 트리를 쓰지만, 이 fixture는
    반대로 실 콘텐츠 자체가 어느 source를 거쳐도 같은 프롬프트가 되는지 봐야 하므로 실
    트리를 그대로 발행한다.
    """

    publish(data_dir=REPO / "data", engine=pg_content_clean)
    return pg_content_clean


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
        file_source.pointer("quest", FIXTURE_CHARACTER_ID)
        == pg_source.pointer("quest", FIXTURE_CHARACTER_ID)
        == FIXTURE_QUEST_REVISION
    )


def test_quest_and_chapter_asset_helpers_match(sources) -> None:
    file_source, pg_source = sources

    assert resolvers.quest_for_character(file_source, FIXTURE_CHARACTER_ID) == (
        resolvers.quest_for_character(pg_source, FIXTURE_CHARACTER_ID)
    )
    assert resolvers.chapter_assets_for_chapter(file_source, "SOME_DATE_YAJANG") == (
        resolvers.chapter_assets_for_chapter(pg_source, "SOME_DATE_YAJANG")
    )
    assert resolvers.list_quests(file_source) == resolvers.list_quests(pg_source)


def test_both_sources_compile_byte_identical_dialogue_prompts(pg_published) -> None:
    """파일 source와 pg source로 해석한 콘텐츠가 **같은 프롬프트 바이트**를 만든다.

    설계 §12.2-2. 스펙 dataclass 동등성만으로는 부족하다 — 컴파일러는 `source_digest`를
    metadata에 싣고 리스트 필드를 순서대로 렌더하므로, 직렬화 경로가 달라지면 스펙이 같아도
    프롬프트가 달라질 수 있다.
    """

    file_source = FileContentSource(REPO / "data")
    pg_source = PostgresContentSource(pg_published)
    compiler = split_compiler(writer_register="v2")
    module = chapter_module("FIRST_MEETING_CAFE")

    assets_file, asset_revision = resolvers.chapter_assets_for_chapter(
        file_source, module.chapter_id
    )
    assets_pg, asset_revision_pg = resolvers.chapter_assets_for_chapter(
        pg_source, module.chapter_id
    )
    assert asset_revision == asset_revision_pg

    compiled = []
    for source, assets in ((file_source, assets_file), (pg_source, assets_pg)):
        contract = module.contract_factory(assets=assets)
        compiled.append(
            compiler.compile_dialogue(
                persona=resolvers.resolve_persona_v5(source, _REAL_CH1_PERSONA_REVISION),
                relationship_profile=resolvers.resolve_relationship_profile(
                    source, _REAL_CH1_PROFILE_REVISION
                ),
                contract=contract,
                assets=assets,
                prompt_input=_dialogue_prompt_input(
                    chapter_id=contract.chapter_id,
                    scene_key=contract.scene_key,
                    user_display_name="차성우",
                ),
                required_predecessors=(),
            )
        )

    assert compiled[0].messages == compiled[1].messages
    assert compiled[0].prompt_version == compiled[1].prompt_version
    assert compiled[0].persona_digest == compiled[1].persona_digest
