"""Tests for the generation assembly layer (`application/pipeline.py`).

`make_pass_archive` and `NeverCalledClient` are exported for reuse by later
POC tasks' tests.
"""

from __future__ import annotations

import hashlib
import importlib
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm import role_clients as role_clients_mod
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.application.split_generation import (
    R5SplitGenerationContext,
    SplitModelPipeline,
)
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.content.resolvers import (
    chapter_assets_for_chapter,
    quest_for_character,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    SplitPromptCompiler,
)
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.evaluation import cli as evaluation_cli
from relationship_quest_chat.poc_api import generation
from relationship_quest_chat.ports.content_registry import UnknownContentRevision

REPO = Path(__file__).resolve().parents[1]
AUTHORING_ROOT = REPO / "docs" / "character-authoring" / "modern-women-100-v1"


def _file_source() -> FileContentSource:
    return FileContentSource(REPO / "data")


WANG_RUNTIME_ASSET_PAIRS = (
    (
        AUTHORING_ROOT / "personas" / "wang-dagyeong-r1.json",
        REPO / "data" / "personas" / "wang-dagyeong-r1.json",
        "3c5f43cc3d2833d6889afd8c6c7146e833b82b61d2782a691e913e2f2afd186a",
    ),
    (
        AUTHORING_ROOT
        / "relationship-profiles"
        / "wang-dagyeong-first-meeting-cafe-r1.json",
        REPO
        / "data"
        / "relationship_profiles"
        / "wang-dagyeong-first-meeting-cafe-r1.json",
        "7547141a4db6f9d97ae09be74a6a44fb88c6cf08937439cf9218b78bb2cc228e",
    ),
    (
        AUTHORING_ROOT
        / "relationship-profiles"
        / "wang-dagyeong-first-date-musical-r1.json",
        REPO
        / "data"
        / "relationship_profiles"
        / "wang-dagyeong-first-date-musical-r1.json",
        "ffa711f742ccf218e6c3664175a2f20718f224af83081a006932318698bad409",
    ),
    (
        AUTHORING_ROOT
        / "relationship-profiles"
        / "wang-dagyeong-some-date-yajang-r1.json",
        REPO
        / "data"
        / "relationship_profiles"
        / "wang-dagyeong-some-date-yajang-r1.json",
        "f138615e424f7edb015d9ae3b4b007321e0f7b8e199041b5134f830350735f8b",
    ),
)


class NeverCalledClient:
    """제작 단계 테스트에서 provider가 절대 호출되지 않음을 고정한다."""

    def complete_structured(self, request):
        raise AssertionError("provider must not be called during pipeline construction")


def make_pass_archive(
    chapter_id: str, resulting_stage: Stage, quest_session_id: str = "quest_test"
) -> ChapterDialogueArchive:
    return ChapterDialogueArchive(
        schema_version=SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
        quest_session_id=quest_session_id,
        run_id=f"run_{chapter_id.lower()}",
        chapter_id=chapter_id,
        resulting_stage=resulting_stage,
        messages=(
            ChatMessage(role=ChatRole.USER, content="안녕하세요"),
            ChatMessage(role=ChatRole.ASSISTANT, content="안녕하세요, 반가워요"),
        ),
    )


class _FixedRoleClientFactory:
    def __init__(self, clients: generation.PocRoleClients) -> None:
        self._clients = clients

    def clients_for(self, bundle: object) -> generation.PocRoleClients:
        return self._clients


def _never_called_clients() -> generation.PocRoleClients:
    return generation.PocRoleClients(
        dialogue=NeverCalledClient(),
        assessor=NeverCalledClient(),
        final=NeverCalledClient(),
    )


def _factory() -> generation.PocPipelineFactory:
    return generation.PocPipelineFactory(
        _FixedRoleClientFactory(_never_called_clients()),
        content_source=FileContentSource(REPO / "data"),
    )


def test_factory_builds_pipeline_for_each_chapter():
    factory = _factory()
    quest = quest_for_character(FileContentSource(REPO / "data"), "han-seoyun")
    for binding in quest.chapters:
        assets, _ = chapter_assets_for_chapter(
            FileContentSource(REPO / "data"), binding.chapter_id
        )
        pipeline = factory.make(
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            chapter_id=binding.chapter_id,
            assets=assets,
            prior_archives=(),
        )
        assert isinstance(pipeline, SplitModelPipeline)
        assert pipeline.contract.chapter_id == binding.chapter_id


def test_evaluation_arm_pins_match_the_quest_it_measures():
    """서빙과 평가가 같은 콘텐츠를 측정하는지 고정한다.

    `data/quests/han-seoyun-quest-v2.json`이 이제 `personaRevision`/챕터별
    `profileRevision`의 정본이고 서빙은 여기서 pin을 유도한다(§CLAUDE.md 8·15).
    반면 `evaluation/cli.py`의 `_r5_chapter_arm_context`/`_R5_CHAPTER_PROFILE_REVISIONS`는
    독립적으로 하드코딩된 사본이며 이 quest를 참조하지 않는다 — 누군가 새 프로필
    revision을 발행하고 quest를 그쪽으로 옮기면, 이 테스트 없이는 evaluation CLI가
    조용히 옛 콘텐츠로 Golden을 계속 돌리게 된다.

    `evaluation/cli.py`는 이 브랜치가 소유하지 않는 병행 세션 영역이라(읽기 전용
    import만 허용) `--character` 같은 일반화가 없다 — 현재 딱 `han-seoyun` 하나만
    pin한다. `wang-dagyeong`은 evaluation arm이 아직 다루지 않으므로 여기서 비교할
    pin이 없다(다른 wang-dagyeong 테스트들은 quest/pipeline 자체의 내적 일관성만
    검증한다 — 아래 `test_factory_builds_wang_pipeline_with_exact_persona_and_valid_profiles`
    참조).
    """

    source = _file_source()
    quest = quest_for_character(source, "han-seoyun")
    for binding in quest.chapters:
        arm = evaluation_cli._r5_chapter_arm_context(
            project_root=REPO,
            chapter_id=binding.chapter_id,
            model_config_versions=evaluation_cli._CHAPTER_MODEL_CONFIG_VERSIONS[
                binding.chapter_id
            ],
        )
        assert arm.persona.revision == quest.persona_revision, (
            f"evaluation/cli.py's _r5_chapter_arm_context pins persona revision "
            f"{arm.persona.revision!r} for {binding.chapter_id}, but "
            f"data/quests/han-seoyun-quest-v2.json declares personaRevision "
            f"{quest.persona_revision!r} — fix the persona literal in "
            "evaluation/cli.py's _r5_chapter_arm_context to match the quest (the quest "
            "is the serving source of truth; do not edit it to match evaluation)."
        )
        assert arm.r5_generation_context is not None
        resolved_profile_revision = arm.r5_generation_context.relationship_profile.revision
        assert resolved_profile_revision == binding.profile_revision, (
            f"evaluation/cli.py's _R5_CHAPTER_PROFILE_REVISIONS[{binding.chapter_id!r}] "
            f"pins {resolved_profile_revision!r}, but "
            f"data/quests/han-seoyun-quest-v2.json declares profileRevision "
            f"{binding.profile_revision!r} for that chapter — fix "
            "evaluation/cli.py's _R5_CHAPTER_PROFILE_REVISIONS to match the quest (the "
            "quest is the serving source of truth; do not edit it to match evaluation)."
        )


@pytest.mark.parametrize(
    ("source_path", "runtime_path", "expected_digest"),
    WANG_RUNTIME_ASSET_PAIRS,
)
def test_wang_runtime_assets_are_exact_authoring_bytes(
    source_path: Path,
    runtime_path: Path,
    expected_digest: str,
):
    source_bytes = source_path.read_bytes()
    runtime_bytes = runtime_path.read_bytes()

    assert runtime_bytes == source_bytes
    assert hashlib.sha256(runtime_bytes).hexdigest() == expected_digest


def test_factory_builds_wang_pipeline_with_exact_persona_and_valid_profiles():
    source = FileContentSource(REPO / "data")
    factory = _factory()
    quest = quest_for_character(source, "wang-dagyeong")

    assert factory.persona_for(quest.persona_revision).revision == "wang-dagyeong-r1"
    for binding in quest.chapters:
        content = resolve_quest_chapter(source, quest, binding.chapter_id)
        pipeline = factory.make(
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            chapter_id=binding.chapter_id,
            assets=content.assets,
            prior_archives=(),
            contract=content.contract,
            chapter_definition=content.definition,
            prompt_bundle=content.prompt_bundle,
        )
        assert pipeline.r5_context is not None
        assert pipeline.r5_context.persona.revision == quest.persona_revision
        assert pipeline.r5_context.relationship_profile.revision == (
            binding.profile_revision
        )
        pipeline.r5_context.relationship_profile.validate_for(
            persona=pipeline.r5_context.persona,
            contract=pipeline.contract,
        )


def test_wang_prompt_contains_only_the_selected_character_wire():
    source = FileContentSource(REPO / "data")
    factory = _factory()
    quest = quest_for_character(source, "wang-dagyeong")
    content = resolve_quest_chapter(source, quest, "WANG_FIRST_MEETING_NIGHT_STORE")
    pipeline = factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=content.binding.profile_revision,
        chapter_id="WANG_FIRST_MEETING_NIGHT_STORE",
        assets=content.assets,
        prior_archives=(),
        contract=content.contract,
        chapter_definition=content.definition,
        prompt_bundle=content.prompt_bundle,
    )
    context = pipeline.r5_context
    assert context is not None

    compiled = SplitPromptCompiler().compile_dialogue(
        persona=context.persona,
        relationship_profile=context.relationship_profile,
        prompt_input=DialoguePromptInput(
            chapter_id=pipeline.contract.chapter_id,
            scene_key=pipeline.contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="안녕하세요.",
            prior_chapter_transcripts=(),
        ),
        contract=pipeline.contract,
        assets=pipeline.assets,
        carryover_policy=context.carryover_policy,
    )
    prompt_text = "\n".join(message.content for message in compiled.messages)

    assert compiled.persona_revision == "wang-dagyeong-r1"
    assert compiled.relationship_profile_revision == (
        "wang-dagyeong-first-meeting-night-store-r1"
    )
    assert "왕다경" in prompt_text
    assert "wang-dagyeong-r1" in prompt_text
    assert "한서윤" not in prompt_text
    assert "han-seoyun" not in prompt_text


def test_factory_rejects_unknown_persona_revision():
    with pytest.raises(UnknownContentRevision):
        _factory().persona_for("not-a-persona")


def test_memoryless_pipeline_forbids_archives():
    source = FileContentSource(REPO / "data")
    factory = _factory()
    quest = quest_for_character(source, "han-seoyun")
    binding = quest.binding_for("FIRST_DATE_MUSICAL")
    assets, _ = chapter_assets_for_chapter(source, "FIRST_DATE_MUSICAL")
    pipeline = factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=binding.profile_revision,
        chapter_id="FIRST_DATE_MUSICAL",
        assets=assets,
        prior_archives=(),
    )
    assert pipeline.r5_context is not None
    assert pipeline.r5_context.carryover_policy == NO_CARRYOVER_EVALUATION_POLICY

    profile = LocalRelationshipProfileRegistry(REPO / "data" / "relationship_profiles").resolve(
        binding.profile_revision
    )
    with pytest.raises(ValueError):
        R5SplitGenerationContext(
            persona=factory.persona_for(quest.persona_revision),
            relationship_profile=profile,
            prior_chapter_transcripts=(
                make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),
            ),
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )


def test_carryover_pipeline_accepts_matching_chain():
    source = FileContentSource(REPO / "data")
    factory = _factory()
    quest = quest_for_character(source, "han-seoyun")

    ch2_binding = quest.binding_for("FIRST_DATE_MUSICAL")
    ch2_assets, _ = chapter_assets_for_chapter(source, "FIRST_DATE_MUSICAL")
    ch2_pipeline = factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=ch2_binding.profile_revision,
        chapter_id="FIRST_DATE_MUSICAL",
        assets=ch2_assets,
        prior_archives=(make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),),
        required_predecessors=quest.predecessors("FIRST_DATE_MUSICAL"),
    )
    assert ch2_pipeline.r5_context is not None
    assert (
        ch2_pipeline.r5_context.carryover_policy
        == SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
    )

    ch3_binding = quest.binding_for("SOME_DATE_YAJANG")
    ch3_assets, _ = chapter_assets_for_chapter(source, "SOME_DATE_YAJANG")
    ch3_pipeline = factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=ch3_binding.profile_revision,
        chapter_id="SOME_DATE_YAJANG",
        assets=ch3_assets,
        prior_archives=(
            make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),
            make_pass_archive("FIRST_DATE_MUSICAL", Stage.FLIRTING),
        ),
        required_predecessors=quest.predecessors("SOME_DATE_YAJANG"),
    )
    assert ch3_pipeline.r5_context is not None
    assert (
        ch3_pipeline.r5_context.carryover_policy
        == SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
    )


def test_carryover_pipeline_rejects_wrong_chain():
    source = FileContentSource(REPO / "data")
    factory = _factory()
    quest = quest_for_character(source, "han-seoyun")
    binding = quest.binding_for("SOME_DATE_YAJANG")
    assets, _ = chapter_assets_for_chapter(source, "SOME_DATE_YAJANG")
    with pytest.raises(ValueError):
        factory.make(
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            chapter_id="SOME_DATE_YAJANG",
            assets=assets,
            prior_archives=(make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),),
            required_predecessors=quest.predecessors("SOME_DATE_YAJANG"),
        )


def test_build_role_clients_reads_the_key_named_by_the_model_config(monkeypatch):
    """§9.6: 세 역할이 각자 모델 설정의 `apiKeyEnv`가 지목하는 변수를 읽는다.
    현행 세 설정은 모두 `GEMINI_API_KEY`이므로 그 변수 하나로 셋 다 구성된다."""

    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[tuple[str, str]] = []

    def _fake_build(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        seen.append((config.config_version, api_key))
        return NeverCalledClient()

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    clients = EnvRoleClientFactory(_file_source()).clients_for(None)

    assert isinstance(clients, generation.PocRoleClients)
    assert seen == [
        (generation.DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
        (generation.ASSESSOR_MODEL_CONFIG_VERSION, "test-key"),
        (generation.FINAL_DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
    ]


def test_build_role_clients_names_the_missing_variable(monkeypatch):
    """vendor를 콘텐츠만으로 갈아끼울 수 있게 되는 순간, 없는 키는 '어느 변수가
    없는지'를 말하며 실패해야 한다(§9.6)."""

    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        EnvRoleClientFactory(_file_source()).clients_for(None)


def test_build_role_clients_reads_the_environment_lazily(monkeypatch):
    """import는 환경을 건드리지 않는다 — 호출 시점에만 읽는다."""

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    importlib.reload(generation)  # 재import 자체가 예외를 던지지 않아야 한다


# ---------------------------------------------------------------------------
# Task W2 — writer r5-v2 register + POC placeholder user profile name.
# ---------------------------------------------------------------------------


def test_default_user_profile_display_name_is_the_poc_placeholder():
    """The factory's user-profile source defaults to the POC placeholder "차성우"
    (docs/superpowers/specs/2026-08-11-writer-spoken-register-username-design.md)
    — a single named constant, not a literal buried at each call site, so a later
    real-profile lookup only has to replace this one default."""
    factory = _factory()

    assert factory.user_display_name == "차성우"
    assert factory.user_display_name == generation.DEFAULT_USER_PROFILE_DISPLAY_NAME


def test_custom_user_profile_display_name_overrides_the_default():
    """The single seam swaps cleanly: a caller-supplied name replaces the default
    without touching any other construction site."""
    factory = generation.PocPipelineFactory(
        _FixedRoleClientFactory(_never_called_clients()),
        content_source=FileContentSource(REPO / "data"),
        user_profile_display_name="테스트유저",
    )

    assert factory.user_display_name == "테스트유저"
