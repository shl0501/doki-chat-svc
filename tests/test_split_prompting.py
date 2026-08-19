from __future__ import annotations

import inspect
from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.local_registries import LocalModelConfigRegistry
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import NO_CARRYOVER_EVALUATION_POLICY
from relationship_quest_chat.domain.prompting import split as split_module
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    SplitPromptCompiler,
)
from tests.content_contracts import chapter_content, split_compiler

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_split_prompt_compiler_satisfies_the_prompt_compiler_port() -> None:
    """spec §2 결정 4·5, §5: `SplitPromptCompilerPort`는 `ChapterModelPipeline`이 요구하는
    전부다 — 구체 `SplitPromptCompiler`가 그 shape을 실제로 채우는지(속성은 값을 갖고,
    메서드는 호출 가능한지) 여기서 고정한다. eval의 `LegacySplitPromptCompiler`(Task 6)도
    같은 포트를 구조적으로 만족해야 파이프라인에 갈아끼울 수 있다."""

    compiler = split_compiler()

    assert compiler.frame is not None
    assert isinstance(compiler.dialogue_model_config_version, str)
    assert isinstance(compiler.assessor_vocabulary, str)

    for method_name in (
        "compile_dialogue",
        "compile_assessment",
        "compile_final_dialogue",
        "repair_messages",
        "compile_user_final_message",
    ):
        assert callable(getattr(compiler, method_name))


@pytest.mark.parametrize(
    ("version", "effort", "max_output_tokens"),
    [
        ("dialogue-gemini-3-6-flash-minimal-v1", "minimal", 600),
        ("assessor-gemini-3-6-flash-low-v1", "low", 1200),
        ("final-dialogue-gemini-3-6-flash-minimal-v1", "minimal", 600),
    ],
)
def test_split_model_configs_are_independently_pinned(
    version: str, effort: str, max_output_tokens: int
) -> None:
    config = LocalModelConfigRegistry(PROJECT_ROOT / "data" / "models").resolve(version)

    assert config.model == "gemini-3.6-flash"
    assert config.reasoning_effort == effort
    assert config.max_output_tokens == max_output_tokens


def test_split_module_source_does_not_hardcode_the_character_name() -> None:
    """Regression: the compiler must read the display name from PersonaSpec, not literals."""

    source = Path(inspect.getfile(split_module)).read_text(encoding="utf-8")
    assert "한서윤" not in source


def test_compile_dialogue_rejects_a_flat_persona() -> None:
    """r5-only 컴파일러는 flat legacy `PersonaSpec`을 받으면 AttributeError가 아니라
    명시적으로 실패해야 한다 — r3/r4 컴파일 경로는
    `relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler`로
    이관됐다."""
    from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry

    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    flat_persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )

    with pytest.raises(ValueError, match="r5-only"):
        split_compiler("han-seoyun", "FIRST_MEETING_CAFE").compile_dialogue(
            persona=flat_persona,
            prompt_input=DialoguePromptInput(
                chapter_id=content.contract.chapter_id,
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
        quest_for_character,
        resolve_persona_v5,
    )

    source = FileContentSource(PROJECT_ROOT / "data")
    quest = quest_for_character(source, "han-seoyun")
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")

    with pytest.raises(ValueError, match="requires a relationship profile"):
        split_compiler("han-seoyun", "FIRST_MEETING_CAFE").compile_dialogue(
            persona=resolve_persona_v5(source, quest.persona_revision),
            prompt_input=DialoguePromptInput(
                chapter_id=content.contract.chapter_id,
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
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    with pytest.raises(ValueError, match="prompt frame is required"):
        SplitPromptCompiler(bundle=content.prompt_bundle, chapter_definition=content.definition)
    other = replace(content.prompt_frame, revision="split-frame-r5-v999")
    with pytest.raises(ValueError, match="different frame"):
        SplitPromptCompiler(
            bundle=content.prompt_bundle, frame=other, chapter_definition=content.definition
        )
    compiler = split_compiler("han-seoyun", "FIRST_MEETING_CAFE")
    assert compiler.frame.revision == content.prompt_frame.revision


def test_compiled_prompt_carries_the_frame_pin() -> None:
    from relationship_quest_chat.adapters.content.file_source import FileContentSource
    from relationship_quest_chat.domain.content.resolvers import (
        quest_for_character,
        resolve_persona_v5,
        resolve_relationship_profile,
    )

    source = FileContentSource(PROJECT_ROOT / "data")
    quest = quest_for_character(source, "han-seoyun")
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    compiler = split_compiler("han-seoyun", "FIRST_MEETING_CAFE")
    compiled = compiler.compile_assessment(
        persona=resolve_persona_v5(source, quest.persona_revision),
        relationship_profile=resolve_relationship_profile(source, content.binding.profile_revision),
        prompt_input=AssessmentPromptInput(
            chapter_id="FIRST_MEETING_CAFE",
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
