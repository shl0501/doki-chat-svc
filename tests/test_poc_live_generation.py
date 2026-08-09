"""Task 4 — 일반 턴 실배선: 실제 pipeline dialogue/assessment 호출 + 실패 처리.

`ScriptedPipeline`/`ScriptedPipelineFactory`는 `SplitModelPipeline`/`PocPipelineFactory`를
흉내 내는 테스트 더블이다 — `make()`가 스크립트된 `generate_dialogue`/`assess_turn`/
`generate_final_dialogue`를 가진 객체를 반환한다. 실제 `SplitModelPipeline` + 스크립트된
author client 조합은 Task 7 인수 테스트에서 쓴다. `tests/test_poc_api_service.py`와
`tests/test_poc_carryover_lineage.py`는 이 더블(과 `StubDialogue`/`StubAssessment`/
`simple_assessment`)을 재사용한다 — `tests/test_poc_generation.py`의
`make_pass_archive`/`NeverCalledClient`와 같은 패턴.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from relationship_quest_chat.application.split_generation import (
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
    Stage,
)
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from relationship_quest_chat.poc_api.service import PocGenerationFailure, PocRunStore
from tests.test_poc_generation import make_pass_archive


@dataclass(frozen=True, slots=True)
class StubDialogue:
    dialogue: str


@dataclass(frozen=True, slots=True)
class StubAssessment:
    assessment: TurnAssessment


class ScriptedPipeline:
    """A `SplitModelPipeline`-shaped test double.

    `generate_dialogue`/`assess_turn`/`generate_final_dialogue` each consume one
    scripted step per call, in order — a step is either a return value or an
    exception instance to raise. Also records every `prompt_input` it was called
    with, so tests can assert on what the store built.
    """

    def __init__(
        self,
        *,
        dialogue_script: list[object] | None = None,
        assess_script: list[object] | None = None,
        final_script: list[object] | None = None,
    ) -> None:
        self._dialogue_script = list(dialogue_script or [])
        self._assess_script = list(assess_script or [])
        self._final_script = list(final_script or [])
        self.dialogue_prompt_inputs: list[object] = []
        self.assess_prompt_inputs: list[object] = []
        self.final_prompt_inputs: list[object] = []

    def generate_dialogue(self, *, persona, prompt_input, **kwargs):
        self.dialogue_prompt_inputs.append(prompt_input)
        return self._consume(self._dialogue_script)

    def assess_turn(self, *, persona, prompt_input, **kwargs):
        self.assess_prompt_inputs.append(prompt_input)
        return self._consume(self._assess_script)

    def generate_final_dialogue(self, *, persona, prompt_input, **kwargs):
        self.final_prompt_inputs.append(prompt_input)
        return self._consume(self._final_script)

    @staticmethod
    def _consume(script: list[object]):
        if not script:
            raise AssertionError("scripted pipeline call exceeds the prepared script")
        step = script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class ScriptedPipelineFactory:
    """A `PocPipelineFactory`-shaped test double.

    `make()` returns the chapter's registered pipeline (`by_chapter`), falling back
    to `pipeline` when no per-chapter override is given — the common case of one
    scripted pipeline per test.
    """

    def __init__(
        self,
        pipeline: ScriptedPipeline | None = None,
        *,
        by_chapter: dict[str, ScriptedPipeline] | None = None,
        persona: object = "STUB_PERSONA",
    ) -> None:
        self.persona = persona
        self._default_pipeline = pipeline
        self._by_chapter = by_chapter or {}
        self.make_calls: list[tuple[str, tuple]] = []

    def make(self, chapter_id: str, prior_archives: tuple):
        self.make_calls.append((chapter_id, prior_archives))
        if chapter_id in self._by_chapter:
            return self._by_chapter[chapter_id]
        if self._default_pipeline is None:
            raise AssertionError(f"no scripted pipeline registered for {chapter_id}")
        return self._default_pipeline


def simple_assessment(
    reason_code: str = "RESPECTFUL_CURIOSITY",
    axis: RelationshipAxis = RelationshipAxis.FAMILIARITY,
    evidence: str = "evidence",
    topics: tuple[TopicEventCandidate, ...] = (),
) -> TurnAssessment:
    """One-impact `TurnAssessment` using a reason code the live ruleset recognizes
    (mirrors what the deleted synthetic assessor produced), so PASS/HOLD sequences
    still drive real settlement."""

    return TurnAssessment(
        impacts=(
            ImpactProposal(
                axis=axis,
                direction=Direction.UP,
                magnitude=Magnitude.SMALL,
                reason_code=reason_code,
                evidence=evidence,
            ),
        ),
        topic_event_candidates=topics,
        meaningful=False,
    )


def musical_preference_disclosed(evidence: str) -> TopicEventCandidate:
    """A `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL` topic event candidate — ch1's PASS
    prerequisite. `evidence` must be an exact substring of that turn's scripted
    character dialogue (the topic engine enforces this at the domain level)."""

    return TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.PREFERENCE_DISCLOSED,
        actor=TopicActor.CHARACTER,
        evidence=evidence,
    )


def dialogue_stage_failure() -> SplitOutputInvalidAfterRepair:
    return SplitOutputInvalidAfterRepair(
        operation_name="generate-character-dialogue",
        first_codes=("SOME_CODE",),
        second_codes=("SOME_CODE",),
    )


def assessment_stage_failure() -> SplitOutputInvalidAfterRepair:
    return SplitOutputInvalidAfterRepair(
        operation_name="assess-character-turn",
        first_codes=("SOME_CODE",),
        second_codes=("SOME_CODE",),
    )


def test_normal_turn_commits_generated_dialogue() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 그 생각 자주 해요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    dto = store.send_message(run["runId"], "오늘 날씨가 참 좋네요.")

    assert dto["characterDialogue"] == "저도 그 생각 자주 해요."
    assert dto["messages"][-1] == {
        "turnNo": 1,
        "role": "character",
        "text": "저도 그 생각 자주 해요.",
    }
    assert dto["debug"]["assessedThroughTurn"] == 1
    assert dto["debug"]["pendingAssessmentTurns"] == []
    assert dto["relationship"]["deltas"]["familiarity"] > 0

    # both roles received exactly the prompt_input the store built
    assert len(pipeline.dialogue_prompt_inputs) == 1
    assert pipeline.dialogue_prompt_inputs[0].current_user_message == "오늘 날씨가 참 좋네요."
    assert len(pipeline.assess_prompt_inputs) == 1
    assert pipeline.assess_prompt_inputs[0].character_dialogue == "저도 그 생각 자주 해요."


def test_dialogue_failure_leaves_state_unchanged() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[dialogue_stage_failure(), StubDialogue("다시 말씀해 주실래요?")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    with pytest.raises(PocGenerationFailure) as excinfo:
        store.send_message(run_id, "안녕하세요.")
    assert excinfo.value.stage == "DIALOGUE"
    assert excinfo.value.turn_unchanged is True

    unchanged = store.get(run_id)
    assert unchanged["messages"] == []
    assert unchanged["turn"]["used"] == 0

    dto = store.send_message(run_id, "안녕하세요.")
    assert dto["characterDialogue"] == "다시 말씀해 주실래요?"
    assert dto["turn"]["used"] == 1


def test_assessment_failure_then_retry_on_next_send() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[
            StubDialogue("첫 번째 대사입니다."),
            StubDialogue("두 번째 대사입니다."),
        ],
        assess_script=[
            assessment_stage_failure(),
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
            StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
        ],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    with pytest.raises(PocGenerationFailure) as excinfo:
        store.send_message(run_id, "첫 메시지입니다.")
    assert excinfo.value.stage == "ASSESSMENT"
    assert excinfo.value.turn_unchanged is False

    # dialogue turn 1 is already committed even though assessment failed
    mid = store.get(run_id)
    assert mid["turn"]["used"] == 1
    assert mid["debug"]["assessedThroughTurn"] == 0
    assert mid["debug"]["pendingAssessmentTurns"] == [1]

    dto = store.send_message(run_id, "두 번째 메시지입니다.")

    assert dto["turn"]["used"] == 2
    assert dto["debug"]["assessedThroughTurn"] == 2
    assert dto["debug"]["pendingAssessmentTurns"] == []
    assert dto["messages"][1] == {"turnNo": 1, "role": "character", "text": "첫 번째 대사입니다."}
    assert dto["messages"][3] == {"turnNo": 2, "role": "character", "text": "두 번째 대사입니다."}


def test_assessment_failure_on_last_turn_settles_on_retry() -> None:
    """Regression: turn-limit exhaustion sets the chapter RESOLVING at commit time
    (before assessment runs). If assessment for that exact last turn fails and only
    catches up on a later retry, nothing else drives `settle()` afterward — the
    caller's own next message hits CHAPTER_NOT_ACTIVE once status leaves ACTIVE. The
    retry itself must settle a no-proposal exhausted chapter, or it is stuck in
    RESOLVING forever."""
    from relationship_quest_chat.domain.chapter.contract import first_meeting_contract

    turn_limit = first_meeting_contract().turn_limit
    dialogue_script: list[object] = [StubDialogue(f"대사 {n}.") for n in range(1, turn_limit + 1)]
    assess_script: list[object] = [
        StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY))
        for _ in range(turn_limit - 1)
    ]
    assess_script.append(assessment_stage_failure())
    assess_script.append(
        StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST))
    )
    pipeline = ScriptedPipeline(dialogue_script=dialogue_script, assess_script=assess_script)
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    for n in range(1, turn_limit):
        store.send_message(run_id, f"메시지 {n}.")

    with pytest.raises(PocGenerationFailure) as excinfo:
        store.send_message(run_id, f"메시지 {turn_limit}.")
    assert excinfo.value.stage == "ASSESSMENT"

    mid = store.get(run_id)
    assert mid["chapter"]["status"] == "RESOLVING"
    assert mid["settlement"] is None

    with pytest.raises(PermissionError):
        # The retry (for turn `turn_limit`'s assessment) settles the chapter as part
        # of this call; this call's own new message is then rejected since the
        # chapter is no longer ACTIVE.
        store.send_message(run_id, "아무 메시지.")

    settled = store.get(run_id)
    assert settled["chapter"]["status"] == "COMPLETED"
    assert settled["settlement"] is not None


def test_prior_archives_flow_into_prompt_input() -> None:
    pipeline_ch1 = ScriptedPipeline()
    pipeline_ch2 = ScriptedPipeline(
        dialogue_script=[StubDialogue("오늘 공연 정말 좋았어요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    factory = ScriptedPipelineFactory(
        by_chapter={
            "FIRST_MEETING_CAFE": pipeline_ch1,
            "FIRST_DATE_MUSICAL": pipeline_ch2,
        }
    )
    store = PocRunStore(pipeline_factory=factory)

    ch1 = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    ch1_rec = store._runs[ch1["runId"]]
    ch1_rec.pass_archive = make_pass_archive(
        "FIRST_MEETING_CAFE", Stage.ACQUAINTANCE, quest_session_id=ch1_rec.quest_session_id
    )

    ch2 = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_DATE_MUSICAL",
        carryover_from_run_id=ch1["runId"],
    )
    ch2_rec = store._runs[ch2["runId"]]

    store.send_message(ch2["runId"], "오늘 즐거웠어요.")

    assert len(pipeline_ch2.dialogue_prompt_inputs) == 1
    assert (
        pipeline_ch2.dialogue_prompt_inputs[0].prior_chapter_transcripts
        is ch2_rec.prior_archives
    )


def test_meeting_context_unspecified_defaults_to_chance_encounter() -> None:
    """Behavior contract item #4: ch1 with no `meetingContext` must default to
    the old synthetic-era default (chance encounter) — and that default must
    actually reach the dialogue prompt input, not just `create`'s response."""
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("반가워요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    store.send_message(run["runId"], "안녕하세요.")

    assert (
        pipeline.dialogue_prompt_inputs[0].meeting_context is MeetingContext.CHANCE_ENCOUNTER
    )


def test_meeting_context_explicit_value_maps_one_to_one() -> None:
    """Behavior contract item #4: an explicit ch1 `meetingContext` string maps
    1:1 onto the matching `MeetingContext` member and reaches the prompt input."""
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("반가워요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        meeting_context="ARRANGED_INTRODUCTION",
    )

    store.send_message(run["runId"], "안녕하세요.")

    assert (
        pipeline.dialogue_prompt_inputs[0].meeting_context
        is MeetingContext.ARRANGED_INTRODUCTION
    )


def test_meeting_context_invalid_string_raises_at_create() -> None:
    """Behavior contract item #4: an unrecognized ch1 `meetingContext` string is
    rejected at `create` — before any pipeline call is made."""
    store = PocRunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

    with pytest.raises(ValueError):
        store.create(
            character_id="han-seoyun",
            chapter_id="FIRST_MEETING_CAFE",
            meeting_context="NOT_A_REAL_CONTEXT",
        )


def test_meeting_context_is_none_for_ch2_and_ch3() -> None:
    """Behavior contract item #4: ch2/ch3 always get `meeting_context=None` in the
    prompt input, regardless of what (if anything) the caller passed to `create`."""
    pipeline_ch2 = ScriptedPipeline(
        dialogue_script=[StubDialogue("좋은 공연이었어요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    pipeline_ch3 = ScriptedPipeline(
        dialogue_script=[StubDialogue("여기 분위기 좋네요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    factory = ScriptedPipelineFactory(
        by_chapter={
            "FIRST_DATE_MUSICAL": pipeline_ch2,
            "SOME_DATE_YAJANG": pipeline_ch3,
        }
    )
    store = PocRunStore(pipeline_factory=factory)

    ch2 = store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")
    ch3 = store.create(character_id="han-seoyun", chapter_id="SOME_DATE_YAJANG")

    store.send_message(ch2["runId"], "오늘 즐거웠어요.")
    store.send_message(ch3["runId"], "여기 분위기 좋네요.")

    assert pipeline_ch2.dialogue_prompt_inputs[0].meeting_context is None
    assert pipeline_ch3.dialogue_prompt_inputs[0].meeting_context is None
