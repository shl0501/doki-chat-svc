"""활성 pointer 챕터의 서빙 wire와 stage별 legacy repair 호환성 probe 해시를 고정한다.

활성 text writer와 ghostwriter는 각 챕터의 현재 콘텐츠를 그대로 사용한다. ``legacyJsonRepair``는
활성 챕터의 과거 버전이 아니라 entry stage별 JSON repair 호환성 probe다. 각 probe는 지정된
bundle과 definition의 결합이 compiler 생성 및 구조화 repair 요청에 여전히 유효한지도 검증한다.
ACQUAINTANCE와 FLIRTING probe에서는 현재 legacy template 구조상 definition이 해시 문자열에 직접
나타나지 않을 수 있지만, 결합 pin의 유효성 검증을 위해 definition을 계속 전달한다.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from relationship_quest_chat.adapters.content.compiled_repository import CompiledContentRepository
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.llm.reply_suggestions import render_reply_suggestion_request
from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
from relationship_quest_chat.application.chapter_generation import (
    ChapterModelPipeline,
    R5SplitGenerationContext,
)
from relationship_quest_chat.application.pipeline import DEFAULT_USER_PROFILE_DISPLAY_NAME
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.domain.content.resolvers import (
    ResolvedChapterContent,
    list_quests,
    resolve_chapter_definition,
    resolve_persona_v5,
    resolve_prompt_frame,
    resolve_quest_chapter,
    resolve_relationship_profile,
    resolve_split_prompt_bundle,
)
from relationship_quest_chat.domain.prompting.hashing import hash_messages
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
    FinalDialoguePromptInput,
    SplitPromptCompiler,
    compiler_for_bundle,
)
from relationship_quest_chat.domain.quest.models import QuestSpec
from relationship_quest_chat.domain.relationship.models import Stage
from relationship_quest_chat.ports.author import StructuredAuthorRequest, TextAuthorRequest
from relationship_quest_chat.ports.reply_suggestion_repository import ReplySuggestionSource
from tests.support.archives import make_pass_archive
from tests.support.legacy_personas import last_v5_persona
from tests.support.legacy_profiles import last_v2_profile
from tests.support.paths import REPO_ROOT

ROOT = REPO_ROOT
DATA = ROOT / "data"
FIXTURE_PATH = ROOT / "tests" / "fixtures" / "prompt_hashes" / "served-wire.json"
_SOURCE = FileContentSource(DATA)

_USER_MESSAGE = "오늘 만나서 반가워요."
_CHARACTER_DIALOGUE = "저도 반가워요."
_PROPOSALS = {
    "USER_PROPOSE_ACTIVITY": "다음에 시간 괜찮으시면 같이 한번 만나요.",
    "USER_CONFIRM_MUTUAL_INTEREST": "저도 같은 마음이에요. 앞으로도 계속 만나고 싶어요.",
    "USER_CONFESS": "좋아하는 마음이 점점 커졌어요. 우리 사귀면 좋겠어요.",
}
# 활성 챕터는 전부 신규 revision이라 대응되는 과거 legacy JSON bundle이 존재하지 않는다.
# 따라서 이 probe는 "이 챕터의 옛 버전"을 흉내내는 것이 아니라, entry stage별로 남아 있는
# legacy JSON 계약이 여전히 repair 경로를 태우는지 확인하는 호환성 probe다.
_LEGACY_JSON_PROBE_BY_ENTRY_STAGE = {
    Stage.STRANGER: ("first-meeting-generic-r5-v7", "first-meeting-cafe-han-musical-v6"),
    Stage.ACQUAINTANCE: ("first-date-musical-r5-v6", "first-date-musical-v6"),
    Stage.FLIRTING: ("some-date-yajang-r5-v6", "some-date-yajang-v6"),
}


def served_chapters(*, locale: str = "ko") -> tuple[tuple[UUID, UUID], ...]:
    pairs: list[tuple[UUID, UUID]] = []
    for quest in list_quests(_SOURCE, locale=locale):
        assert quest.character_uid is not None
        for binding in quest.chapters:
            if binding.chapter_revision is not None and binding.chapter_uid is not None:
                pairs.append((quest.character_uid, binding.chapter_uid))
    return tuple(sorted(pairs, key=lambda pair: (str(pair[0]), str(pair[1]))))




def _build_compiler(content: ResolvedChapterContent) -> SplitPromptCompiler:
    return compiler_for_bundle(
        content.prompt_bundle, content.prompt_frame, chapter_definition=content.definition
    )


def _prior_chapter_transcripts(
    quest: QuestSpec, required_predecessors: tuple[UUID, ...]
) -> tuple[ChapterDialogueArchive, ...]:
    """실제 다음 챕터가 받는 carryover와 같은 모양 — 각 선행 챕터를 그 챕터의
    `target_stage`로 PASS 완주한 것으로 합성한다(carryover 서빙 경로 —
    docs/agents/current-state.md).
    `NO_CARRYOVER_EVALUATION_POLICY`로 건너뛰면 PAST_CHAPTER_START/END 렌더링 경로가
    스냅샷에서 통째로 빠지므로 실제 서빙 경로를 그대로 탄다.
    """

    archives: list[ChapterDialogueArchive] = []
    for predecessor_chapter_uid in required_predecessors:
        predecessor_content = resolve_quest_chapter(_SOURCE, quest, predecessor_chapter_uid)
        target_stage = predecessor_content.contract.target_stage
        if target_stage is None:
            raise ValueError(f"predecessor chapter has no target stage: {predecessor_chapter_uid}")
        archives.append(make_pass_archive(predecessor_chapter_uid, target_stage))
    return tuple(archives)


def _dialogue_reply(profile: ChapterRelationshipProfileSpec) -> str:
    """활성 text writer의 stub 응답 — 프로필 speechLevel 검증을 통과해야 한다."""

    if profile.speech_level.canonical.value == "CASUAL":
        return "어, 나도 반가워."
    return "반가워요, 잘 부탁드려요."


def _assert_single_active_text_request(
    *,
    compiler: SplitPromptCompiler,
    content: ResolvedChapterContent,
    persona: PersonaSpecV5,
    profile: ChapterRelationshipProfileSpec,
    contract: ChapterContract,
    common: dict[str, object],
    dialogue_reply: str,
    prior_chapter_transcripts: tuple[ChapterDialogueArchive, ...],
    required_predecessors: tuple[UUID, ...],
    chapter_uid: UUID,
    user_final_client: StubStructuredAuthorClient | None = None,
) -> tuple[ChapterModelPipeline, int]:
    """활성 text writer가 실제로 보내는 요청 수를 고정한다 — repair 없이 정확히 1회.

    조립한 pipeline을 함께 돌려주는 이유는 CHAPTER 경로가 같은 pipeline으로
    ghostwriter(`generate_user_final_message`)까지 이어 타기 때문이다.
    """

    dialogue_client = StubStructuredAuthorClient([{"dialogue": dialogue_reply}])
    pipeline = ChapterModelPipeline(
        dialogue_client=dialogue_client,
        assessor_client=StubStructuredAuthorClient([]),
        final_dialogue_client=StubStructuredAuthorClient([]),
        user_final_client=user_final_client,
        contract=contract,
        assets=content.assets,
        r5_context=R5SplitGenerationContext(
            persona=persona,
            relationship_profile=profile,
            required_predecessors=required_predecessors,
            chapter_uid=chapter_uid,
        ),
        prompt_compiler=compiler,
    )
    generated = pipeline.generate_dialogue(
        persona=persona,
        prompt_input=DialoguePromptInput(
            **common,
            history=(),
            current_user_message=_USER_MESSAGE,
            user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
            prior_chapter_transcripts=prior_chapter_transcripts,
        ),
    )
    requests = tuple(dialogue_client.requests)
    assert generated.repaired is False
    assert len(requests) == 1
    assert isinstance(requests[0], TextAuthorRequest)
    return pipeline, len(requests)


@lru_cache(maxsize=1)
def _recommendation_content() -> CompiledContentRepository:
    return CompiledContentRepository(
        AggregateCompiler(DATA).compile(
            load_data_tree(DATA), GenerationModelConfigSelection.defaults()
        )
    )


def recommendation_wire(character_uid: UUID, chapter_uid: UUID, *, locale: str = "ko"):
    if locale != "ko":
        return None
    content = _recommendation_content().run_content(
        character_uid=character_uid, chapter_uid=chapter_uid, locale="ko"
    )
    if content.chapter.prompt_bundle.reply_suggestions is None:
        return None
    return render_reply_suggestion_request(
        ReplySuggestionSource(
            content=content,
            locale="ko",
            character_reply=_CHARACTER_DIALOGUE,
            user_message=None,
        ),
        0,
    )


def served_wire_hashes(
    character_uid: UUID, chapter_uid: UUID, *, locale: str = "ko"
) -> dict[str, str | int | None]:
    recommendation = recommendation_wire(character_uid, chapter_uid, locale=locale)
    recommendation_hash = (
        hash_messages(recommendation.request.messages) if recommendation is not None else None
    )
    quest = next(
        item for item in list_quests(_SOURCE, locale=locale)
        if item.character_uid == character_uid
    )
    content = resolve_quest_chapter(_SOURCE, quest, chapter_uid)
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
        chapter_key=contract.chapter_key, scene_key=contract.scene_key, meeting_context=meeting
    )
    predecessor_uids = quest.predecessors(chapter_uid)
    prior_chapter_transcripts = _prior_chapter_transcripts(quest, predecessor_uids)
    required_predecessors = predecessor_uids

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
        chapter_uid=chapter_uid,
    )
    if content.prompt_bundle.assessment is None:
        # FREE_CHAT 챕터에는 assessor·final writer·ghostwriter 역할이 없고, legacy JSON
        # repair probe는 entry stage별 CHAPTER 계약이라 대응물이 없다. wire의 정체성은
        # dialogue 하나뿐이므로 나머지 필드는 `None`으로 고정한다.
        _, free_chat_request_count = _assert_single_active_text_request(
            compiler=compiler,
            content=content,
            persona=persona,
            profile=profile,
            contract=contract,
            common=common,
            dialogue_reply=_dialogue_reply(profile),
            prior_chapter_transcripts=prior_chapter_transcripts,
            required_predecessors=required_predecessors,
            chapter_uid=chapter_uid,
        )
        return {
            "activeTextDialogueRequestCount": free_chat_request_count,
            "activeTextRepairRequestCount": free_chat_request_count - 1,
            "dialogue": dialogue.prompt_hash,
            "replySuggestions": recommendation_hash,
            "assessment": None,
            "final": None,
            "legacyJsonRepair": None,
            "userFinalMessage": None,
        }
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

    # 활성 text writer, legacy JSON repair, ghostwriter가 실제로 보내는 요청을 각각
    # stub에서 캡처한다. 활성 text 경로는 한 번만 요청하고 repair를 보내면 안 된다.
    # legacy repair 성공 응답은 프로필 speechLevel 검증을 통과해야 하므로 레벨에 맞춘다.
    repair_reply = _dialogue_reply(profile)
    assert dialogue.response_schema is None
    user_final_client = StubStructuredAuthorClient(
        [{"schemaVersion": "user-final-message-v1", "message": "다음에 같이 봐요."}]
    )
    pipeline, active_text_request_count = _assert_single_active_text_request(
        compiler=compiler,
        content=content,
        persona=persona,
        profile=profile,
        contract=contract,
        common=common,
        dialogue_reply=repair_reply,
        prior_chapter_transcripts=prior_chapter_transcripts,
        required_predecessors=required_predecessors,
        chapter_uid=chapter_uid,
        user_final_client=user_final_client,
    )

    legacy_repair_hash = None
    if locale == "ko":
        legacy_bundle_revision, legacy_definition_revision = _LEGACY_JSON_PROBE_BY_ENTRY_STAGE[
            contract.entry_stage
        ]
        legacy_bundle = resolve_split_prompt_bundle(_SOURCE, legacy_bundle_revision)
        legacy_definition = resolve_chapter_definition(_SOURCE, legacy_definition_revision)
        legacy_frame = resolve_prompt_frame(_SOURCE, legacy_bundle.effective_frame_revision)
        legacy_compiler = compiler_for_bundle(
            legacy_bundle,
            legacy_frame,
            chapter_definition=legacy_definition,
        )
        legacy_client = StubStructuredAuthorClient(
            [
                {"schemaVersion": "character-dialogue-v1"},
                {"schemaVersion": "character-dialogue-v1", "dialogue": repair_reply},
            ]
        )
        # 옛 frame은 v5 persona 섹션만 렌더하므로 v6 챕터는 마지막 v5와 짝짓는다.
        legacy_persona = last_v5_persona(persona)
        legacy_pipeline = ChapterModelPipeline(
            dialogue_client=legacy_client,
            assessor_client=StubStructuredAuthorClient([]),
            final_dialogue_client=StubStructuredAuthorClient([]),
            contract=contract,
            assets=content.assets,
            r5_context=R5SplitGenerationContext(
                persona=legacy_persona,
                # 옛 JSON 수리 경로는 고정 한도를 렌더하는 옛 frame이라 v2 관계 설정과 짝짓는다.
                relationship_profile=last_v2_profile(profile),
                required_predecessors=required_predecessors,
            ),
            prompt_compiler=legacy_compiler,
        )
        legacy_generated = legacy_pipeline.generate_dialogue(
            persona=legacy_persona,
            prompt_input=DialoguePromptInput(
                chapter_key=contract.chapter_key,
                scene_key=contract.scene_key,
                meeting_context=None,
                history=(),
                current_user_message=_USER_MESSAGE,
                user_display_name=DEFAULT_USER_PROFILE_DISPLAY_NAME,
                prior_chapter_transcripts=prior_chapter_transcripts,
            ),
        )
        legacy_requests = tuple(legacy_client.requests)
        assert legacy_generated.repaired is True
        assert len(legacy_requests) == 2
        assert all(isinstance(request, StructuredAuthorRequest) for request in legacy_requests)
        legacy_repair_messages = legacy_requests[1].messages

        legacy_repair_hash = hash_messages(tuple(legacy_repair_messages))

    pipeline.generate_user_final_message(
        history=(ChatMessage(ChatRole.USER, _USER_MESSAGE),),
        terminal_action=contract.terminal_action,
        character_display_name=persona.display_name,
        activity_display_name=(content.activity.display_name if content.activity else None),
    )
    ghost_messages = user_final_client.requests[-1].messages

    return {
        "activeTextDialogueRequestCount": active_text_request_count,
        "activeTextRepairRequestCount": active_text_request_count - 1,
        "dialogue": dialogue.prompt_hash,
        "replySuggestions": recommendation_hash,
        "assessment": assessment.prompt_hash,
        "final": final.prompt_hash,
        "legacyJsonRepair": legacy_repair_hash,
        "userFinalMessage": hash_messages(tuple(ghost_messages)),
    }


def served_locale_chapters() -> tuple[tuple[str, UUID, UUID], ...]:
    return tuple(
        (locale, character_uid, chapter_uid)
        for locale in load_data_tree(DATA).locales
        for character_uid, chapter_uid in served_chapters(locale=locale)
    )


def wire_key(character_uid: UUID, chapter_uid: UUID, *, locale: str = "ko") -> str:
    base = f"{character_uid}/{chapter_uid}"
    return base if locale == "ko" else f"{base}/{locale}"


def snapshot() -> dict[str, dict[str, str | int | None]]:
    return {
        wire_key(character_uid, chapter_uid, locale=locale): served_wire_hashes(
            character_uid, chapter_uid, locale=locale
        )
        for locale, character_uid, chapter_uid in served_locale_chapters()
    }


def write_fixture(path: Path = FIXTURE_PATH) -> None:
    lines = ["{"]
    items = sorted(snapshot().items())
    for index, (key, hashes) in enumerate(items):
        comma = "," if index < len(items) - 1 else ""
        lines.append(f'  "{key}": {json.dumps(hashes, ensure_ascii=False, sort_keys=True)}{comma}')
    lines.append("}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
