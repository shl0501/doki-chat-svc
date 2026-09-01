from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.mutual_interest_router import (
    MUTUAL_INTEREST_ROUTER_VERSION_V2,
    MutualInterestConfirmRouter,
)
from relationship_quest_chat.domain.chapter.proposal_router import (
    ACTIVITY_INVITATION_ROUTER_VERSION,
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.chapter.transcript import (
    NO_CARRYOVER_EVALUATION_POLICY,
)
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_chapter_definition,
    resolve_persona_v5,
    resolve_quest_chapter,
    resolve_relationship_profile,
)
from relationship_quest_chat.domain.prompting.split import (
    DialoguePromptInput,
    SplitPromptCompiler,
)
from relationship_quest_chat.domain.topic.models import TopicEventKind
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    ARCHIVED_QUEST_REVISIONS,
    archived_chapter_content,
    archived_quest_spec,
    chapter_content,
)

DATA = Path(__file__).parents[1] / "data"


class _UnusedRoleClients:
    def clients_for(self, _bundle):
        raise AssertionError("pipeline.make must reject missing pins before clients")


def test_pipeline_requires_a_prompt_compiler() -> None:
    from relationship_quest_chat.adapters.llm.stub import StubStructuredAuthorClient
    from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline

    content = chapter_content(ACTIVE_CHARACTER_UID, ACTIVE_CH1_UID)
    with pytest.raises(ValueError, match="prompt compiler"):
        ChapterModelPipeline(
            dialogue_client=StubStructuredAuthorClient([]),
            assessor_client=StubStructuredAuthorClient([]),
            final_dialogue_client=StubStructuredAuthorClient([]),
            contract=content.contract,
            assets=content.assets,
        )


def test_pipeline_make_requires_contract_and_prompt_bundle() -> None:
    source = FileContentSource(DATA)
    factory = PipelineFactory(_UnusedRoleClients(), content_source=source)
    quest = archived_quest_spec("han-seoyun-quest-v10")
    content = archived_chapter_content("han-seoyun-quest-v10", "FIRST_MEETING_CAFE")
    with pytest.raises(ValueError, match="prompt bundle"):
        factory.make(
            persona_revision=quest.persona_revision,
            profile_revision=content.binding.profile_revision,
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
            chapter_key=content.definition.chapter_key,
            assets=content.assets,
            prior_archives=(),
        )


def test_all_active_character_chapters_use_the_shared_turn_limit() -> None:
    """저작된 모든 챕터가 코드 소유 예산 10턴을 쓴다 — 캐릭터 전용 chapterId까지
    포함해서, 발행본의 `runtime.turnLimit`이 무엇이든 상관없이.

    대상은 활성 pointer에서 파생한다(정본 5인 × 3챕터). 아카이브된 donor 3인도 같은
    예산을 지키는지 함께 본다 — 열린 run이 그 revision을 계속 참조하기 때문이다.
    """

    source = FileContentSource(DATA)
    active = list(list_quests(source))
    archived = [archived_quest_spec(revision) for revision in ARCHIVED_QUEST_REVISIONS]
    assert len(active) == 5
    for quest in active:
        for binding in quest.chapters:
            assert binding.chapter_uid is not None
            content = resolve_quest_chapter(source, quest, binding.chapter_uid)
            assert content.definition.turn_limit == 10
            assert content.contract.turn_limit == 10
    for quest in archived:
        for binding in quest.chapters:
            assert binding.chapter_revision is not None
            chapter_key = resolve_chapter_definition(source, binding.chapter_revision).chapter_key
            content = archived_chapter_content(quest.quest_revision, chapter_key)
            assert content.definition.turn_limit == 10
            assert content.contract.turn_limit == 10


def test_wang_first_meeting_does_not_inherit_han_musical_preference_gate() -> None:
    han = archived_chapter_content("han-seoyun-quest-v10", "FIRST_MEETING_CAFE")
    wang = archived_chapter_content("wang-dagyeong-quest-v11", "WANG_FIRST_MEETING_NIGHT_STORE")

    assert han.contract.gate_table.prerequisite_kind is TopicEventKind.PREFERENCE_DISCLOSED
    assert wang.contract.gate_table.prerequisite_kind is None
    assert wang.definition.terminal.activity_revision == "photo-v1"
    assert wang.activity is not None and wang.activity.activity_id == "PHOTO"


def test_first_meeting_dialogue_contract_is_loaded_from_the_prompt_bundle() -> None:
    source = FileContentSource(DATA)
    quest = archived_quest_spec("wang-dagyeong-quest-v11")
    content = archived_chapter_content("wang-dagyeong-quest-v11", "WANG_FIRST_MEETING_NIGHT_STORE")
    compiler = SplitPromptCompiler(
        writer_register=content.prompt_bundle.writer_register,
        assessor_vocabulary=content.prompt_bundle.assessor_vocabulary,
        bundle=content.prompt_bundle,
        frame=content.prompt_frame,
        chapter_definition=content.definition,
    )
    compiled = compiler.compile_dialogue(
        persona=resolve_persona_v5(source, quest.persona_revision),
        relationship_profile=resolve_relationship_profile(source, content.binding.profile_revision),
        contract=content.contract,
        assets=content.assets,
        prompt_input=DialoguePromptInput(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="안녕하세요.",
            prior_chapter_transcripts=(),
            user_display_name="차성우",
        ),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert compiled.prompt_version == content.prompt_bundle.dialogue.prompt_version
    assert compiled.model_config_version == content.prompt_bundle.dialogue.model_config_revision
    assert content.prompt_bundle.dialogue.contract in wire
    assert "페르소나에 정의된 자기 취향과 경험" in wire
    assert "뮤지컬을 좋아한다는 자기 취향" not in wire


def test_wang_first_meeting_prompt_uses_authored_convenience_store_meeting_context() -> None:
    source = FileContentSource(DATA)
    quest = archived_quest_spec("wang-dagyeong-quest-v11")
    content = archived_chapter_content("wang-dagyeong-quest-v11", "WANG_FIRST_MEETING_NIGHT_STORE")
    compiler = SplitPromptCompiler(
        writer_register=content.prompt_bundle.writer_register,
        assessor_vocabulary=content.prompt_bundle.assessor_vocabulary,
        bundle=content.prompt_bundle,
        frame=content.prompt_frame,
        chapter_definition=content.definition,
    )
    compiled = compiler.compile_dialogue(
        persona=resolve_persona_v5(source, quest.persona_revision),
        relationship_profile=resolve_relationship_profile(source, content.binding.profile_revision),
        contract=content.contract,
        assets=content.assets,
        prompt_input=DialoguePromptInput(
            chapter_key=content.contract.chapter_key,
            scene_key=content.contract.scene_key,
            meeting_context=MeetingContext.CHANCE_ENCOUNTER,
            history=(),
            current_user_message="안녕하세요.",
            prior_chapter_transcripts=(),
            user_display_name="차성우",
        ),
        carryover_policy=NO_CARRYOVER_EVALUATION_POLICY,
    )
    wire = "\n".join(message.content for message in compiled.messages)

    assert "meeting_context=CHANCE_ENCOUNTER" in wire
    assert "이 편의점 앞에서 우연히 처음 대화를 시작했다" in wire
    assert "이 카페에서" not in wire


def test_v2_routers_receive_activity_and_character_identity_as_data() -> None:
    wang = archived_chapter_content("wang-dagyeong-quest-v11", "WANG_FIRST_MEETING_NIGHT_STORE")
    invitation = FinalProposalRouter(wang.activity)
    mutual_interest = MutualInterestConfirmRouter(character_display_name="왕다경")

    assert invitation.version == ACTIVITY_INVITATION_ROUTER_VERSION
    assert invitation.route("저랑 즉석사진 찍으러 갈래요?").route is ProposalRoute.FINAL_PROPOSAL
    assert invitation.route("저랑 뮤지컬 보러 가실래요?").route is ProposalRoute.NORMAL_CHAT
    assert mutual_interest.version == MUTUAL_INTEREST_ROUTER_VERSION_V2
    assert (
        mutual_interest.route("왕다경 씨가 좋아서 앞으로 더 자주 보고 싶어요").route
        is ProposalRoute.FINAL_PROPOSAL
    )
