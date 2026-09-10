from __future__ import annotations

from dataclasses import replace

import pytest

from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    SplitPromptCompiler,
)
from tests.support.content import (
    ARCHIVED_HAN_QUEST_REVISION,
    archived_chapter_content,
    archived_quest_spec,
    split_compiler,
)
from tests.support.paths import REPO_ROOT

PROJECT_ROOT = REPO_ROOT


def test_compile_dialogue_rejects_a_flat_persona() -> None:
    """r5-only 컴파일러는 flat legacy `PersonaSpec`을 받으면 AttributeError가 아니라
    명시적으로 실패해야 한다 — r3/r4 컴파일 경로는
    `relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler`로
    이관됐다."""
    from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry

    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    flat_persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )

    with pytest.raises(ValueError, match="r5-only"):
        split_compiler(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE").compile_dialogue(
            persona=flat_persona,
            prompt_input=DialoguePromptInput(
                chapter_key=content.contract.chapter_key,
                scene_key=content.contract.scene_key,
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                history=(),
                current_user_message="공연도 자주 보세요?",
            ),
            relationship_profile=None,
            contract=content.contract,
            assets=content.assets,
        )


def test_compile_dialogue_rejects_a_missing_relationship_profile() -> None:
    """r5 persona여도 `relationship_profile=None`이면 명시적으로 거절한다 — 이 가드는
    지금까지 eval의 `LegacySplitPromptCompiler` 위임 테스트에서만 간접 검증됐다
    (`relationship_quest_eval.legacy.split_compiler`의 r5 위임 분기가 같은 예외를
    던진다). 서빙 자체 테스트로도 고정한다."""
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.domain.content.resolvers import (
        resolve_persona_v5,
    )

    source = FileContentSource(PROJECT_ROOT / "data")
    quest = archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION)
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")

    with pytest.raises(ValueError, match="requires a relationship profile"):
        split_compiler(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE").compile_dialogue(
            persona=resolve_persona_v5(source, quest.persona_revision),
            prompt_input=DialoguePromptInput(
                chapter_key=content.contract.chapter_key,
                scene_key=content.contract.scene_key,
                meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
                history=(),
                current_user_message="공연도 자주 보세요?",
            ),
            relationship_profile=None,
            contract=content.contract,
            assets=content.assets,
        )


def test_compiler_requires_a_frame_matching_the_bundle() -> None:
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    with pytest.raises(ValueError, match="prompt frame is required"):
        SplitPromptCompiler(bundle=content.prompt_bundle, chapter_definition=content.definition)
    other = replace(content.prompt_frame, revision="split-frame-r5-v999")
    with pytest.raises(ValueError, match="different frame"):
        SplitPromptCompiler(
            bundle=content.prompt_bundle, frame=other, chapter_definition=content.definition
        )
    compiler = split_compiler(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    assert compiler.frame.revision == content.prompt_frame.revision


def test_compiled_prompt_carries_the_frame_pin() -> None:
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.domain.content.resolvers import (
        resolve_persona_v5,
        resolve_relationship_profile,
    )

    source = FileContentSource(PROJECT_ROOT / "data")
    quest = archived_quest_spec(ARCHIVED_HAN_QUEST_REVISION)
    content = archived_chapter_content(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    compiler = split_compiler(ARCHIVED_HAN_QUEST_REVISION, "FIRST_MEETING_CAFE")
    compiled = compiler.compile_assessment(
        persona=resolve_persona_v5(source, quest.persona_revision),
        relationship_profile=resolve_relationship_profile(source, content.binding.profile_revision),
        prompt_input=AssessmentPromptInput(
            chapter_key="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
            character_dialogue="저도 반가워요.",
        ),
        contract=content.contract,
        assets=content.assets,
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    assert compiled.prompt_frame_revision == content.prompt_frame.revision
    assert compiled.prompt_frame_digest == content.prompt_frame.source_digest
