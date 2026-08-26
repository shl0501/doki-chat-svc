"""pointer-현행 챕터의 서빙 wire 해시 (스냅샷 fixture와 freeze 스크립트가 공유).

입력은 전부 고정이다 — 이 모듈이 바뀌면 fixture 의미가 바뀌므로, 컴파일러 생성 방식 외에는
손대지 않는다.
"""

from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.application.pipeline import DEFAULT_USER_PROFILE_DISPLAY_NAME
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    quest_for_character,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.quest.models import QuestSpec
from tests.support.archives import make_pass_archive

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "prompt_hashes" / "served-wire.json"
_SOURCE = FileContentSource(DATA)

_USER_MESSAGE = "오늘 만나서 반가워요."
_CHARACTER_DIALOGUE = "저도 반가워요."
_PROPOSALS = {
    "USER_PROPOSE_ACTIVITY": "다음에 같이 뮤지컬 보러 가실래요?",
    "USER_CONFIRM_MUTUAL_INTEREST": "저도 서윤 씨가 좋아졌어요. 앞으로도 계속 만나고 싶어요.",
    "USER_CONFESS": "저는 서윤 씨를 좋아해요. 우리 사귈래요?",
}


def served_chapters() -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for quest in list_quests(_SOURCE):
        for binding in quest.chapters:
            if binding.chapter_revision is not None:
                pairs.append((quest.character_id, binding.chapter_id))
    return tuple(sorted(pairs))


def _build_compiler(content):
    return compiler_for_bundle(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )


def _prior_chapter_transcripts(
    quest: QuestSpec, required_predecessors: tuple[str, ...]
) -> tuple[ChapterDialogueArchive, ...]:
    """실제 다음 챕터가 받는 carryover와 같은 모양 — 각 선행 챕터를 그 챕터의
    `target_stage`로 PASS 완주한 것으로 합성한다(§CLAUDE.md 1.13 carryover 서빙 경로).
    `NO_CARRYOVER_EVALUATION_POLICY`로 건너뛰면 PAST_CHAPTER_START/END 렌더링 경로가
    스냅샷에서 통째로 빠지므로 실제 서빙 경로를 그대로 탄다.
    """

    archives: list[ChapterDialogueArchive] = []
    for predecessor_chapter_id in required_predecessors:
        predecessor_content = resolve_quest_chapter(_SOURCE, quest, predecessor_chapter_id)
        target_stage = predecessor_content.contract.target_stage
        if target_stage is None:
            raise ValueError(f"predecessor chapter has no target stage: {predecessor_chapter_id}")
        archives.append(make_pass_archive(predecessor_chapter_id, target_stage))
    return tuple(archives)


def served_wire_hashes(character_id: str, chapter_id: str) -> dict[str, str]:
    quest = quest_for_character(_SOURCE, character_id)
    content = resolve_quest_chapter(_SOURCE, quest, chapter_id)
    persona = resolve_persona_v5(_SOURCE, quest.persona_revision)
    profile = resolve_relationship_profile(_SOURCE, content.binding.profile_revision)
    contract = content.contract
    meeting = (
        MeetingContext.ARRANGED_INTRODUCTION
        if contract.dialogue_policy_id == "first-meeting-v1"
        else None
    )
    compiler = _build_compiler(content)
    common = dict(
        chapter_id=contract.chapter_id, scene_key=contract.scene_key, meeting_context=meeting
    )
    required_predecessors = quest.predecessors(chapter_id)
    prior_chapter_transcripts = _prior_chapter_transcripts(quest, required_predecessors)

    dialogue = compiler.compile_dialogue(
        persona=persona,
        relationship_profile=profile,
        prompt_input=DialoguePromptInput(
            **common,
            history=(),
            current_user_message=_USER_MESSAGE,
            user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
            prior_chapter_transcripts=prior_chapter_transcripts,
        ),
        contract=contract,
        assets=content.assets,
        required_predecessors=required_predecessors,
    )
    assessment = compiler.compile_assessment(
        persona=persona,
        relationship_profile=profile,
        prompt_input=AssessmentPromptInput(
            **common,
            history=(),
            current_user_message=_USER_MESSAGE,
            character_dialogue=_CHARACTER_DIALOGUE,
            prior_chapter_transcripts=prior_chapter_transcripts,
        ),
        contract=contract,
        assets=content.assets,
        required_predecessors=required_predecessors,
    )
    # `gate.pass_act` is already an `ObjectiveAct` (see `GateDefinition.pass_act`), so no
    # value-to-enum wrapping is needed here.
    pass_act = content.definition.gate.pass_act
    final = compiler.compile_final_dialogue(
        persona=persona,
        relationship_profile=profile,
        prompt_input=FinalDialoguePromptInput(
            **common,
            history=(),
            user_proposal=_PROPOSALS[contract.terminal_action.value],
            outcome=ChapterOutcome.PASS,
            required_character_act=pass_act,
            response_context=content.prompt_bundle.final_dialogue.response_context_for(
                pass_act.value
            ),
            user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
            prior_chapter_transcripts=prior_chapter_transcripts,
        ),
        contract=contract,
        assets=content.assets,
        required_predecessors=required_predecessors,
    )

    # repair·ghostwriter는 파이프라인이 실제로 보내는 요청을 stub으로 캡처한다 —
    # 프롬프트 조립이 application에 있든 컴파일러에 있든 같은 방식으로 잡힌다.
    # repair 성공 응답은 프로필 speechLevel 검증을 통과해야 하므로 레벨에 맞춰 고른다.
    # 해시는 요청(프롬프트) 기준이라 이 응답 문구는 fixture 의미에 들어가지 않는다.
    repair_reply = (
        "어, 나도 반가워."
        if profile.speech_level.value == "CASUAL_KOREAN"
        else "반가워요, 잘 부탁드려요."
    )
    is_text = dialogue.response_schema is None
    if is_text:
        queued_dialogue = [
            {"dialogue": repair_reply},
            {"schemaVersion": "user-final-message-v1", "message": "다음에 같이 봐요."},
        ]
    else:
        queued_dialogue = [
            {"schemaVersion": "character-dialogue-v1"},  # dialogue 누락 → 1회 repair
            {"schemaVersion": "character-dialogue-v1", "dialogue": repair_reply},
            {"schemaVersion": "user-final-message-v1", "message": "다음에 같이 봐요."},
        ]
    dialogue_client = StubStructuredAuthorClient(queued_dialogue)
    pipeline = ChapterModelPipeline(
        dialogue_client=dialogue_client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        contract=contract,
        assets=content.assets,
        r5_context=R5SplitGenerationContext(
            persona=persona,
            relationship_profile=profile,
            prior_chapter_transcripts=prior_chapter_transcripts,
            required_predecessors=required_predecessors,
        ),
        prompt_compiler=compiler,
    )
    pipeline.generate_dialogue(
        persona=persona,
        prompt_input=DialoguePromptInput(
            **common,
            history=(),
            current_user_message=_USER_MESSAGE,
            user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
            prior_chapter_transcripts=prior_chapter_transcripts,
        ),
    )
    if is_text:
        repair_messages = compiler.repair_messages(
            base_messages=dialogue.messages,
            invalid_payload={"schemaVersion": "character-dialogue-v1"},
            validation_details=(("DIALOGUE_REQUIRED", "$.dialogue", "missing"),),
        )
    else:
        repair_messages = dialogue_client.requests[1].messages
    pipeline.generate_user_final_message(
        history=(ChatMessage(ChatRole.USER, _USER_MESSAGE),),
        terminal_action=contract.terminal_action,
        character_display_name=persona.display_name,
        activity_display_name=(content.activity.display_name if content.activity else None),
    )
    ghost_messages = dialogue_client.requests[-1].messages

    return {
        "dialogue": dialogue.prompt_hash,
        "assessment": assessment.prompt_hash,
        "final": final.prompt_hash,
        "repair": hash_messages(tuple(repair_messages)),
        "userFinalMessage": hash_messages(tuple(ghost_messages)),
    }


def snapshot() -> dict[str, dict[str, str]]:
    return {
        f"{character_id}/{chapter_id}": served_wire_hashes(character_id, chapter_id)
        for character_id, chapter_id in served_chapters()
    }


def write_fixture(path: Path = FIXTURE_PATH) -> None:
    lines = ["{"]
    items = sorted(snapshot().items())
    for index, (key, hashes) in enumerate(items):
        comma = "," if index < len(items) - 1 else ""
        lines.append(f'  "{key}": {json.dumps(hashes, ensure_ascii=False, sort_keys=True)}{comma}')
    lines.append("}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
