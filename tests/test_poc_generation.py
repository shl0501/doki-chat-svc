"""Tests for the POC generation assembly layer (`poc_api/generation.py`).

`make_pass_archive` and `NeverCalledClient` are exported for reuse by later
POC tasks' tests.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.application.split_generation import (
    R5SplitGenerationContext,
    SplitModelPipeline,
)
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
    SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION,
    ChapterDialogueArchive,
)
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.evaluation import cli as evaluation_cli
from relationship_quest_chat.poc_api import generation

REPO = Path(__file__).resolve().parents[1]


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
        pipeline = factory.make(chapter_id, ())
        assert isinstance(pipeline, SplitModelPipeline)
        assert pipeline.contract.chapter_id == chapter_id


def test_memoryless_pipeline_forbids_archives():
    factory = generation.PocPipelineFactory(_never_called_clients())
    pipeline = factory.make("FIRST_DATE_MUSICAL", ())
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
        "FIRST_DATE_MUSICAL",
        (make_pass_archive("FIRST_MEETING_CAFE", Stage.ACQUAINTANCE),),
    )
    assert ch2_pipeline.r5_context is not None
    assert (
        ch2_pipeline.r5_context.carryover_policy
        == SUCCESSFUL_CHAPTER_TRANSCRIPT_SCHEMA_VERSION
    )

    ch3_pipeline = factory.make(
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
