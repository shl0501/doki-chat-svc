"""Tests for the generation assembly layer (`application/pipeline.py`).

`NeverCalledClient` is exported for reuse by later POC tasks' tests.
`make_pass_archive` now lives in `tests.support.archives`.
"""

from __future__ import annotations

import hashlib
import importlib
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import (
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.adapters.llm import role_clients as role_clients_mod
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application import pipeline as pipeline_mod
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.application.pipeline import (
    ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_USER_PROFILE_DISPLAY_NAME,
    DIALOGUE_MODEL_CONFIG_VERSION,
    FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    PipelineFactory,
)
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
)
from relationship_quest_chat.domain.content.resolvers import resolve_chapter_definition
from relationship_quest_chat.domain.prompting.models import (
    DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION as USER_FINAL_MODEL_CONFIG_VERSION,
)
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.ports.author import RoleClients
from relationship_quest_chat.ports.content_registry import UnknownContentRevision
from tests.content_contracts import (
    archived_chapter_content,
    archived_predecessor_keys,
    archived_quest_spec,
    split_compiler,
)
from tests.support.archives import make_pass_archive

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
        AUTHORING_ROOT / "relationship-profiles" / "wang-dagyeong-first-meeting-cafe-r1.json",
        REPO / "data" / "relationship_profiles" / "wang-dagyeong-first-meeting-cafe-r1.json",
        "7547141a4db6f9d97ae09be74a6a44fb88c6cf08937439cf9218b78bb2cc228e",
    ),
    (
        AUTHORING_ROOT / "relationship-profiles" / "wang-dagyeong-first-date-musical-r1.json",
        REPO / "data" / "relationship_profiles" / "wang-dagyeong-first-date-musical-r1.json",
        "ffa711f742ccf218e6c3664175a2f20718f224af83081a006932318698bad409",
    ),
    (
        AUTHORING_ROOT / "relationship-profiles" / "wang-dagyeong-some-date-yajang-r1.json",
        REPO / "data" / "relationship_profiles" / "wang-dagyeong-some-date-yajang-r1.json",
        "f138615e424f7edb015d9ae3b4b007321e0f7b8e199041b5134f830350735f8b",
    ),
)


class NeverCalledClient:
    """제작 단계 테스트에서 provider가 절대 호출되지 않음을 고정한다."""

    def complete_structured(self, request):
        raise AssertionError("provider must not be called during pipeline construction")


class _FixedRoleClientFactory:
    def __init__(self, clients: RoleClients) -> None:
        self._clients = clients

    def clients_for(self, bundle: object) -> RoleClients:
        return self._clients


def _never_called_clients() -> RoleClients:
    return RoleClients(
        dialogue=NeverCalledClient(),
        assessor=NeverCalledClient(),
        final=NeverCalledClient(),
    )


def _factory() -> PipelineFactory:
    return PipelineFactory(
        _FixedRoleClientFactory(_never_called_clients()),
        content_source=FileContentSource(REPO / "data"),
    )


def _make(factory, quest, chapter_key, **kwargs):
    content = archived_chapter_content(quest.quest_revision, chapter_key)
    kwargs.setdefault("assets", content.assets)
    return factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=content.binding.profile_revision,
        chapter_id=content.definition.chapter_key,
        contract=content.contract,
        chapter_definition=content.definition,
        prompt_bundle=content.prompt_bundle,
        prompt_frame=content.prompt_frame,
        **kwargs,
    )


def test_factory_builds_pipeline_for_each_chapter():
    factory = _factory()
    quest = archived_quest_spec("han-seoyun-quest-v10")
    for binding in quest.chapters:
        assert binding.chapter_revision is not None
        chapter_key = resolve_chapter_definition(
            _file_source(), binding.chapter_revision
        ).chapter_key
        pipeline = _make(factory, quest, chapter_key, prior_archives=())
        assert isinstance(pipeline, ChapterModelPipeline)
        assert pipeline.contract.chapter_key == chapter_key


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
    factory = _factory()
    quest = archived_quest_spec("wang-dagyeong-quest-v11")

    assert factory.persona_for(quest.persona_revision).revision == "wang-dagyeong-r2"
    for binding in quest.chapters:
        assert binding.chapter_revision is not None
        chapter_key = resolve_chapter_definition(
            _file_source(), binding.chapter_revision
        ).chapter_key
        content = archived_chapter_content(quest.quest_revision, chapter_key)
        pipeline = factory.make(
            persona_revision=quest.persona_revision,
            profile_revision=binding.profile_revision,
            chapter_id=content.definition.chapter_key,
            assets=content.assets,
            prior_archives=(),
            contract=content.contract,
            chapter_definition=content.definition,
            prompt_bundle=content.prompt_bundle,
            prompt_frame=content.prompt_frame,
        )
        assert pipeline.r5_context is not None
        assert pipeline.r5_context.persona.revision == quest.persona_revision
        assert pipeline.r5_context.relationship_profile.revision == (binding.profile_revision)
        pipeline.r5_context.relationship_profile.validate_for(
            persona=pipeline.r5_context.persona,
            contract=pipeline.contract,
        )


def test_wang_prompt_contains_only_the_selected_character_wire():
    factory = _factory()
    quest = archived_quest_spec("wang-dagyeong-quest-v11")
    content = archived_chapter_content(quest.quest_revision, "WANG_FIRST_MEETING_NIGHT_STORE")
    pipeline = factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=content.binding.profile_revision,
        chapter_id="WANG_FIRST_MEETING_NIGHT_STORE",
        assets=content.assets,
        prior_archives=(),
        contract=content.contract,
        chapter_definition=content.definition,
        prompt_bundle=content.prompt_bundle,
        prompt_frame=content.prompt_frame,
    )
    context = pipeline.r5_context
    assert context is not None

    compiled = split_compiler(
        "wang-dagyeong-quest-v11", "WANG_FIRST_MEETING_NIGHT_STORE"
    ).compile_dialogue(
        persona=context.persona,
        relationship_profile=context.relationship_profile,
        prompt_input=DialoguePromptInput(
            chapter_id=pipeline.contract.chapter_key,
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

    assert compiled.persona_revision == "wang-dagyeong-r2"
    assert compiled.relationship_profile_revision == ("wang-dagyeong-first-meeting-night-store-r2")
    assert "왕다경" in prompt_text
    assert "wang-dagyeong-r2" in prompt_text
    assert "한서윤" not in prompt_text
    assert "han-seoyun" not in prompt_text


def test_factory_rejects_unknown_persona_revision():
    with pytest.raises(UnknownContentRevision):
        _factory().persona_for("not-a-persona")


def test_memoryless_pipeline_forbids_archives():
    factory = _factory()
    quest = archived_quest_spec("han-seoyun-quest-v10")
    binding = archived_chapter_content(quest.quest_revision, "FIRST_DATE_MUSICAL").binding
    pipeline = _make(factory, quest, "FIRST_DATE_MUSICAL", prior_archives=())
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
    factory = _factory()
    quest = archived_quest_spec("han-seoyun-quest-v10")

    ch2_pipeline = _make(
        factory,
        quest,
        "FIRST_DATE_MUSICAL",
        prior_archives=(make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),),
        required_predecessors=archived_predecessor_keys(quest.quest_revision, "FIRST_DATE_MUSICAL"),
    )
    assert ch2_pipeline.r5_context is not None
    assert ch2_pipeline.r5_context.carryover_policy == SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION

    ch3_pipeline = _make(
        factory,
        quest,
        "SOME_DATE_YAJANG",
        prior_archives=(
            make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),
            make_pass_archive("FIRST_DATE_MUSICAL", Stage.FLIRTING),
        ),
        required_predecessors=archived_predecessor_keys(quest.quest_revision, "SOME_DATE_YAJANG"),
    )
    assert ch3_pipeline.r5_context is not None
    assert ch3_pipeline.r5_context.carryover_policy == SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION


def test_carryover_pipeline_rejects_wrong_chain():
    factory = _factory()
    quest = archived_quest_spec("han-seoyun-quest-v10")
    with pytest.raises(ValueError):
        _make(
            factory,
            quest,
            "SOME_DATE_YAJANG",
            prior_archives=(make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),),
            required_predecessors=archived_predecessor_keys(
                quest.quest_revision, "SOME_DATE_YAJANG"
            ),
        )


def test_build_role_clients_reads_the_key_named_by_the_model_config(monkeypatch):
    """§9.6: 각 역할이 모델 설정의 `apiKeyEnv`가 지목하는 변수를 읽는다.
    현행 설정은 모두 `GEMINI_API_KEY`이므로 그 변수 하나로 구성된다."""

    monkeypatch.setattr(role_clients_mod, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: list[tuple[str, str]] = []

    def _fake_build(*, config, api_key, langfuse_tracing=False, langfuse_prompt=None):
        seen.append((config.config_version, api_key))
        return NeverCalledClient()

    monkeypatch.setattr(role_clients_mod, "build_author_client", _fake_build)

    clients = EnvRoleClientFactory(_file_source()).clients_for(None)

    assert isinstance(clients, RoleClients)
    assert seen == [
        (DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
        (ASSESSOR_MODEL_CONFIG_VERSION, "test-key"),
        (FINAL_DIALOGUE_MODEL_CONFIG_VERSION, "test-key"),
        (USER_FINAL_MODEL_CONFIG_VERSION, "test-key"),
    ]


def test_pipeline_factory_wires_user_final_client_and_model_config() -> None:
    user_final_client = StubStructuredAuthorClient(
        [{"schemaVersion": "user-final-message-v1", "message": "다음에 봬요."}]
    )
    clients = RoleClients(
        dialogue=NeverCalledClient(),
        assessor=NeverCalledClient(),
        final=NeverCalledClient(),
        user_final=user_final_client,
        user_final_model_config_version="dialogue-gemini-3-6-flash-minimal-v1",
    )
    factory = PipelineFactory(
        _FixedRoleClientFactory(clients), content_source=FileContentSource(REPO / "data")
    )
    quest = archived_quest_spec("han-seoyun-quest-v10")
    content = archived_chapter_content(quest.quest_revision, "FIRST_MEETING_CAFE")
    pipeline = factory.make(
        persona_revision=quest.persona_revision,
        profile_revision=content.binding.profile_revision,
        chapter_id=content.contract.chapter_key,
        assets=content.assets,
        prior_archives=(),
        contract=content.contract,
        chapter_definition=content.definition,
        prompt_bundle=content.prompt_bundle,
        prompt_frame=content.prompt_frame,
    )

    pipeline.generate_user_final_message(
        history=(),
        terminal_action=content.contract.terminal_action,
        character_display_name="한서윤",
    )

    assert user_final_client.requests[0].model_config_version == (
        "dialogue-gemini-3-6-flash-minimal-v1"
    )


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
    importlib.reload(pipeline_mod)  # 재import 자체가 예외를 던지지 않아야 한다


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
    assert factory.user_display_name == DEFAULT_USER_PROFILE_DISPLAY_NAME


def test_custom_user_profile_display_name_overrides_the_default():
    """The single seam swaps cleanly: a caller-supplied name replaces the default
    without touching any other construction site."""
    factory = PipelineFactory(
        _FixedRoleClientFactory(_never_called_clients()),
        content_source=FileContentSource(REPO / "data"),
        user_profile_display_name="테스트유저",
    )

    assert factory.user_display_name == "테스트유저"
