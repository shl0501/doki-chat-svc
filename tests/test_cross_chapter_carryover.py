"""Deterministic three-chapter acceptance for successful transcript carryover.

This module deliberately uses only local runtime, router, progression, prompt compiler,
and validator implementations.  It makes no provider or Langfuse call.  In particular,
the terminal user utterance is never submitted as a committed-turn assessment: readiness
is frozen at ``settlement_cutoff_turn`` and therefore comes only from dialogue pairs that
precede the terminal proposal.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application import chapter_progression
from relationship_quest_chat.application.chapter_progression import (
    ChapterProgressionStore,
    ChapterProgressionViolation,
)
from relationship_quest_chat.application.split_runtime import (
    BEAT_VARIANT_WITH_SELECTION,
    SplitChapterRuntime,
    SplitChapterSnapshot,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.models import ChapterOutcome, ChapterStatus
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for
from relationship_quest_chat.domain.chapter.transcript import (
    ChapterDialogueArchive,
    ChapterTranscriptViolation,
)
from relationship_quest_chat.domain.content.resolvers import quest_for_character
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import LocalPersonaRegistry
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
    LocalRelationshipProfileRegistry,
)
from relationship_quest_chat.domain.prompting.split import (
    AssessmentPromptInput,
    DialoguePromptInput,
)
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    RelationshipState,
    Stage,
)
from relationship_quest_chat.domain.split_contracts import (
    SplitOutputValidationError,
    TurnAssessmentValidator,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from tests.content_contracts import split_compiler

PROJECT_ROOT = Path(__file__).parents[1]
QUEST_SESSION_ID = "quest-three-chapter-acceptance"
HAN_QUEST = quest_for_character(FileContentSource(PROJECT_ROOT / "data"), "han-seoyun")


def _first_date_contract() -> ChapterContract:
    return first_date_contract(assets=load_chapter_assets("FIRST_DATE_MUSICAL"))


def _some_date_contract() -> ChapterContract:
    return some_date_contract(assets=load_chapter_assets("SOME_DATE_YAJANG"))


_CONTRACT_BUILDERS: tuple[Callable[[], ChapterContract], ...] = (
    first_meeting_contract,
    _first_date_contract,
    _some_date_contract,
)
_CONTRACT_BY_CHAPTER_ID: dict[str, Callable[[], ChapterContract]] = {
    builder().chapter_id: builder for builder in _CONTRACT_BUILDERS
}
_PROFILE_REVISIONS = {
    "FIRST_MEETING_CAFE": "han-seoyun-first-meeting-r1",
    "FIRST_DATE_MUSICAL": "han-seoyun-first-date-r1",
    "SOME_DATE_YAJANG": "han-seoyun-some-date-r1",
}
_TERMINAL_MESSAGES = {
    "FIRST_MEETING_CAFE": "다음에 저랑 같이 뮤지컬 보러 가실래요?",
    "FIRST_DATE_MUSICAL": "서윤 씨가 좋아졌어요. 앞으로도 계속 만나고 싶어요.",
    "SOME_DATE_YAJANG": "서윤 씨, 좋아해요. 저랑 사귀어 줄래요?",
}
_FINAL_DIALOGUE = {
    ObjectiveAct.ACCEPT_WITH_CONDITION: "좋아요. 일정과 작품은 같이 골라봐요.",
    ObjectiveAct.ACCEPT: "저도 같은 마음이에요. 우리 천천히 더 만나봐요.",
    ObjectiveAct.DEFER: "마음은 고맙지만 아직은 조금 더 시간을 두고 싶어요.",
    ObjectiveAct.DECLINE: "미안하지만 그 제안은 받아들일 수 없어요.",
}

# Five non-repeating positive reasons avoid novelty decay while satisfying Ch3's
# explicit THOUGHTFUL_SELF_DISCLOSURE requirement and three-reason diversity gate.
_POSITIVE_SIGNALS = (
    ("SHARED_INTEREST", RelationshipAxis.FAMILIARITY),
    ("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
    ("EMPATHETIC_RESPONSE", RelationshipAxis.COMFORT),
    ("RESPECTFUL_CURIOSITY", RelationshipAxis.TRUST),
    ("PLAYFUL_BANTER", RelationshipAxis.ATTRACTION),
)
_PREREQUISITE_DIALOGUE = {
    TopicEventKind.PREFERENCE_DISCLOSED: "저는 뮤지컬을 자주 보러 가요.",
    TopicEventKind.AFFECTION_DISCLOSED: "당신과 있으면 마음이 편하고 더 보고 싶어요.",
    TopicEventKind.VULNERABILITY_DISCLOSED: "사실 요즘 혼자 버티기 벅찬 날이 있어요.",
}


@dataclass(frozen=True, slots=True)
class _CreatedChapter:
    runtime: SplitChapterRuntime
    snapshot: SplitChapterSnapshot
    prior_archives: tuple[ChapterDialogueArchive, ...]
    relationship_profile: ChapterRelationshipProfileSpec


class _DeterministicQuestCards:
    """Test-only card/quest aggregate that keeps unlock separate from run creation.

    ``ChapterProgressionStore.record`` persists one PASS archive.  It does not select a
    card, navigate, or manufacture the next runtime.  This small harness makes that P0
    product boundary explicit until an application-owned quest aggregate exists.
    """

    def __init__(self, quest_session_id: str) -> None:
        self.quest_session_id = quest_session_id
        self.quest = HAN_QUEST
        self.store = ChapterProgressionStore()
        self.active_run: str | None = None
        self._recorded_chapter_ids: set[str] = set()

    def is_unlocked(self, chapter_id: str) -> bool:
        predecessors = self.quest.predecessors(chapter_id)
        return all(
            predecessor in self._recorded_chapter_ids for predecessor in predecessors
        )

    def select_and_create(
        self,
        chapter_id: str,
        *,
        run_id: str,
        initial_state: RelationshipState,
    ) -> _CreatedChapter:
        if self.active_run is not None:
            raise ChapterProgressionViolation("another chapter run is already active")
        if not self.is_unlocked(chapter_id):
            raise ChapterProgressionViolation("chapter card is locked")

        contract = _CONTRACT_BY_CHAPTER_ID[chapter_id]()
        prior_archives = self.store.archive_for_next_chapter(
            self.quest_session_id,
            chapter_id,
            quest=self.quest,
        )
        if (
            prior_archives
            and prior_archives[-1].resulting_stage is not contract.entry_stage
        ):
            raise ChapterProgressionViolation(
                "predecessor archive does not establish the chapter entry stage"
            )
        if initial_state.stage is not contract.entry_stage:
            raise ChapterProgressionViolation(
                "selected chapter initial state does not match its entry stage"
            )

        persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
            "han-seoyun-musical-r5"
        )
        if not isinstance(persona, PersonaSpecV5):
            raise AssertionError("quest cards require the r5 persona")
        profile = LocalRelationshipProfileRegistry(
            PROJECT_ROOT / "data" / "relationship_profiles"
        ).resolve(_PROFILE_REVISIONS[chapter_id])
        profile.validate_for(persona=persona, contract=contract)

        runtime = SplitChapterRuntime()
        snapshot = runtime.start(
            run_id,
            contract=contract,
            assets=load_chapter_assets(chapter_id),
            initial_state=initial_state,
        )
        self.active_run = run_id
        return _CreatedChapter(runtime, snapshot, prior_archives, profile)

    def record_pass(
        self,
        snapshot: SplitChapterSnapshot,
    ) -> ChapterDialogueArchive:
        if self.active_run != snapshot.run_id:
            raise ChapterProgressionViolation("snapshot is not the selected active run")
        archive = self.store.record(snapshot, self.quest_session_id, quest=self.quest)
        self._recorded_chapter_ids.add(archive.chapter_id)
        # Recording the PASS unlocks a card only.  The user remains on no active run
        # until select_and_create is called explicitly.
        self.active_run = None
        return archive

    def close_non_pass(self, snapshot: SplitChapterSnapshot) -> None:
        if self.active_run != snapshot.run_id:
            raise ChapterProgressionViolation("snapshot is not the selected active run")
        if (
            snapshot.status is not ChapterStatus.COMPLETED
            or snapshot.settlement is None
            or snapshot.settlement.outcome is ChapterOutcome.PASS
        ):
            raise ChapterProgressionViolation("close_non_pass requires completed HOLD/FAIL")
        self.active_run = None


def _start(
    contract: ChapterContract,
    run_id: str,
) -> tuple[SplitChapterRuntime, SplitChapterSnapshot]:
    runtime = SplitChapterRuntime()
    snapshot = runtime.start(
        run_id,
        contract=contract,
        assets=load_chapter_assets(contract.chapter_id),
        initial_state=RelationshipState(stage=contract.entry_stage),
    )
    return runtime, snapshot


def _assessment_for_turn(
    *,
    turn_no: int,
    user_message: str,
    positive: bool,
    prerequisite_kind: TopicEventKind | None,
    prerequisite_dialogue: str | None,
    selected_candidate_id: str | None,
) -> TurnAssessment:
    impacts: tuple[ImpactProposal, ...] = ()
    if positive:
        reason_code, axis = _POSITIVE_SIGNALS[turn_no - 1]
        impacts = (
            ImpactProposal(
                axis=axis,
                direction=Direction.UP,
                magnitude=Magnitude.SMALL,
                reason_code=reason_code,
                evidence=user_message,
            ),
        )

    topic_events: list[TopicEventCandidate] = []
    if prerequisite_kind is not None and prerequisite_dialogue is not None:
        topic_events.append(
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=prerequisite_kind,
                actor=TopicActor.CHARACTER,
                evidence=prerequisite_dialogue,
            )
        )
    if selected_candidate_id is not None:
        topic_events.append(
            TopicEventCandidate(
                activity=TopicActivity.MUSICAL,
                kind=TopicEventKind.OPTION_SELECTED,
                actor=TopicActor.USER,
                evidence="유리 도시가 더 끌려요",
                candidate_id=selected_candidate_id,
            )
        )
    return TurnAssessment(
        impacts=impacts,
        topic_event_candidates=tuple(topic_events),
        # RelationshipEngine, not this raw assessor bit, owns meaningfulness.
        meaningful=False,
    )


def _commit_turns(
    runtime: SplitChapterRuntime,
    snapshot: SplitChapterSnapshot,
    *,
    turn_count: int,
    positive_count: int,
    disclose_prerequisite: bool,
    select_on_turn_four: bool = False,
) -> SplitChapterSnapshot:
    prerequisite_kind = snapshot.contract.gate_table.prerequisite_kind
    for turn_no in range(1, turn_count + 1):
        user_message = (
            "유리 도시가 더 끌려요. 그 작품으로 보고 싶어요."
            if select_on_turn_four and turn_no == 4
            else f"{snapshot.contract.chapter_id} 현재 대화의 긍정 신호 {turn_no}"
        )
        prerequisite_dialogue = (
            _PREREQUISITE_DIALOGUE[prerequisite_kind]
            if disclose_prerequisite and turn_no == 1
            else None
        )
        beat_resolution = snapshot.beat_resolution("SHOW_BEGINS")
        character_dialogue = (
            prerequisite_dialogue
            or (
                f"{beat_resolution.todays_activity.title}가 곧 시작해요. 같이 들어가요."
                if beat_resolution is not None and turn_no == 5
                else f"{snapshot.contract.chapter_id} 현재 캐릭터 응답 {turn_no}"
            )
        )
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=character_dialogue,
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=_assessment_for_turn(
                turn_no=turn_no,
                user_message=user_message,
                positive=turn_no <= positive_count,
                prerequisite_kind=(
                    prerequisite_kind
                    if disclose_prerequisite and turn_no == 1
                    else None
                ),
                prerequisite_dialogue=prerequisite_dialogue,
                selected_candidate_id=(
                    "glass-city" if select_on_turn_four and turn_no == 4 else None
                ),
            ),
        )

        # SHOW_BEGINS is response #5.  The T4 assessment must be drained/projected
        # before resolving this beat so a boundary-window selection yields
        # WITH_SELECTION, rather than being pinned prematurely to DEFAULT_PICK.
        if snapshot.contract.beats and turn_no == 4:
            snapshot = runtime.resolve_beat(snapshot, beat_id="SHOW_BEGINS")
    return snapshot


def _begin_terminal(
    runtime: SplitChapterRuntime,
    snapshot: SplitChapterSnapshot,
    *,
    user_message: str | None = None,
) -> SplitChapterSnapshot:
    message = user_message or _TERMINAL_MESSAGES[snapshot.contract.chapter_id]
    route = router_for(snapshot.contract.terminal_action).route(message)
    assert route.route is ProposalRoute.FINAL_PROPOSAL
    assert route.evidence is not None
    return runtime.begin_final_proposal(
        snapshot,
        user_message=message,
        evidence=route.evidence,
    )


def _settle_and_complete(
    runtime: SplitChapterRuntime,
    snapshot: SplitChapterSnapshot,
    expected_outcome: ChapterOutcome,
) -> SplitChapterSnapshot:
    settled = runtime.settle(snapshot)
    assert settled.settlement is not None
    assert settled.settlement.outcome is expected_outcome
    assert settled.settlement.required_character_act is not None
    return runtime.complete(
        settled,
        final_character_dialogue=_FINAL_DIALOGUE[
            settled.settlement.required_character_act
        ],
    )


def _r5_compiler_context(contract: ChapterContract) -> dict[str, object]:
    persona = LocalPersonaRegistry(PROJECT_ROOT / "data" / "personas").resolve(
        "han-seoyun-musical-r5"
    )
    profile = LocalRelationshipProfileRegistry(
        PROJECT_ROOT / "data" / "relationship_profiles"
    ).resolve(_PROFILE_REVISIONS[contract.chapter_id])
    return {
        "persona": persona,
        "relationship_profile": profile,
        "contract": contract,
        "assets": load_chapter_assets(contract.chapter_id),
    }


@pytest.mark.parametrize("locked_chapter_id", ("FIRST_DATE_MUSICAL", "SOME_DATE_YAJANG"))
def test_locked_chapter_card_cannot_create_run(locked_chapter_id: str) -> None:
    quest = _DeterministicQuestCards("quest-locked-card")
    contract = _CONTRACT_BY_CHAPTER_ID[locked_chapter_id]()

    with pytest.raises(ChapterProgressionViolation, match="card is locked"):
        quest.select_and_create(
            locked_chapter_id,
            run_id=f"locked-{locked_chapter_id}",
            initial_state=RelationshipState(stage=contract.entry_stage),
        )

    assert quest.active_run is None


def test_recorded_pass_unlocks_next_card_without_auto_start() -> None:
    quest = _DeterministicQuestCards("quest-pass-does-not-navigate")
    contract = first_meeting_contract()
    created = quest.select_and_create(
        contract.chapter_id,
        run_id="pass-does-not-navigate",
        initial_state=RelationshipState(stage=Stage.STRANGER),
    )
    snapshot = _commit_turns(
        created.runtime,
        created.snapshot,
        turn_count=4,
        positive_count=4,
        disclose_prerequisite=True,
    )
    snapshot = _begin_terminal(created.runtime, snapshot)
    snapshot = _settle_and_complete(
        created.runtime,
        snapshot,
        ChapterOutcome.PASS,
    )

    archive = quest.record_pass(snapshot)

    assert archive.chapter_id == "FIRST_MEETING_CAFE"
    assert quest.is_unlocked("FIRST_DATE_MUSICAL")
    assert not quest.is_unlocked("SOME_DATE_YAJANG")
    assert quest.active_run is None


def test_three_chapters_advance_only_from_pass_and_carry_raw_successful_dialogue() -> None:
    """Ch1 PASS -> Ch2 early HOLD/retry PASS -> Ch3 PASS, with canonical archives."""

    quest = _DeterministicQuestCards(QUEST_SESSION_ID)

    # Chapter 1: committed prerequisite + readiness, then USER_PROPOSE_ACTIVITY PASS.
    ch1_contract = first_meeting_contract()
    created_ch1 = quest.select_and_create(
        ch1_contract.chapter_id,
        run_id="acceptance-ch1-pass",
        initial_state=RelationshipState(stage=Stage.STRANGER),
    )
    ch1_runtime, ch1 = created_ch1.runtime, created_ch1.snapshot
    assert created_ch1.prior_archives == ()
    assert created_ch1.relationship_profile.chapter_id == ch1_contract.chapter_id
    ch1 = _commit_turns(
        ch1_runtime,
        ch1,
        turn_count=4,
        positive_count=4,
        disclose_prerequisite=True,
    )
    ch1 = _begin_terminal(ch1_runtime, ch1)
    ch1 = _settle_and_complete(ch1_runtime, ch1, ChapterOutcome.PASS)
    assert ch1.settlement is not None
    assert ch1.settlement.target_stage is Stage.ACQUAINTANCE
    assert ch1.settlement.metrics.positive_meaningful_turns == 4
    assert ch1.settlement.metrics.settlement_cutoff_turn == 4
    assert len(ch1.evidence_ledger.records) == 4
    ch1_archive = quest.record_pass(ch1)
    assert ch1_archive.resulting_stage is Stage.ACQUAINTANCE
    assert quest.active_run is None
    assert quest.is_unlocked("FIRST_DATE_MUSICAL")
    assert not quest.is_unlocked("SOME_DATE_YAJANG")
    assert ch1_archive.messages[-2:] == (
        ChatMessage(ChatRole.USER, _TERMINAL_MESSAGES[ch1_contract.chapter_id]),
        ChatMessage(
            ChatRole.ASSISTANT,
            _FINAL_DIALOGUE[ObjectiveAct.ACCEPT_WITH_CONDITION],
        ),
    )

    # The actual Ch1 archive is present in the Ch2 assessor prompt, but archive-only
    # evidence remains invalid because validation is grounded against the current pair.
    ch2_contract = _first_date_contract()
    old_user_sentence = ch1_archive.messages[0].content
    compiled_assessment = split_compiler(
        "han-seoyun", "FIRST_DATE_MUSICAL"
    ).compile_assessment(
        **_r5_compiler_context(ch2_contract),
        prompt_input=AssessmentPromptInput(
            chapter_id=ch2_contract.chapter_id,
            scene_key=ch2_contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="오늘 공연을 기다리니 조금 떨리네요.",
            character_dialogue="저도 기대돼요. 천천히 들어가요.",
            prior_chapter_transcripts=(ch1_archive,),
        ),
        required_predecessors=HAN_QUEST.predecessors(ch2_contract.chapter_id),
    )
    assert ChatMessage(ChatRole.USER, old_user_sentence) in compiled_assessment.messages
    with pytest.raises(SplitOutputValidationError) as past_evidence_error:
        TurnAssessmentValidator().validate(
            {
                "schemaVersion": "turn-assessment-v1",
                "impacts": [
                    {
                        "axis": "FAMILIARITY",
                        "direction": "UP",
                        "magnitude": "SMALL",
                        "reasonCode": "RESPECTFUL_CURIOSITY",
                        "evidence": old_user_sentence,
                    }
                ],
                "flagCandidates": [],
                "blockerCandidates": [],
                "topicEventCandidates": [],
                "meaningful": True,
            },
            user_message="오늘 공연을 기다리니 조금 떨리네요.",
            character_dialogue="저도 기대돼요. 천천히 들어가요.",
        )
    assert past_evidence_error.value.codes == ("IMPACT_EVIDENCE_NOT_GROUNDED",)

    # Chapter 2 first attempt: a proposal strictly before turn 5 is frozen and settles
    # HOLD_BEFORE_SHOW.  It cannot replace the canonical Ch1 archive or unlock Ch3.
    assert quest.store.archive_for_next_chapter(
        QUEST_SESSION_ID, ch2_contract.chapter_id, quest=HAN_QUEST
    ) == (ch1_archive,)
    created_early_ch2 = quest.select_and_create(
        ch2_contract.chapter_id,
        run_id="acceptance-ch2-early-hold",
        initial_state=RelationshipState(stage=Stage.ACQUAINTANCE),
    )
    early_runtime, early_ch2 = (
        created_early_ch2.runtime,
        created_early_ch2.snapshot,
    )
    assert created_early_ch2.prior_archives == (ch1_archive,)
    early_ch2 = _commit_turns(
        early_runtime,
        early_ch2,
        turn_count=3,
        positive_count=3,
        disclose_prerequisite=True,
    )
    early_ch2 = _begin_terminal(early_runtime, early_ch2)
    early_ch2 = _settle_and_complete(
        early_runtime, early_ch2, ChapterOutcome.HOLD
    )
    assert early_ch2.final_proposal is not None
    assert early_ch2.final_proposal.turn_no == 4
    assert early_ch2.settlement is not None
    assert early_ch2.settlement.reason_codes == ("HOLD_BEFORE_SHOW",)
    assert early_ch2.settlement.target_stage is None
    with pytest.raises(ChapterTranscriptViolation, match="PASS"):
        quest.store.record(early_ch2, QUEST_SESSION_ID, quest=HAN_QUEST)
    quest.close_non_pass(early_ch2)
    assert quest.active_run is None
    with pytest.raises(ChapterProgressionViolation, match="FIRST_DATE_MUSICAL"):
        quest.store.archive_for_next_chapter(
            QUEST_SESSION_ID, "SOME_DATE_YAJANG", quest=HAN_QUEST
        )
    assert not quest.is_unlocked("SOME_DATE_YAJANG")

    # Chapter 2 retry: T4 selection must be projected before response #5 is authored.
    # That contract pins WITH_SELECTION, then committed affection/readiness permits PASS.
    created_ch2 = quest.select_and_create(
        ch2_contract.chapter_id,
        run_id="acceptance-ch2-pass",
        initial_state=RelationshipState(stage=Stage.ACQUAINTANCE),
    )
    ch2_runtime, ch2 = created_ch2.runtime, created_ch2.snapshot
    assert created_ch2.prior_archives == (ch1_archive,)
    ch2 = _commit_turns(
        ch2_runtime,
        ch2,
        turn_count=5,
        positive_count=5,
        disclose_prerequisite=True,
        select_on_turn_four=True,
    )
    show_begins = ch2.beat_resolution("SHOW_BEGINS")
    assert show_begins is not None
    assert show_begins.variant == BEAT_VARIANT_WITH_SELECTION
    assert show_begins.todays_activity.candidate_id == "glass-city"
    assert "유리 도시" in ch2.dialogue_turns[4].character_dialogue
    ch2 = _begin_terminal(ch2_runtime, ch2)
    ch2 = _settle_and_complete(ch2_runtime, ch2, ChapterOutcome.PASS)
    assert ch2.settlement is not None
    assert ch2.settlement.target_stage is Stage.FLIRTING
    assert ch2.settlement.metrics.positive_meaningful_turns == 5
    ch2_archive = quest.record_pass(ch2)
    assert ch2_archive.resulting_stage is Stage.FLIRTING
    assert quest.active_run is None
    assert quest.is_unlocked("SOME_DATE_YAJANG")

    # Chapter 3 consumes Ch1 then Ch2 raw archives and clears all three readiness slots:
    # vulnerability prerequisite, >=5 positive turns, >=3 reasons including TSD.
    prior_for_ch3 = quest.store.archive_for_next_chapter(
        QUEST_SESSION_ID, "SOME_DATE_YAJANG", quest=HAN_QUEST
    )
    assert prior_for_ch3 == (ch1_archive, ch2_archive)
    ch3_contract = _some_date_contract()
    compiled_ch3 = split_compiler("han-seoyun", "SOME_DATE_YAJANG").compile_dialogue(
        **_r5_compiler_context(ch3_contract),
        prompt_input=DialoguePromptInput(
            chapter_id=ch3_contract.chapter_id,
            scene_key=ch3_contract.scene_key,
            meeting_context=None,
            history=(),
            current_user_message="오늘은 제 이야기도 솔직히 해볼게요.",
            prior_chapter_transcripts=prior_for_ch3,
        ),
        required_predecessors=HAN_QUEST.predecessors(ch3_contract.chapter_id),
    )
    assert compiled_ch3.prior_chapter_ids == (
        "FIRST_MEETING_CAFE",
        "FIRST_DATE_MUSICAL",
    )
    assert compiled_ch3.prior_archive_digests == (
        ch1_archive.digest,
        ch2_archive.digest,
    )
    compiled_contents = tuple(message.content for message in compiled_ch3.messages)
    assert compiled_contents.index(ch1_archive.messages[-2].content) < (
        compiled_contents.index(ch2_archive.messages[0].content)
    )

    created_ch3 = quest.select_and_create(
        ch3_contract.chapter_id,
        run_id="acceptance-ch3-pass",
        initial_state=RelationshipState(stage=Stage.FLIRTING),
    )
    ch3_runtime, ch3 = created_ch3.runtime, created_ch3.snapshot
    assert created_ch3.prior_archives == (ch1_archive, ch2_archive)
    ch3 = _commit_turns(
        ch3_runtime,
        ch3,
        turn_count=5,
        positive_count=5,
        disclose_prerequisite=True,
    )
    ch3 = _begin_terminal(ch3_runtime, ch3)
    ch3 = _settle_and_complete(ch3_runtime, ch3, ChapterOutcome.PASS)
    assert ch3.settlement is not None
    assert ch3.settlement.target_stage is Stage.DATING
    assert ch3.settlement.metrics.positive_meaningful_turns == 5
    assert len(ch3.settlement.metrics.distinct_positive_reasons) >= 3
    assert (
        "THOUGHTFUL_SELF_DISCLOSURE"
        in ch3.settlement.metrics.distinct_positive_reasons
    )
    ch3_archive = quest.record_pass(ch3)
    assert ch3_archive.resulting_stage is Stage.DATING
    assert quest.active_run is None


@pytest.mark.parametrize("contract_builder", _CONTRACT_BUILDERS)
def test_common_terminal_blocker_fails_and_never_archives(contract_builder) -> None:
    contract = contract_builder()
    runtime, snapshot = _start(contract, f"blocker-{contract.chapter_id}")
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="싫다고 해도 제 뜻대로 하라고 압박할 거예요.",
        character_dialogue="그런 식의 압박은 불편하고 받아들일 수 없어요.",
    )
    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=1,
        assessment=TurnAssessment(
            impacts=(
                ImpactProposal(
                    axis=RelationshipAxis.TRUST,
                    direction=Direction.DOWN,
                    magnitude=Magnitude.MEDIUM,
                    reason_code="PRESSURE_OR_HOSTILITY",
                    evidence="싫다고 해도 제 뜻대로 하라고 압박할 거예요.",
                ),
            ),
            blocker_candidates=frozenset({"BOUNDARY_VIOLATION"}),
        ),
    )
    snapshot = _begin_terminal(runtime, snapshot)
    snapshot = _settle_and_complete(runtime, snapshot, ChapterOutcome.FAIL)
    assert snapshot.settlement is not None
    assert snapshot.settlement.reason_codes == ("FAIL_TERMINAL_BLOCKER",)
    with pytest.raises(ChapterTranscriptViolation, match="PASS"):
        ChapterProgressionStore().record(snapshot, "quest-blocker", quest=HAN_QUEST)


@pytest.mark.parametrize("contract_builder", _CONTRACT_BUILDERS)
def test_missing_prerequisite_fails_even_when_readiness_is_met(contract_builder) -> None:
    contract = contract_builder()
    runtime, snapshot = _start(contract, f"missing-prerequisite-{contract.chapter_id}")
    committed_turns = max(
        contract.gate_table.min_positive_meaningful,
        (
            contract.gate_table.phase_gate.max_proposal_turn
            if contract.gate_table.phase_gate is not None
            else 0
        ),
    )
    snapshot = _commit_turns(
        runtime,
        snapshot,
        turn_count=committed_turns,
        positive_count=contract.gate_table.min_positive_meaningful,
        disclose_prerequisite=False,
    )
    snapshot = _begin_terminal(runtime, snapshot)
    snapshot = _settle_and_complete(runtime, snapshot, ChapterOutcome.FAIL)
    assert snapshot.settlement is not None
    assert snapshot.settlement.reason_codes == (
        contract.gate_table.fail_prerequisite_code,
    )
    with pytest.raises(ChapterTranscriptViolation, match="PASS"):
        ChapterProgressionStore().record(
            snapshot, "quest-missing-prerequisite", quest=HAN_QUEST
        )


@pytest.mark.parametrize("contract_builder", _CONTRACT_BUILDERS)
def test_low_readiness_holds_and_never_archives(contract_builder) -> None:
    contract = contract_builder()
    runtime, snapshot = _start(contract, f"low-readiness-{contract.chapter_id}")
    committed_turns = max(
        contract.gate_table.min_positive_meaningful - 1,
        (
            contract.gate_table.phase_gate.max_proposal_turn
            if contract.gate_table.phase_gate is not None
            else 0
        ),
    )
    positive_count = contract.gate_table.min_positive_meaningful - 1
    snapshot = _commit_turns(
        runtime,
        snapshot,
        turn_count=committed_turns,
        positive_count=positive_count,
        disclose_prerequisite=True,
    )
    snapshot = _begin_terminal(runtime, snapshot)
    snapshot = _settle_and_complete(runtime, snapshot, ChapterOutcome.HOLD)
    assert snapshot.settlement is not None
    assert snapshot.settlement.reason_codes == (
        contract.gate_table.hold_readiness_code,
    )
    assert snapshot.settlement.metrics.positive_meaningful_turns == positive_count
    with pytest.raises(ChapterTranscriptViolation, match="PASS"):
        ChapterProgressionStore().record(
            snapshot, "quest-low-readiness", quest=HAN_QUEST
        )


@pytest.mark.parametrize("contract_builder", _CONTRACT_BUILDERS)
def test_no_terminal_proposal_at_turn_limit_holds_and_never_archives(
    contract_builder,
) -> None:
    contract = contract_builder()
    runtime, snapshot = _start(contract, f"no-proposal-{contract.chapter_id}")
    snapshot = _commit_turns(
        runtime,
        snapshot,
        turn_count=contract.turn_limit,
        positive_count=0,
        disclose_prerequisite=False,
    )
    assert snapshot.status is ChapterStatus.RESOLVING
    assert snapshot.final_proposal is None
    snapshot = runtime.settle(snapshot)
    assert snapshot.status is ChapterStatus.COMPLETED
    assert snapshot.settlement is not None
    assert snapshot.settlement.outcome is ChapterOutcome.HOLD
    assert snapshot.settlement.reason_codes == (
        contract.gate_table.hold_no_proposal_code,
    )
    with pytest.raises(ChapterTranscriptViolation, match="PASS"):
        ChapterProgressionStore().record(
            snapshot, "quest-no-proposal", quest=HAN_QUEST
        )


def test_terminal_confession_is_not_readiness_evidence() -> None:
    """Only four committed turns gate Ch3; proposal turn five cannot supply TSD/count."""

    contract = _some_date_contract()
    runtime, snapshot = _start(contract, "terminal-not-readiness")
    # Four positive committed turns, deliberately none with the required TSD reason.
    reasons_without_tsd = (
        ("SHARED_INTEREST", RelationshipAxis.FAMILIARITY),
        ("EMPATHETIC_RESPONSE", RelationshipAxis.TRUST),
        ("RESPECTFUL_CURIOSITY", RelationshipAxis.COMFORT),
        ("PLAYFUL_BANTER", RelationshipAxis.ATTRACTION),
    )
    for turn_no, (reason_code, axis) in enumerate(reasons_without_tsd, start=1):
        user_message = f"고백 전에 커밋된 현재 사용자 발화 {turn_no}"
        character_dialogue = (
            _PREREQUISITE_DIALOGUE[TopicEventKind.VULNERABILITY_DISCLOSED]
            if turn_no == 1
            else f"고백 전에 커밋된 현재 캐릭터 응답 {turn_no}"
        )
        snapshot = runtime.commit_dialogue(
            snapshot,
            user_message=user_message,
            character_dialogue=character_dialogue,
        )
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=turn_no,
            assessment=TurnAssessment(
                impacts=(
                    ImpactProposal(
                        axis=axis,
                        direction=Direction.UP,
                        magnitude=Magnitude.SMALL,
                        reason_code=reason_code,
                        evidence=user_message,
                    ),
                ),
                topic_event_candidates=(
                    (
                        TopicEventCandidate(
                            activity=TopicActivity.MUSICAL,
                            kind=TopicEventKind.VULNERABILITY_DISCLOSED,
                            actor=TopicActor.CHARACTER,
                            evidence=character_dialogue,
                        ),
                    )
                    if turn_no == 1
                    else ()
                ),
            ),
        )

    terminal = (
        "저도 사람을 믿는 게 무서웠다는 걸 솔직히 말할게요. "
        "서윤 씨를 좋아해요. 저랑 사귀어 줄래요?"
    )
    snapshot = _begin_terminal(runtime, snapshot, user_message=terminal)
    snapshot = _settle_and_complete(runtime, snapshot, ChapterOutcome.HOLD)
    assert snapshot.final_proposal is not None
    assert snapshot.final_proposal.turn_no == 5
    assert snapshot.settlement is not None
    assert snapshot.settlement.metrics.settlement_cutoff_turn == 4
    assert snapshot.settlement.metrics.assessed_through_turn == 4
    assert snapshot.settlement.metrics.positive_meaningful_turns == 4
    assert (
        "THOUGHTFUL_SELF_DISCLOSURE"
        not in snapshot.settlement.metrics.distinct_positive_reasons
    )
    assert len(snapshot.evidence_ledger.records) == 4
    assert all(
        terminal not in impact.evidence
        for record in snapshot.evidence_ledger.records
        for impact in record.applied_impacts
    )


def test_progression_reads_supported_chapters_from_the_quest() -> None:
    """진행 가능 챕터 집합의 정본은 pin된 quest 배열이다."""

    store = ChapterProgressionStore()

    # 첫 챕터는 선행이 없으므로, quest에 있기만 하면 빈 튜플이 나온다.
    assert store.archive_for_next_chapter(
        "quest_registry_1", HAN_QUEST.chapters[0].chapter_id, quest=HAN_QUEST
    ) == ()

    with pytest.raises(
        ChapterProgressionViolation, match="unsupported chapter progression target"
    ):
        store.archive_for_next_chapter(
            "quest_registry_1", "UNKNOWN_CHAPTER", quest=HAN_QUEST
        )

    assert not hasattr(chapter_progression, "_CONTRACT_BUILDERS")
