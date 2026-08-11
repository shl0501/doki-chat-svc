"""Tests for the POC generation assembly layer (`poc_api/generation.py`).

`make_pass_archive` and `NeverCalledClient` are exported for reuse by later
POC tasks' tests.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from relationship_quest_chat.application.split_generation import (
    R5SplitGenerationContext,
    SplitModelPipeline,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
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

REPO = Path(__file__).resolve().parents[1]
AUTHORING_ROOT = REPO / "docs" / "character-authoring" / "modern-women-100-v1"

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


def _never_called_clients() -> generation.PocRoleClients:
    return generation.PocRoleClients(
        dialogue=NeverCalledClient(),
        assessor=NeverCalledClient(),
        final=NeverCalledClient(),
    )


def test_factory_builds_pipeline_for_each_chapter():
    factory = generation.PocPipelineFactory(_never_called_clients())
    for chapter_id in ("FIRST_MEETING_CAFE", "FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"):
        pipeline = factory.make("han-seoyun", chapter_id, ())
        assert isinstance(pipeline, SplitModelPipeline)
        assert pipeline.contract.chapter_id == chapter_id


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
    factory = generation.PocPipelineFactory(_never_called_clients())
    pins = generation.character_pins("wang-dagyeong")

    assert factory.persona_for("wang-dagyeong").revision == "wang-dagyeong-r1"
    for chapter_id, profile_revision in pins.chapter_profile_revisions.items():
        pipeline = factory.make("wang-dagyeong", chapter_id, ())
        assert pipeline.r5_context is not None
        assert pipeline.r5_context.persona.revision == pins.persona_revision
        assert pipeline.r5_context.relationship_profile.revision == profile_revision
        pipeline.r5_context.relationship_profile.validate_for(
            persona=pipeline.r5_context.persona,
            contract=pipeline.contract,
        )


def test_wang_prompt_contains_only_the_selected_character_wire():
    factory = generation.PocPipelineFactory(_never_called_clients())
    pipeline = factory.make("wang-dagyeong", "FIRST_MEETING_CAFE", ())
    context = pipeline.r5_context
    assert context is not None

    compiled = SplitPromptCompiler().compile_dialogue(
        persona=context.persona,
        relationship_profile=context.relationship_profile,
        prompt_input=DialoguePromptInput(
            chapter_id=pipeline.contract.chapter_id,
            scene_key=pipeline.contract.scene_key,
            meeting_context=MeetingContext.CHANCE_ENCOUNTER,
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
        "wang-dagyeong-first-meeting-cafe-r1"
    )
    assert "왕다경" in prompt_text
    assert "wang-dagyeong-r1" in prompt_text
    assert "한서윤" not in prompt_text
    assert "han-seoyun" not in prompt_text


def test_factory_rejects_unknown_character_id():
    factory = generation.PocPipelineFactory(_never_called_clients())

    with pytest.raises(ValueError, match="unknown characterId"):
        factory.persona_for("not-a-character")


def test_memoryless_pipeline_forbids_archives():
    factory = generation.PocPipelineFactory(_never_called_clients())
    pipeline = factory.make("han-seoyun", "FIRST_DATE_MUSICAL", ())
    assert pipeline.r5_context is not None
    assert pipeline.r5_context.carryover_policy == NO_CARRYOVER_EVALUATION_POLICY

    profile = LocalRelationshipProfileRegistry(REPO / "data" / "relationship_profiles").resolve(
        generation.R5_CHAPTER_PROFILE_REVISIONS["FIRST_DATE_MUSICAL"]
    )
    with pytest.raises(ValueError):
        R5SplitGenerationContext(
            persona=factory.persona,
            relationship_profile=profile,
            prior_chapter_transcripts=(
                make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),
            ),
            carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
        )


def test_carryover_pipeline_accepts_matching_chain():
    factory = generation.PocPipelineFactory(_never_called_clients())

    ch2_pipeline = factory.make(
        "han-seoyun",
        "FIRST_DATE_MUSICAL",
        (make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),),
    )
    assert ch2_pipeline.r5_context is not None
    assert (
        ch2_pipeline.r5_context.carryover_policy
        == SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
    )

    ch3_pipeline = factory.make(
        "han-seoyun",
        "SOME_DATE_YAJANG",
        (
            make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),
            make_pass_archive("FIRST_DATE_MUSICAL", Stage.FLIRTING),
        ),
    )
    assert ch3_pipeline.r5_context is not None
    assert (
        ch3_pipeline.r5_context.carryover_policy
        == SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
    )


def test_carryover_pipeline_rejects_wrong_chain():
    factory = generation.PocPipelineFactory(_never_called_clients())
    with pytest.raises(ValueError):
        factory.make(
            "han-seoyun",
            "SOME_DATE_YAJANG",
            (make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),),
        )


def test_profile_revision_map_matches_evaluation_arm():
    assert (
        generation.R5_CHAPTER_PROFILE_REVISIONS
        == evaluation_cli._R5_CHAPTER_PROFILE_REVISIONS
    )


def test_default_role_clients_requires_api_key_lazily(monkeypatch):
    monkeypatch.setattr(generation, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        generation.default_role_clients()


# ---------------------------------------------------------------------------
# Task W2 — writer r5-v2 register + POC placeholder user profile name.
# ---------------------------------------------------------------------------


def test_default_user_profile_display_name_is_the_poc_placeholder():
    """The factory's user-profile source defaults to the POC placeholder "차성우"
    (docs/superpowers/specs/2026-08-11-writer-spoken-register-username-design.md)
    — a single named constant, not a literal buried at each call site, so a later
    real-profile lookup only has to replace this one default."""
    factory = generation.PocPipelineFactory(_never_called_clients())

    assert factory.user_display_name == "차성우"
    assert factory.user_display_name == generation.DEFAULT_USER_PROFILE_DISPLAY_NAME


def test_custom_user_profile_display_name_overrides_the_default():
    """The single seam swaps cleanly: a caller-supplied name replaces the default
    without touching any other construction site."""
    factory = generation.PocPipelineFactory(
        _never_called_clients(), user_profile_display_name="테스트유저"
    )

    assert factory.user_display_name == "테스트유저"
