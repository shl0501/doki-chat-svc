"""Tests for `relationship_quest_eval.legacy.split_compiler.LegacySplitPromptCompiler`.

Task 6 of the legacy-prompting-extraction plan (design spec
`docs/superpowers/specs/2026-08-19-legacy-prompting-extraction-design.md` §4) copies the
r3/r4 (flat `PersonaSpec`) split-runtime compile branches out of serving
`domain/prompting/split.py` into this eval-only module, alongside a drop-in
`LegacySplitPromptCompiler` that delegates any `PersonaSpecV5` compile call unchanged to
a real serving `SplitPromptCompiler` held internally. Nothing is deleted from serving
yet (that is Task 7) — these tests prove the eval copy is byte-identical to the serving
source it was copied from, both for the legacy branch (a) and the delegated r5 branch (b).
"""

from __future__ import annotations

import inspect
import json

import pytest
from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.local_registries import LocalPersonaRegistry
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.domain.chapter.contract import (
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    compiler_for_bundle,
)
from tests.content_contracts import chapter_content

from relationship_quest_eval.legacy import split_compiler as split_compiler_module
from relationship_quest_eval.legacy.split_compiler import (
    LegacySplitPromptCompiler,
    compiler_for_bundle_legacy,
)
from relationship_quest_eval.paths import eval_package_root, repo_root

PROJECT_ROOT = repo_root()


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )


def _legacy_compiler(character_id: str, chapter_id: str) -> LegacySplitPromptCompiler:
    content = chapter_content(character_id, chapter_id)
    return compiler_for_bundle_legacy(
        content.prompt_bundle,
        content.prompt_frame,
        chapter_definition=content.definition,
    )


def _legacy_r4_prompt_hash_fixture() -> dict[str, object]:
    path = eval_package_root() / "tests" / "fixtures" / "prompt_hashes" / "legacy-r4.json"
    return json.loads(path.read_text())


# --- (a) legacy (flat r4 persona) compile hashes match the frozen serving fixture ---


def test_legacy_r4_empty_history_prompt_hashes_match_frozen_fixture() -> None:
    fixture = _legacy_r4_prompt_hash_fixture()
    chapters = (
        (
            first_meeting_contract(),
            MeetingContext.ARRANGED_INTRODUCTION,
            "다음에 같이 뮤지컬 보러 가실래요?",
            ObjectiveAct.ACCEPT_WITH_CONDITION,
        ),
        (
            first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL")),
            None,
            "저도 서윤 씨가 좋아졌어요. 앞으로도 계속 만나고 싶어요.",
            ObjectiveAct.ACCEPT,
        ),
        (
            some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG")),
            None,
            "저는 서윤 씨를 좋아해요. 우리 사귈래요?",
            ObjectiveAct.ACCEPT,
        ),
    )

    for contract, meeting_context, proposal, required_act in chapters:
        assets = load_chapter_assets(contract.chapter_id)
        compiler = _legacy_compiler("han-seoyun", contract.chapter_id)
        prompts = {
            "dialogue": compiler.compile_dialogue(
                persona=_persona(),
                prompt_input=DialoguePromptInput(
                    chapter_id=contract.chapter_id,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    current_user_message="오늘 만나서 반가워요.",
                ),
                contract=contract,
                assets=assets,
            ),
            "assessment": compiler.compile_assessment(
                persona=_persona(),
                prompt_input=AssessmentPromptInput(
                    chapter_id=contract.chapter_id,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    current_user_message="오늘 만나서 반가워요.",
                    character_dialogue="저도 반가워요.",
                ),
                contract=contract,
                assets=assets,
            ),
            "final": compiler.compile_final_dialogue(
                persona=_persona(),
                prompt_input=FinalDialoguePromptInput(
                    chapter_id=contract.chapter_id,
                    scene_key=contract.scene_key,
                    meeting_context=meeting_context,
                    history=(),
                    user_proposal=proposal,
                    outcome=ChapterOutcome.PASS,
                    required_character_act=required_act,
                    response_context="엔진이 확정한 수락 행동을 자연스럽게 표현한다.",
                ),
                contract=contract,
                assets=assets,
            ),
        }
        expected = fixture["promptHashes"][contract.chapter_id]
        assert {name: prompt.prompt_hash for name, prompt in prompts.items()} == expected


# --- (b) r5 persona delegates unchanged to a real serving SplitPromptCompiler ---


def _r5_delegation_prompt_input(method_name: str, *, chapter_id: str, scene_key: str):
    """Build the prompt input `method_name` needs — one shape per compile
    responsibility, otherwise identical scene/history content across the three."""

    if method_name == "compile_dialogue":
        return DialoguePromptInput(
            chapter_id=chapter_id,
            scene_key=scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
        )
    if method_name == "compile_assessment":
        return AssessmentPromptInput(
            chapter_id=chapter_id,
            scene_key=scene_key,
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="오늘 만나서 반가워요.",
            character_dialogue="저도 반가워요.",
        )
    return FinalDialoguePromptInput(
        chapter_id=chapter_id,
        scene_key=scene_key,
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=(),
        user_proposal="다음에 같이 뮤지컬 보러 가실래요?",
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
        response_context="관람 의사는 받아들이고 세부 선택은 열어 둔다.",
    )


@pytest.mark.parametrize(
    "method_name", ["compile_dialogue", "compile_assessment", "compile_final_dialogue"]
)
def test_legacy_compiler_delegates_r5_persona_byte_identically_to_serving_compiler(
    method_name: str,
) -> None:
    source = FileContentSource(PROJECT_ROOT / "data")
    quest = quest_for_character(source, "han-seoyun")
    content = resolve_quest_chapter(source, quest, "FIRST_MEETING_CAFE")
    persona = resolve_persona_v5(source, quest.persona_revision)
    profile = resolve_relationship_profile(source, content.binding.profile_revision)
    contract = content.contract
    prompt_input = _r5_delegation_prompt_input(
        method_name, chapter_id=contract.chapter_id, scene_key=contract.scene_key
    )
    r5_compiler = compiler_for_bundle(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    legacy_compiler = compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )

    required_predecessors = quest.predecessors("FIRST_MEETING_CAFE")
    call_kwargs = {
        "persona": persona,
        "relationship_profile": profile,
        "prompt_input": prompt_input,
        "contract": contract,
        "assets": content.assets,
        "required_predecessors": required_predecessors,
    }
    r5_compiled = getattr(r5_compiler, method_name)(**call_kwargs)
    legacy_compiled = getattr(legacy_compiler, method_name)(**call_kwargs)

    assert legacy_compiled.prompt_hash == r5_compiled.prompt_hash


# --- (c) knob validation errors ---


@pytest.mark.parametrize(
    "knob",
    (
        "assessor_prompt_version",
        "first_date_assessor_prompt_version",
        "some_date_assessor_prompt_version",
    ),
)
def test_legacy_compiler_rejects_unsupported_knob_versions(knob: str) -> None:
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    with pytest.raises(ValueError):
        LegacySplitPromptCompiler(
            bundle=content.prompt_bundle,
            frame=content.prompt_frame,
            chapter_definition=content.definition,
            **{knob: "bogus-version"},
        )


# --- (d) drives the real generation pipeline for a flat r4 persona ---


def test_legacy_compiler_drives_generation_pipeline_for_flat_persona() -> None:
    content = chapter_content("han-seoyun", "FIRST_MEETING_CAFE")
    compiler = compiler_for_bundle_legacy(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )
    dialogue_text = "저는 배우마다 같은 장면이 달라지는 게 재미있더라고요."
    client = StubStructuredAuthorClient(
        [{"schemaVersion": "character-dialogue-v1", "dialogue": dialogue_text}]
    )
    pipeline = ChapterModelPipeline(
        dialogue_client=client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=content.contract,
        assets=content.assets,
        prompt_compiler=compiler,
    )

    generated = pipeline.generate_dialogue(
        persona=_persona(),
        prompt_input=DialoguePromptInput(
            chapter_id="FIRST_MEETING_CAFE",
            scene_key="CAFE_FIRST_MEETING",
            meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
            history=(),
            current_user_message="취미가 뭐예요?",
        ),
    )

    assert generated.dialogue == dialogue_text
    assert generated.repaired is False


# --- source hygiene: eval twin of the serving
# `tests/test_split_prompting.py::test_split_module_source_does_not_hardcode_the_character_name`
# regression (spec §11 완료 기준, Task 8 polish item) ---


def test_legacy_split_compiler_source_does_not_hardcode_the_character_name() -> None:
    """Regression: the legacy (r3/r4) compile branches must read the display name off
    `PersonaSpec`, not a literal — this module was copied byte-for-byte out of serving
    `split.py` (Task 6), which the serving-side twin of this test already guards."""

    source = inspect.getfile(split_compiler_module)
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert "한서윤" not in text
