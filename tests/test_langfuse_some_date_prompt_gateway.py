from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.observability.langfuse_some_date_prompt import (
    LANGFUSE_SOME_DATE_PROMPT_NAMES,
    LangfuseSomeDatePromptGateway,
    build_repository_some_date_prompt_definitions,
)
from relationship_quest_chat.adapters.observability.langfuse_split_prompt import (
    LangfuseSplitPromptError,
    SplitPromptKind,
)
from relationship_quest_chat.application.split_runtime import (
    SPLIT_RUNTIME_CONTRACT_VERSION,
)
from relationship_quest_chat.domain.chapter.contract import some_date_contract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome
from relationship_quest_chat.domain.chapter.template_assets import load_chapter_assets
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.registry import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitPromptCompiler,
)
from tests.test_langfuse_split_prompt_gateway import FakeLangfusePromptClient

PROJECT_ROOT = Path(__file__).parents[1]
BASELINE_LABEL = "persona-r5-evaluation-baseline"
CONTRACT = some_date_contract()
ASSETS = load_chapter_assets(CONTRACT.chapter_id)


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve("han-seoyun-musical-r4")


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "오늘 야장 분위기 좋네요."),
        ChatMessage(ChatRole.ASSISTANT, "밤공기가 선선해서 저도 좋아요."),
    )


def test_some_date_definitions_are_exact_legacy_ch3_mirror() -> None:
    definitions = build_repository_some_date_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=BASELINE_LABEL,
    )

    assert tuple(definition.kind for definition in definitions) == tuple(SplitPromptKind)
    assert {definition.name for definition in definitions} == set(
        LANGFUSE_SOME_DATE_PROMPT_NAMES.values()
    )
    assert tuple(definition.template_digest for definition in definitions) == (
        "0c64538fe976e9751d9873abf7422f45f81339196d08f78ce03432eca7825f28",
        "657e7f36c31b5219aa54e427b7527bbdaed2002aed814e24aa57d2094df19c4b",
        "4f7a30718e2b784d881dd0abe8754d8f06bbd5d9d8760da410d53d752c1a440c",
    )
    assert all(
        definition.config["transcriptPolicyVersion"] == "legacy-relationship-canon-v1"
        and definition.config["runtimeContractVersion"] == SPLIT_RUNTIME_CONTRACT_VERSION
        and "relationshipProfileRevision" not in definition.config
        for definition in definitions
    )


def test_some_date_fake_sync_is_idempotent_and_all_roles_match_local_wire() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseSomeDatePromptGateway(client)
    created = gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    unchanged = gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    bindings = gateway.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    compiler = SplitPromptCompiler()
    common = {
        "chapter_id": CONTRACT.chapter_id,
        "scene_key": CONTRACT.scene_key,
        "meeting_context": None,
        "history": _history(),
    }
    dialogue_input = DialoguePromptInput(
        current_user_message="마감 끝난 날에는 보통 어떻게 쉬어요?",
        **common,
    )
    assessment_input = AssessmentPromptInput(
        current_user_message="힘든 이야기를 해 줘서 고마워요.",
        character_dialogue="오늘은 이상하게 솔직하게 말하고 싶었어요.",
        **common,
    )
    final_input = FinalDialoguePromptInput(
        user_proposal="서윤 씨, 좋아해요. 저랑 사귀어 주세요.",
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT,
        response_context="고백을 따뜻하고 분명하게 받아들인다.",
        **common,
    )

    bindings[SplitPromptKind.DIALOGUE].verify_dialogue(
        prompt_input=dialogue_input,
        compiled_prompt=compiler.compile_dialogue(
            persona=_persona(),
            prompt_input=dialogue_input,
            contract=CONTRACT,
            assets=ASSETS,
        ),
    )
    bindings[SplitPromptKind.ASSESSOR].verify_assessment(
        prompt_input=assessment_input,
        compiled_prompt=compiler.compile_assessment(
            persona=_persona(),
            prompt_input=assessment_input,
            contract=CONTRACT,
            assets=ASSETS,
        ),
    )
    bindings[SplitPromptKind.FINAL_DIALOGUE].verify_final_dialogue(
        prompt_input=final_input,
        compiled_prompt=compiler.compile_final_dialogue(
            persona=_persona(),
            prompt_input=final_input,
            contract=CONTRACT,
            assets=ASSETS,
        ),
    )

    assert [result.status for result in created] == ["CREATED"] * 3
    assert [result.status for result in unchanged] == ["UNCHANGED"] * 3
    assert len(client.create_calls) == 3


def test_some_date_remote_template_or_config_drift_is_rejected() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseSomeDatePromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    remote = client.by_name_and_label[
        (LANGFUSE_SOME_DATE_PROMPT_NAMES[SplitPromptKind.DIALOGUE], BASELINE_LABEL)
    ]
    remote.config = {**remote.config, "templateDigest": "0" * 64}

    with pytest.raises(LangfuseSplitPromptError, match="differs"):
        gateway.resolve_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)


def test_some_date_binding_rejects_compiled_hash_or_schema_drift() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseSomeDatePromptGateway(client)
    gateway.sync_all(project_root=PROJECT_ROOT, label=BASELINE_LABEL)
    binding = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label=BASELINE_LABEL,
    )[SplitPromptKind.DIALOGUE]
    prompt_input = DialoguePromptInput(
        chapter_id=CONTRACT.chapter_id,
        scene_key=CONTRACT.scene_key,
        meeting_context=None,
        history=_history(),
        current_user_message="마감 끝난 날에는 보통 어떻게 쉬어요?",
    )
    compiled = SplitPromptCompiler().compile_dialogue(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=CONTRACT,
        assets=ASSETS,
    )

    for drifted in (
        replace(compiled, prompt_hash="0" * 64),
        replace(compiled, response_schema_version="wrong-schema-v0"),
    ):
        with pytest.raises(LangfuseSplitPromptError, match="differs"):
            binding.verify_dialogue(
                prompt_input=prompt_input,
                compiled_prompt=drifted,
            )
