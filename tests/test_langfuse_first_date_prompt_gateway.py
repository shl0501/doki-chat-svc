from __future__ import annotations

from pathlib import Path

import pytest

from relationship_quest_chat.adapters.observability.langfuse_first_date_prompt import (
    LANGFUSE_FIRST_DATE_PROMPT_NAMES,
    LangfuseFirstDatePromptGateway,
    build_repository_first_date_prompt_definitions,
)
from relationship_quest_chat.adapters.observability.langfuse_split_prompt import (
    SplitPromptKind,
)
from relationship_quest_chat.domain.chapter.contract import first_date_contract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.registry import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.split import (
    FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitPromptCompiler,
)
from tests.test_langfuse_split_prompt_gateway import FakeLangfusePromptClient

PROJECT_ROOT = Path(__file__).parents[1]
CANDIDATE_LABEL = "split-runtime-v1"

_CONTRACT = first_date_contract()
_ASSETS = load_chapter_assets(_CONTRACT.chapter_id)


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "이 극장 처음 와 봐요."),
        ChatMessage(ChatRole.ASSISTANT, "저는 여기 로비 분위기를 좋아해요."),
    )


def _synced_bindings():
    client = FakeLangfusePromptClient()
    gateway = LangfuseFirstDatePromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)
    return gateway.resolve_all(project_root=PROJECT_ROOT, label=CANDIDATE_LABEL)


def test_first_date_definitions_use_first_date_names_and_acquaintance_stage() -> None:
    definitions = build_repository_first_date_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=CANDIDATE_LABEL,
    )

    assert {definition.name for definition in definitions} == set(
        LANGFUSE_FIRST_DATE_PROMPT_NAMES.values()
    )
    for definition in definitions:
        wire = "\n".join(
            message.get("content", "")
            for message in definition.prompt
            if message.get("type") != "placeholder"
        )
        assert "relationship_stage=ACQUAINTANCE" in wire
        assert "meeting_context" not in wire
        assert "[ACTIVITY_CANDIDATES]" in wire


@pytest.mark.parametrize("beat_variant", [None, "WITH_SELECTION", "DEFAULT_PICK"])
def test_first_date_dialogue_binding_round_trips_including_beat_turns(
    beat_variant: str | None,
) -> None:
    bindings = _synced_bindings()
    prompt_input = DialoguePromptInput(
        chapter_id=_CONTRACT.chapter_id,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="이제 시작하나 봐요.",
    )
    todays_activity = (
        _ASSETS.activity_candidates[0] if beat_variant is not None else None
    )
    compiled = SplitPromptCompiler().compile_dialogue(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
        beat_variant=beat_variant,
        todays_activity=todays_activity,
    )

    bindings[SplitPromptKind.DIALOGUE].verify_dialogue(
        prompt_input=prompt_input,
        compiled_prompt=compiled,
    )


def test_first_date_assessment_binding_round_trips() -> None:
    bindings = _synced_bindings()
    prompt_input = AssessmentPromptInput(
        chapter_id=_CONTRACT.chapter_id,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="저는 달빛 도서관이 더 끌려요.",
        character_dialogue="그럼 그걸로 볼까요? 저도 그 작품 좋아해요.",
    )
    compiled = SplitPromptCompiler().compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    bindings[SplitPromptKind.ASSESSOR].verify_assessment(
        prompt_input=prompt_input,
        compiled_prompt=compiled,
    )


def test_first_date_assessor_v2_candidate_binding_round_trips() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseFirstDatePromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="first-date-assessor-v2-candidate",
        assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="first-date-assessor-v2-candidate",
        assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2,
    )
    prompt_input = AssessmentPromptInput(
        chapter_id=_CONTRACT.chapter_id,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="자리는 어디쯤이에요?",
        character_dialogue="무대가 잘 보이는 중앙 쪽이에요.",
    )
    compiled = SplitPromptCompiler(
        first_date_assessor_prompt_version=FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    ).compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    binding = bindings[SplitPromptKind.ASSESSOR]
    assert binding.prompt_version == FIRST_DATE_ASSESSOR_PROMPT_VERSION_V2
    binding.verify_assessment(prompt_input=prompt_input, compiled_prompt=compiled)


def test_first_date_final_binding_round_trips() -> None:
    bindings = _synced_bindings()
    prompt_input = FinalDialoguePromptInput(
        chapter_id=_CONTRACT.chapter_id,
        scene_key=_CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        user_proposal="서윤 씨한테 마음이 가요. 우리 더 자주 봐요.",
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT,
        response_context="서로의 마음이 같다는 것을 분명하고 따뜻하게 받아들인다.",
    )
    compiled = SplitPromptCompiler().compile_final_dialogue(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=_CONTRACT,
        assets=_ASSETS,
    )

    bindings[SplitPromptKind.FINAL_DIALOGUE].verify_final_dialogue(
        prompt_input=prompt_input,
        compiled_prompt=compiled,
    )
