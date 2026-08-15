from __future__ import annotations

import re
from pathlib import Path

from relationship_quest_chat.adapters.observability.langfuse_split_prompt import (
    LANGFUSE_SPLIT_PROMPT_NAMES,
    LangfuseSplitPromptGateway,
    SplitPromptKind,
    build_repository_split_prompt_definitions,
)
from relationship_quest_chat.domain.chapter.contract import first_meeting_contract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.registry import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.split import (
    ASSESSOR_PROMPT_VERSION_V3,
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
)
from tests.content_contracts import split_compiler

PROJECT_ROOT = Path(__file__).parents[1]
CANDIDATE_LABEL = "split-runtime-v1"


class NotFoundError(Exception):
    pass


class FakeChatPrompt:
    def __init__(self, **kwargs) -> None:
        self.name = kwargs["name"]
        self.version = kwargs.get("version", 1)
        self.prompt = kwargs["prompt"]
        self.labels = kwargs["labels"]
        self.config = kwargs["config"]

    def compile(self, **kwargs):
        result = []
        for message in self.prompt:
            if message.get("type") == "placeholder":
                result.extend(kwargs[message["name"]])
                continue
            content = re.sub(
                r"{{(\w+)}}",
                lambda match: str(kwargs[match.group(1)]),
                message["content"],
            )
            result.append({"role": message["role"], "content": content})
        return result


class FakeLangfusePromptClient:
    def __init__(self) -> None:
        self.by_name_and_label = {}
        self.create_calls = []
        self.flush_count = 0

    def get_prompt(self, name, **kwargs):
        key = (name, kwargs.get("label", "production"))
        try:
            return self.by_name_and_label[key]
        except KeyError as error:
            raise NotFoundError from error

    def create_prompt(self, **kwargs):
        self.create_calls.append(kwargs)
        prompt = FakeChatPrompt(version=len(self.create_calls), **kwargs)
        for label in kwargs["labels"]:
            self.by_name_and_label[(kwargs["name"], label)] = prompt
        return prompt

    def flush(self) -> None:
        self.flush_count += 1


def _persona():
    return LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r4"
    )


def _history() -> tuple[ChatMessage, ...]:
    return (
        ChatMessage(ChatRole.USER, "표지 디자인은 어떤 식으로 시작하세요?"),
        ChatMessage(ChatRole.ASSISTANT, "먼저 오래 남는 문장을 찾아봐요."),
    )


def test_split_definitions_are_three_candidate_chat_prompts_with_role_efforts() -> None:
    definitions = build_repository_split_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label=CANDIDATE_LABEL,
    )

    assert {definition.kind for definition in definitions} == set(SplitPromptKind)
    assert {definition.name for definition in definitions} == set(
        LANGFUSE_SPLIT_PROMPT_NAMES.values()
    )
    assert all(definition.labels == (CANDIDATE_LABEL,) for definition in definitions)
    assert {
        definition.kind: definition.config["reasoningEffort"]
        for definition in definitions
    } == {
        SplitPromptKind.DIALOGUE: "minimal",
        SplitPromptKind.ASSESSOR: "low",
        SplitPromptKind.FINAL_DIALOGUE: "minimal",
    }
    assert all(
        {"type": "placeholder", "name": "history"} in definition.prompt
        for definition in definitions
    )


def test_split_sync_is_idempotent_and_all_remote_compilations_match_local_wire() -> None:
    client = FakeLangfusePromptClient()
    gateway = LangfuseSplitPromptGateway(client)

    created = gateway.sync_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
    )
    unchanged = gateway.sync_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label=CANDIDATE_LABEL,
    )
    compiler = split_compiler()
    dialogue_input = DialoguePromptInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=_history(),
        current_user_message="공연도 자주 보세요?",
    )
    assessment_input = AssessmentPromptInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=_history(),
        current_user_message="왜 좋아하는지 궁금해요.",
        character_dialogue="배우마다 같은 장면을 다르게 해석하는 게 좋아요.",
    )
    final_input = FinalDialoguePromptInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=_history(),
        user_proposal="다음에 같이 뮤지컬 보러 가실래요?",
        outcome=ChapterOutcome.PASS,
        required_character_act=ObjectiveAct.ACCEPT_WITH_CONDITION,
        response_context="관람 의사는 받아들이고 작품과 일정 선택은 열어 둔다.",
    )

    bindings[SplitPromptKind.DIALOGUE].verify_dialogue(
        prompt_input=dialogue_input,
        compiled_prompt=compiler.compile_dialogue(
            persona=_persona(),
            prompt_input=dialogue_input,
            contract=first_meeting_contract(),
        ),
    )
    bindings[SplitPromptKind.ASSESSOR].verify_assessment(
        prompt_input=assessment_input,
        compiled_prompt=compiler.compile_assessment(
            persona=_persona(),
            prompt_input=assessment_input,
            contract=first_meeting_contract(),
        ),
    )
    bindings[SplitPromptKind.FINAL_DIALOGUE].verify_final_dialogue(
        prompt_input=final_input,
        compiled_prompt=compiler.compile_final_dialogue(
            persona=_persona(),
            prompt_input=final_input,
            contract=first_meeting_contract(),
        ),
    )

    assert [result.status for result in created] == ["CREATED"] * 3
    assert [result.status for result in unchanged] == ["UNCHANGED"] * 3
    assert len(client.create_calls) == 3
    assert client.flush_count == 2


def test_split_assessor_v3_candidate_binding_round_trips() -> None:
    """v3 (assessor-v3-reason-axis-rebalance) must byte-match the local compiler.

    Guards the known trap: the mirror's assessor system message swaps to
    `_assessor_contract_v3()`, but the near-output turn text also has to receive
    `rules=RelationshipRuleSet.v2()` — a mirror that forgets `rules=` renders the
    bootstrap() matrix at the end while the local compiler renders v2(), so this
    round trip would fail on the last message alone even though the header prose
    already contains the new vocabulary.
    """

    definitions = build_repository_split_prompt_definitions(
        project_root=PROJECT_ROOT,
        primary_label="split-assessor-v3-candidate",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3,
    )
    assessor_definition = next(
        definition for definition in definitions if definition.kind is SplitPromptKind.ASSESSOR
    )
    assessor_text = "\n".join(
        message.get("content", "") for message in assessor_definition.prompt
    )
    assert "FLIRTATIOUS_TENSION" in assessor_text

    client = FakeLangfusePromptClient()
    gateway = LangfuseSplitPromptGateway(client)
    gateway.sync_all(
        project_root=PROJECT_ROOT,
        label="split-assessor-v3-candidate",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3,
    )
    bindings = gateway.resolve_all(
        project_root=PROJECT_ROOT,
        label="split-assessor-v3-candidate",
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3,
    )
    prompt_input = AssessmentPromptInput(
        chapter_id="FIRST_MEETING_CAFE",
        scene_key="CAFE_FIRST_MEETING",
        meeting_context=MeetingContext.ARRANGED_INTRODUCTION,
        history=_history(),
        current_user_message="그렇게 보니까 갑자기 심장이 두근거리네요.",
        character_dialogue="그런 말을 들으니 저도 조금 두근거려요.",
    )
    compiled = split_compiler(
        assessor_prompt_version=ASSESSOR_PROMPT_VERSION_V3
    ).compile_assessment(
        persona=_persona(),
        prompt_input=prompt_input,
        contract=first_meeting_contract(),
    )

    # Discriminating for the rules= threading trap: the near-output matrix (last
    # message), not just the static contract prose, must carry the rebalanced set.
    assert "[REASON_AXIS_MATRIX]" in compiled.messages[-1].content
    assert "FLIRTATIOUS_TENSION" in compiled.messages[-1].content

    binding = bindings[SplitPromptKind.ASSESSOR]
    assert binding.prompt_version == ASSESSOR_PROMPT_VERSION_V3
    binding.verify_assessment(prompt_input=prompt_input, compiled_prompt=compiled)
