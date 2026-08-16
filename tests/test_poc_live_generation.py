"""Task 4 — 일반 턴 실배선: 실제 pipeline dialogue/assessment 호출 + 실패 처리.

`ScriptedPipeline`/`ScriptedPipelineFactory`는 `ChapterModelPipeline`/`PipelineFactory`를
흉내 내는 테스트 더블이다 — `make()`가 스크립트된 `generate_dialogue`/`assess_turn`/
`generate_final_dialogue`를 가진 객체를 반환한다. 실제 `ChapterModelPipeline` + 스크립트된
author client 조합은 Task 7 인수 테스트에서 쓴다. `tests/test_poc_api_service.py`와
`tests/test_poc_carryover_lineage.py`는 이 더블(과 `StubDialogue`/`StubAssessment`/
`simple_assessment`)을 재사용한다 — `tests/test_poc_generation.py`의
`make_pass_archive`/`NeverCalledClient`와 같은 패턴.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.chapter_generation import (
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.application.errors import GenerationFailure
from relationship_quest_chat.application.run_support import CHAPTER_OPENING_LINE
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.chapter.models import (
    ChapterCompletionAction,
    ChapterOutcome,
    MeetingContext,
)
from relationship_quest_chat.domain.chapter.settlement import (
    FinalSettlementDecision,
    FinalSettlementMetrics,
)
from relationship_quest_chat.domain.objective.models import ObjectiveAct
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.topic.models import (
    TopicActivity,
    TopicActor,
    TopicEventCandidate,
    TopicEventKind,
)
from relationship_quest_chat.ports.author import AuthorClientError
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError
from tests.chapter_unlock import seed_chapter_unlock


@dataclass(frozen=True, slots=True)
class StubDialogue:
    dialogue: str


@dataclass(frozen=True, slots=True)
class StubAssessment:
    assessment: TurnAssessment


@dataclass(frozen=True, slots=True)
class StubUserFinalMessage:
    message: str


class ScriptedPipeline:
    """A `ChapterModelPipeline`-shaped test double.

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
        user_final_script: list[object] | None = None,
        relationship_rules: RelationshipRuleSet | None = None,
    ) -> None:
        # 실 파이프라인처럼 "이 run의 규칙표"를 노출한다. 기본은 v1 — 기존 스크립트가
        # 쓰는 8코드 그대로.
        self.relationship_rules = relationship_rules or RelationshipRuleSet.bootstrap()
        self._dialogue_script = list(dialogue_script or [])
        self._assess_script = list(assess_script or [])
        self._final_script = list(final_script or [])
        self._user_final_script = list(user_final_script or [])
        self.dialogue_personas: list[object] = []
        self.dialogue_prompt_inputs: list[object] = []
        self.dialogue_kwargs: list[dict[str, object]] = []
        self.assess_personas: list[object] = []
        self.assess_prompt_inputs: list[object] = []
        self.final_personas: list[object] = []
        self.final_prompt_inputs: list[object] = []
        self.user_final_calls: list[dict[str, object]] = []

    def generate_dialogue(self, *, persona, prompt_input, **kwargs):
        self.dialogue_personas.append(persona)
        self.dialogue_prompt_inputs.append(prompt_input)
        self.dialogue_kwargs.append(kwargs)
        result = self._consume(self._dialogue_script)
        on_sentence = kwargs.get("on_sentence")
        if callable(on_sentence):
            on_sentence(result.dialogue)
        return result

    def assess_turn(self, *, persona, prompt_input, **kwargs):
        self.assess_personas.append(persona)
        self.assess_prompt_inputs.append(prompt_input)
        return self._consume(self._assess_script)

    def generate_final_dialogue(self, *, persona, prompt_input, **kwargs):
        self.final_personas.append(persona)
        self.final_prompt_inputs.append(prompt_input)
        return self._consume(self._final_script)

    def generate_user_final_message(self, **kwargs):
        self.user_final_calls.append(kwargs)
        return self._consume(self._user_final_script)

    @staticmethod
    def _consume(script: list[object]):
        if not script:
            raise AssertionError("scripted pipeline call exceeds the prepared script")
        step = script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class ScriptedPipelineFactory:
    """`PipelineFactory`-shaped test double (quest 배선 이후 시그니처).

    `make()`는 키워드 전용이며 호출 인자를 `make_calls`에 dict로 그대로 기록한다 —
    서빙이 quest에서 유도한 revision을 팩토리에 넘겼는지를 테스트가 직접 본다.
    `persona_for`는 이제 characterId가 아니라 **persona revision**으로 조회한다.
    """

    def __init__(
        self,
        pipeline: ScriptedPipeline | None = None,
        *,
        by_chapter: dict[str, ScriptedPipeline] | None = None,
        persona: object = "STUB_PERSONA",
        # Task W2: `PipelineFactory`'s user-profile-name seam. Defaults to `None`
        # so every pre-existing call site (none of which know about this feature)
        # keeps building `DialoguePromptInput(user_display_name=None)` — byte-
        # identical to before this parameter existed.
        user_display_name: object = None,
        personas_by_revision: dict[str, object] | None = None,
    ) -> None:
        self.persona = persona
        self.user_display_name = user_display_name
        self._personas_by_revision = dict(personas_by_revision or {})
        self._default_pipeline = pipeline
        self._by_chapter = by_chapter or {}
        self.make_calls: list[dict] = []

    def persona_for(self, persona_revision: str):
        return self._personas_by_revision.get(persona_revision, self.persona)

    def make(
        self,
        *,
        persona_revision: str,
        profile_revision: str,
        chapter_id: str,
        assets,
        prior_archives: tuple,
        contract=None,
        chapter_definition=None,
        prompt_bundle=None,
        required_predecessors=None,
    ):
        self.make_calls.append(
            {
                "persona_revision": persona_revision,
                "profile_revision": profile_revision,
                "chapter_id": chapter_id,
                "assets": assets,
                "prior_archives": prior_archives,
                "contract": contract,
                "chapter_definition": chapter_definition,
                "prompt_bundle": prompt_bundle,
            }
        )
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


def option_selected(candidate_id: str, evidence: str) -> TopicEventCandidate:
    """An `OPTION_SELECTED` topic event candidate — the user (not the character)
    picks one of the chapter's offered activity candidates. `evidence` must be an
    exact substring of that turn's *user* message (the topic engine enforces this
    for `OPTION_SELECTED` specifically, unlike every other kind)."""

    return TopicEventCandidate(
        activity=TopicActivity.MUSICAL,
        kind=TopicEventKind.OPTION_SELECTED,
        actor=TopicActor.USER,
        evidence=evidence,
        candidate_id=candidate_id,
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


def final_dialogue_stage_failure() -> SplitOutputInvalidAfterRepair:
    return SplitOutputInvalidAfterRepair(
        operation_name="generate-final-dialogue",
        first_codes=("SOME_CODE",),
        second_codes=("SOME_CODE",),
    )


# C1 fix-wave regression: the Gemini adapter raises `AuthorClientError` subclasses
# (429/timeout/connection/5xx — see `adapters/llm/gemini_openai_compatible.py`) for
# transport failures, distinct from `SplitOutputInvalidAfterRepair` (a validated-but-
# invalid payload after one repair attempt). Before this fix, `RunStore` caught
# only `SplitOutputInvalidAfterRepair` at all three generation call sites, so a
# transport error propagated as a raw exception instead of the same
# `GenerationFailure` compensation path. `ScriptedPipeline._consume` raises
# whatever `BaseException` instance is scripted, so these stand in for the client
# call the real `ChapterModelPipeline` would have made.
def dialogue_transport_failure() -> AuthorClientError:
    return AuthorClientError("gemini request timed out")


def assessment_transport_failure() -> AuthorClientError:
    return AuthorClientError("gemini request timed out")


def final_dialogue_transport_failure() -> AuthorClientError:
    return AuthorClientError("gemini request timed out")


def test_normal_turn_commits_generated_dialogue() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("저도 그 생각 자주 해요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    with pytest.raises(GenerationFailure) as excinfo:
        store.send_message(run_id, "안녕하세요.")
    assert excinfo.value.stage == "DIALOGUE"
    assert excinfo.value.turn_unchanged is True

    unchanged = store.get(run_id)
    assert unchanged["messages"] == [
        {"turnNo": 0, "role": "character", "text": CHAPTER_OPENING_LINE}
    ]
    assert unchanged["turn"]["used"] == 0

    dto = store.send_message(run_id, "안녕하세요.")
    assert dto["characterDialogue"] == "다시 말씀해 주실래요?"
    assert dto["turn"]["used"] == 1


def test_dialogue_transport_error_leaves_state_unchanged_and_recovers_on_retry() -> None:
    """C1: a provider transport error (`AuthorClientError`) at the dialogue call
    site must get the exact same compensation as a repair-exhaustion failure —
    nothing committed, `GenerationFailure(stage="DIALOGUE", turn_unchanged=True)`
    — and a resend must fully recover."""
    pipeline = ScriptedPipeline(
        dialogue_script=[dialogue_transport_failure(), StubDialogue("다시 말씀해 주실래요?")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    with pytest.raises(GenerationFailure) as excinfo:
        store.send_message(run_id, "안녕하세요.")
    assert excinfo.value.stage == "DIALOGUE"
    assert excinfo.value.turn_unchanged is True
    assert isinstance(excinfo.value.__cause__, AuthorClientError)

    unchanged = store.get(run_id)
    assert unchanged["messages"] == [
        {"turnNo": 0, "role": "character", "text": CHAPTER_OPENING_LINE}
    ]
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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    with pytest.raises(GenerationFailure) as excinfo:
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
    assert dto["messages"][0] == {
        "turnNo": 0,
        "role": "character",
        "text": CHAPTER_OPENING_LINE,
    }
    assert dto["messages"][2] == {"turnNo": 1, "role": "character", "text": "첫 번째 대사입니다."}
    assert dto["messages"][4] == {"turnNo": 2, "role": "character", "text": "두 번째 대사입니다."}


def test_assessment_transport_error_then_retry_on_next_send() -> None:
    """C1: a provider transport error at the assessment call site must record a
    `PendingAssessment` (the dialogue turn is already committed and must not be
    rolled back) and recover fully once retried — `assessedThroughTurn` catches
    up exactly like the repair-exhaustion case."""
    pipeline = ScriptedPipeline(
        dialogue_script=[
            StubDialogue("첫 번째 대사입니다."),
            StubDialogue("두 번째 대사입니다."),
        ],
        assess_script=[
            assessment_transport_failure(),
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
            StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
        ],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    with pytest.raises(GenerationFailure) as excinfo:
        store.send_message(run_id, "첫 메시지입니다.")
    assert excinfo.value.stage == "ASSESSMENT"
    assert excinfo.value.turn_unchanged is False
    assert isinstance(excinfo.value.__cause__, AuthorClientError)

    # dialogue turn 1 is already committed even though assessment failed
    mid = store.get(run_id)
    assert mid["turn"]["used"] == 1
    assert mid["debug"]["assessedThroughTurn"] == 0
    assert mid["debug"]["pendingAssessmentTurns"] == [1]

    dto = store.send_message(run_id, "두 번째 메시지입니다.")

    assert dto["turn"]["used"] == 2
    assert dto["debug"]["assessedThroughTurn"] == 2
    assert dto["debug"]["pendingAssessmentTurns"] == []
    assert dto["messages"][0] == {
        "turnNo": 0,
        "role": "character",
        "text": CHAPTER_OPENING_LINE,
    }
    assert dto["messages"][2] == {"turnNo": 1, "role": "character", "text": "첫 번째 대사입니다."}
    assert dto["messages"][4] == {"turnNo": 2, "role": "character", "text": "두 번째 대사입니다."}


class _FlakyRecordRepository:
    """포트 위임 래퍼 — `record_assessment`를 처음 한 번만 저장 실패시킨다."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.failures = 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def record_assessment(self, run_id, *, turn_no, before, after):
        if self.failures == 0:
            self.failures += 1
            raise ChapterRepositoryError("simulated storage failure")
        return self._inner.record_assessment(
            run_id, turn_no=turn_no, before=before, after=after
        )


def test_assessment_persistence_failure_does_not_claim_the_turn_is_unchanged() -> None:
    """인라인 모드에서 커밋 **뒤** 저장이 실패해도 턴은 이미 durable하다.

    수정 전에는 `ChapterRepositoryError`가 앱의 `(ValueError, RuntimeError)` 핸들러로 떨어져
    `turnUnchanged: true`인 400이 됐고(턴은 커밋돼 있으므로 거짓), pending 마커도 남지 않아
    그 턴의 assessment는 그대로 유실됐다. 지금은 provider 실패와 같은 복구다 —
    `GenerationFailure(turn_unchanged=False)`(앱에서 502)와 다음 send에서의 재시도.
    """

    pipeline = ScriptedPipeline(
        dialogue_script=[
            StubDialogue("첫 번째 대사입니다."),
            StubDialogue("두 번째 대사입니다."),
        ],
        assess_script=[
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
            StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
        ],
    )
    repository = _FlakyRecordRepository(InMemoryChapterRunRepository())
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline), repository=repository
    )
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    with pytest.raises(GenerationFailure) as excinfo:
        store.send_message(run_id, "첫 메시지입니다.")
    assert excinfo.value.stage == "ASSESSMENT_PERSISTENCE"
    # 앱의 502 매핑이 이 값을 그대로 싣는다 — 400 핸들러의 하드코딩된 true가 아니다.
    assert excinfo.value.turn_unchanged is False
    assert isinstance(excinfo.value.__cause__, ChapterRepositoryError)
    assert repository.failures == 1

    # 대사 턴은 커밋된 채 남아 있고, 그 턴은 재시도 대상으로 표시돼 있다.
    mid = store.get(run_id)
    assert mid["turn"]["used"] == 1
    assert mid["debug"]["assessedThroughTurn"] == 0
    assert mid["debug"]["pendingAssessmentTurns"] == [1]

    dto = store.send_message(run_id, "두 번째 메시지입니다.")

    assert dto["turn"]["used"] == 2
    assert dto["debug"]["assessedThroughTurn"] == 2
    assert dto["debug"]["pendingAssessmentTurns"] == []


def test_assessment_failure_on_last_turn_settles_on_retry() -> None:
    """Regression: turn-limit exhaustion sets the chapter RESOLVING at commit time
    (before assessment runs). If assessment for that exact last turn fails and only
    catches up on a later retry, nothing else drives `settle()` afterward — the
    caller's own next message hits CHAPTER_NOT_ACTIVE once status leaves ACTIVE. The
    retry itself must settle a no-proposal exhausted chapter, or it is stuck in
    RESOLVING forever."""
    from tests.content_contracts import chapter_contract

    turn_limit = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE").turn_limit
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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    for n in range(1, turn_limit):
        store.send_message(run_id, f"메시지 {n}.")

    with pytest.raises(GenerationFailure) as excinfo:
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


def test_assessment_transport_error_on_last_turn_settles_on_retry() -> None:
    """C1: same last-turn regression as
    `test_assessment_failure_on_last_turn_settles_on_retry`, but the failure on
    the exhausted turn is a provider transport error, not a repair-exhaustion
    validation failure. Turn-limit exhaustion sets the chapter RESOLVING at
    commit time (before assessment runs); if the assessment for that exact last
    turn fails with `AuthorClientError` and only catches up on a later retry,
    the retry itself must still settle the no-proposal exhausted chapter — the
    `settle()` call at the turn-limit HOLD path (reached only after a
    *successful* assess_turn + submit_assessment) is otherwise never reached
    and the run would be stuck in RESOLVING forever."""
    from tests.content_contracts import chapter_contract

    turn_limit = chapter_contract("han-seoyun", "FIRST_MEETING_CAFE").turn_limit

    dialogue_script: list[object] = [StubDialogue(f"대사 {n}.") for n in range(1, turn_limit + 1)]
    assess_script: list[object] = [
        StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY))
        for _ in range(turn_limit - 1)
    ]
    assess_script.append(assessment_transport_failure())
    assess_script.append(
        StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST))
    )
    pipeline = ScriptedPipeline(dialogue_script=dialogue_script, assess_script=assess_script)
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]

    for n in range(1, turn_limit):
        store.send_message(run_id, f"메시지 {n}.")

    with pytest.raises(GenerationFailure) as excinfo:
        store.send_message(run_id, f"메시지 {turn_limit}.")
    assert excinfo.value.stage == "ASSESSMENT"
    assert isinstance(excinfo.value.__cause__, AuthorClientError)

    mid = store.get(run_id)
    assert mid["chapter"]["status"] == "RESOLVING"
    assert mid["settlement"] is None

    with pytest.raises(PermissionError):
        # The retry (for turn `turn_limit`'s assessment) settles the chapter as
        # part of this call; this call's own new message is then rejected since
        # the chapter is no longer ACTIVE.
        store.send_message(run_id, "아무 메시지.")

    settled = store.get(run_id)
    assert settled["chapter"]["status"] == "COMPLETED"
    assert settled["settlement"] is not None


def test_prior_archives_flow_into_prompt_input() -> None:
    # Setup requirement (since the store persists runs): carryover needs a **settled
    # PASS predecessor**, so ch1 is played to a real PASS here instead of having its
    # `pass_archive` fabricated on a live ACTIVE run. A quest session may hold only one
    # open (ACTIVE/RESOLVING) run — the lineage occupancy rule the persistence schema
    # enforces (`uq_chapter_runs_open`) — so opening ch2 while ch1 is still ACTIVE is
    # rejected outright, and an archive on a non-COMPLETED run is a state production
    # can never reach anyway.
    pipeline_ch1 = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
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
    store = RunStore(pipeline_factory=factory)

    ch1 = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    for message in _CH1_PASS_MESSAGES:
        store.send_message(ch1["runId"], message)
    assert store.send_message(ch1["runId"], _CH1_PASS_PROPOSAL)["settlement"]["outcome"] == (
        "PASS"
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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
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
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()))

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
    store = RunStore(pipeline_factory=factory)

    seed_chapter_unlock(store, "han-seoyun", "FIRST_DATE_MUSICAL")
    ch2 = store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")
    # A user/character now has one canonical ACTIVE playthrough. Keep this focused
    # prompt-wiring test independent by opening ch3 as another owner rather than
    # creating a second concurrent lineage for the same owner.
    seed_chapter_unlock(store, "han-seoyun", "SOME_DATE_YAJANG", user_id="ch3-user")
    ch3 = store.create(
        character_id="han-seoyun", chapter_id="SOME_DATE_YAJANG", user_id="ch3-user"
    )

    store.send_message(ch2["runId"], "오늘 즐거웠어요.")
    store.send_message(ch3["runId"], "여기 분위기 좋네요.", user_id="ch3-user")

    assert pipeline_ch2.dialogue_prompt_inputs[0].meeting_context is None
    assert pipeline_ch3.dialogue_prompt_inputs[0].meeting_context is None


# ---------------------------------------------------------------------------
# Task 5 — ch2 beat resolution + real final dialogue wiring
# ---------------------------------------------------------------------------

_CH2_BEAT_DIALOGUE_SCRIPT = [StubDialogue(f"대사 {n}입니다.") for n in range(1, 6)]


def test_ch2_beat_turn_passes_variant_to_dialogue() -> None:
    """A projected `OPTION_SELECTED` within the beat's selection window (turns
    1-4) pins `WITH_SELECTION` and the selected candidate for turn 5's dialogue
    call — `first_date_contract()`'s `SHOW_BEGINS` beat triggers at response 5."""
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH2_BEAT_DIALOGUE_SCRIPT),
        assess_script=[
            StubAssessment(simple_assessment()),
            StubAssessment(simple_assessment()),
            StubAssessment(simple_assessment()),
            StubAssessment(
                simple_assessment(topics=(option_selected("glass-city", "유리 도시"),))
            ),
            StubAssessment(simple_assessment()),
        ],
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(by_chapter={"FIRST_DATE_MUSICAL": pipeline})
    )
    seed_chapter_unlock(store, "han-seoyun", "FIRST_DATE_MUSICAL")
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")
    run_id = run["runId"]

    store.send_message(run_id, "메시지 1입니다.")
    store.send_message(run_id, "메시지 2입니다.")
    store.send_message(run_id, "메시지 3입니다.")
    store.send_message(run_id, "저는 유리 도시가 더 끌려요.")

    store.send_message(run_id, "메시지 5입니다.")

    assert len(pipeline.dialogue_kwargs) == 5
    assert pipeline.dialogue_kwargs[4]["beat_variant"] == "WITH_SELECTION"
    assert pipeline.dialogue_kwargs[4]["todays_activity"].candidate_id == "glass-city"
    # non-beat turns pass no variant/activity
    for kwargs in pipeline.dialogue_kwargs[:4]:
        assert kwargs["beat_variant"] is None
        assert kwargs["todays_activity"] is None


def test_ch2_beat_turn_without_selection_defaults_to_default_pick() -> None:
    """No `OPTION_SELECTED` projected by the selection window's end pins
    `DEFAULT_PICK` and the chapter's default activity candidate."""
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH2_BEAT_DIALOGUE_SCRIPT),
        assess_script=[StubAssessment(simple_assessment()) for _ in range(5)],
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(by_chapter={"FIRST_DATE_MUSICAL": pipeline})
    )
    seed_chapter_unlock(store, "han-seoyun", "FIRST_DATE_MUSICAL")
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")
    run_id = run["runId"]

    for message in ("메시지 1입니다.", "메시지 2입니다.", "메시지 3입니다.", "메시지 4입니다."):
        store.send_message(run_id, message)

    store.send_message(run_id, "메시지 5입니다.")

    assert pipeline.dialogue_kwargs[4]["beat_variant"] == "DEFAULT_PICK"
    assert pipeline.dialogue_kwargs[4]["todays_activity"].candidate_id == "moonlight-library"


_CH1_PASS_DIALOGUE_SCRIPT = [
    StubDialogue("아, 그런 생각 자주 해요."),
    StubDialogue("조금 더 이야기해 볼래요?"),
    StubDialogue("저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."),
    StubDialogue("계속해 주실래요?"),
]
_CH1_PASS_ASSESS_SCRIPT = [
    StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
    StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
    StubAssessment(
        simple_assessment(
            "RESPECTFUL_CURIOSITY",
            RelationshipAxis.FAMILIARITY,
            topics=(musical_preference_disclosed("뮤지컬을 자주 보러 가요"),),
        )
    ),
    StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
]
_CH1_PASS_MESSAGES = (
    "안녕하세요, 만나서 반가워요.",
    "저는 평소에 조용한 카페에서 책 읽는 걸 즐기는 편이에요.",
    "이 동네에는 자주 오시는 편인가요?",
    "저는 주말마다 이 근처를 산책하곤 해요.",
)
_CH1_PASS_PROPOSAL = "다음에 같이 뮤지컬 보러 가실래요?"


def test_product_message_path_keeps_terminal_sounding_text_as_streamed_chat() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("그 제안은 조금 더 이야기해 보고 싶어요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    sentences: list[str] = []

    dto = store.send_message(
        run["runId"],
        _CH1_PASS_PROPOSAL,
        allow_terminal_route=False,
        on_sentence=sentences.append,
    )

    assert dto["debug"]["route"] == "NORMAL_CHAT"
    assert dto["evaluation"]["phase"] == "IN_PROGRESS"
    assert sentences == ["그 제안은 조금 더 이야기해 보고 싶어요."]


def test_one_click_finalize_authors_user_line_then_settles_and_replies() -> None:
    generated_user_line = "혹시 다음 주에 저와 뮤지컬 같이 보러 가실래요?"
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        user_final_script=[StubUserFinalMessage(generated_user_line)],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run["runId"], message)

    dto = store.finalize(run["runId"], client_action_id="final-action-1")

    assert dto["userFinalMessage"] == generated_user_line
    assert dto["messages"][-2:] == [
        {"turnNo": 5, "role": "user", "text": generated_user_line},
        {
            "turnNo": 5,
            "role": "character",
            "text": "좋아요. 작품이랑 일정은 맞춰 봐요.",
        },
    ]
    assert dto["settlement"]["outcome"] == "PASS"
    assert pipeline.user_final_calls[0]["terminal_action"].value == "USER_PROPOSE_ACTIVITY"
    assert len(pipeline.assess_prompt_inputs) == len(_CH1_PASS_MESSAGES)

    replay = store.finalize(run["runId"], client_action_id="final-action-1")
    assert replay["userFinalMessage"] == generated_user_line
    assert len(pipeline.user_final_calls) == 1
    assert len(pipeline.final_prompt_inputs) == 1


def test_final_pass_uses_engine_pinned_act() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run_id, message)

    dto = store.send_message(run_id, _CH1_PASS_PROPOSAL)

    assert dto["settlement"]["outcome"] == "PASS"
    assert dto["settlement"]["requiredCharacterAct"] == "ACCEPT_WITH_CONDITION"
    assert dto["unlockedChapterId"] == "FIRST_DATE_MUSICAL"
    assert dto["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요."

    assert len(pipeline.final_prompt_inputs) == 1
    final_input = pipeline.final_prompt_inputs[0]
    assert final_input.required_character_act.value == "ACCEPT_WITH_CONDITION"
    assert final_input.outcome.value == "PASS"
    assert final_input.user_proposal == _CH1_PASS_PROPOSAL

    rec = store._runs[run_id]
    assert rec.pass_archive is not None
    assert rec.pass_archive.messages[-1].content == "좋아요. 작품이랑 일정은 맞춰 봐요."


def test_final_dialogue_failure_is_retryable() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[
            final_dialogue_stage_failure(),
            StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요."),
        ],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run_id, message)

    with pytest.raises(GenerationFailure) as excinfo:
        store.send_message(run_id, _CH1_PASS_PROPOSAL)
    assert excinfo.value.stage == "FINAL_DIALOGUE"
    assert excinfo.value.turn_unchanged is False

    rec = store._runs[run_id]
    assert rec.pending_final is True
    assert rec.snapshot.status.value == "RESOLVING"
    assert rec.snapshot.final_proposal is not None
    assert rec.snapshot.final_proposal.user_message == _CH1_PASS_PROPOSAL

    # Re-sending ANY message retries only the final generation — no new proposal
    # routing, no double `begin_final_proposal`.
    dto = store.send_message(run_id, "아무 말이나 보내도 재시도만 일어난다")

    assert dto["settlement"]["outcome"] == "PASS"
    assert dto["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요."
    assert rec.pending_final is False
    assert rec.pass_archive is not None
    # the retried call used the ORIGINAL proposal message, not the retry message
    assert pipeline.final_prompt_inputs[-1].user_proposal == _CH1_PASS_PROPOSAL
    assert len(pipeline.final_prompt_inputs) == 2


def test_final_dialogue_transport_error_is_retryable() -> None:
    """C1: a provider transport error at the final-dialogue call site must get
    the same compensation as repair exhaustion — `rec.pending_final = True`
    before raising, settlement (PASS) already committed — and a retry with ANY
    message must complete the run AND build `pass_archive`. Reproduces the
    reviewer's case (B): before this fix, the settlement was PASS but
    `pending_final` was never set, so status stayed RESOLVING forever
    (`CHAPTER_NOT_ACTIVE` 409 on every subsequent call, no `pass_archive`)."""
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[
            final_dialogue_transport_failure(),
            StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요."),
        ],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run_id, message)

    with pytest.raises(GenerationFailure) as excinfo:
        store.send_message(run_id, _CH1_PASS_PROPOSAL)
    assert excinfo.value.stage == "FINAL_DIALOGUE"
    assert excinfo.value.turn_unchanged is False
    assert isinstance(excinfo.value.__cause__, AuthorClientError)

    rec = store._runs[run_id]
    assert rec.pending_final is True
    assert rec.snapshot.status.value == "RESOLVING"
    assert rec.snapshot.final_proposal is not None
    assert rec.snapshot.final_proposal.user_message == _CH1_PASS_PROPOSAL

    # Re-sending ANY message retries only the final generation — no new proposal
    # routing, no double `begin_final_proposal`, no `CHAPTER_NOT_ACTIVE` 409.
    dto = store.send_message(run_id, "아무 말이나 보내도 재시도만 일어난다")

    assert dto["settlement"]["outcome"] == "PASS"
    assert dto["characterDialogue"] == "좋아요. 작품이랑 일정은 맞춰 봐요."
    assert rec.pending_final is False
    assert rec.pass_archive is not None
    assert pipeline.final_prompt_inputs[-1].user_proposal == _CH1_PASS_PROPOSAL
    assert len(pipeline.final_prompt_inputs) == 2


def _fake_settlement(required_character_act: ObjectiveAct) -> FinalSettlementDecision:
    outcome = {
        ObjectiveAct.ACCEPT: ChapterOutcome.PASS,
        ObjectiveAct.ACCEPT_WITH_CONDITION: ChapterOutcome.PASS,
        ObjectiveAct.DEFER: ChapterOutcome.HOLD,
        ObjectiveAct.DECLINE: ChapterOutcome.FAIL,
    }[required_character_act]
    metrics = FinalSettlementMetrics(
        positive_meaningful_turns=4,
        distinct_positive_reasons=("RESPECTFUL_CURIOSITY", "THOUGHTFUL_SELF_DISCLOSURE"),
        prerequisite_disclosed=True,
        terminal_blockers=(),
        proposal_present=True,
        assessed_through_turn=4,
        settlement_cutoff_turn=4,
        evidence_ledger_digest="digest",
        topic_ledger_digest="digest",
    )
    return FinalSettlementDecision(
        outcome=outcome,
        required_character_act=required_character_act,
        reason_codes=("SOME_REASON_CODE",),
        metrics=metrics,
        completion_action=ChapterCompletionAction.ADVANCE_TO_NEXT_CHAPTER,
        target_stage=None,
        next_chapter_id=None,
        rule_set_version="test-rule-set",
        metric_catalog_version="test-metric-catalog",
        digest="digest",
    )


@pytest.mark.parametrize(
    "act",
    [ObjectiveAct.ACCEPT_WITH_CONDITION, ObjectiveAct.DEFER, ObjectiveAct.DECLINE],
)
def test_response_context_matches_evaluation_source_ch1(act: ObjectiveAct) -> None:
    """`response_context("FIRST_MEETING_CAFE", ...)` must be byte-identical to
    `evaluation.split_chapter_live._response_context` — the evaluation module is
    imported here, in a test, only; `poc_api` runtime code must never import it."""
    from relationship_quest_chat.application.run_support import response_context
    from relationship_quest_chat.evaluation.split_chapter_live import (
        _response_context as ch1_evaluation_response_context,
    )

    settlement = _fake_settlement(act)

    assert response_context(
        "FIRST_MEETING_CAFE", settlement
    ) == ch1_evaluation_response_context(settlement)


@pytest.mark.parametrize(
    "act",
    [ObjectiveAct.ACCEPT, ObjectiveAct.DEFER, ObjectiveAct.DECLINE],
)
def test_response_context_matches_evaluation_source_ch2(act: ObjectiveAct) -> None:
    """`response_context("FIRST_DATE_MUSICAL", ...)` must be byte-identical to
    ch2's own evaluation dict `_FIRST_DATE_RESPONSE_CONTEXTS`
    (`evaluation/first_date_chapter_live.py:61-73`), keyed ACCEPT/DEFER/DECLINE — not
    ch1's ACCEPT_WITH_CONDITION/DEFER/DECLINE dict, which has no ACCEPT entry even
    though ACCEPT is ch2's `pass_act` (`domain/chapter/contract.py:154`)."""
    from relationship_quest_chat.application.run_support import response_context
    from relationship_quest_chat.evaluation.first_date_chapter_live import (
        _FIRST_DATE_RESPONSE_CONTEXTS,
    )

    settlement = _fake_settlement(act)

    assert response_context("FIRST_DATE_MUSICAL", settlement) == (
        _FIRST_DATE_RESPONSE_CONTEXTS[act]
    )


@pytest.mark.parametrize(
    "act",
    [ObjectiveAct.ACCEPT, ObjectiveAct.DEFER, ObjectiveAct.DECLINE],
)
def test_response_context_matches_evaluation_source_ch3(act: ObjectiveAct) -> None:
    """`response_context("SOME_DATE_YAJANG", ...)` must be byte-identical to
    ch3's own evaluation dict `_SOME_DATE_RESPONSE_CONTEXTS`
    (`evaluation/some_date_chapter_live.py:53-65`) — ch3 does NOT share ch2's dict;
    it has its own genuine (differently worded) source, confirmed by reading both
    modules directly."""
    from relationship_quest_chat.application.run_support import response_context
    from relationship_quest_chat.evaluation.some_date_chapter_live import (
        _SOME_DATE_RESPONSE_CONTEXTS,
    )

    settlement = _fake_settlement(act)

    assert response_context("SOME_DATE_YAJANG", settlement) == (
        _SOME_DATE_RESPONSE_CONTEXTS[act]
    )


def test_ch2_real_pass_final_completes_with_engine_pinned_act() -> None:
    """Regression coverage for the review-found KeyError: a real ch2 run driven all
    the way to a PASS final proposal must resolve response context via ch2's own
    ACCEPT-keyed dict (ch1's dict has no ACCEPT entry), complete with the
    engine-pinned `ACCEPT` act, and build a PASS archive — end to end through
    `RunStore`, not just the isolated parity check above."""
    affection_dialogue = "사실 저도 마음이 있었어요. 그런 얘기 잘 안 하는데."
    pipeline = ScriptedPipeline(
        dialogue_script=[
            StubDialogue("네, 저도 그렇게 생각해요."),
            StubDialogue(affection_dialogue),
            StubDialogue("그 말, 다시 듣고 싶어요."),
            StubDialogue("저도 비슷한 생각을 자주 해요."),
            StubDialogue("곧 시작하나 봐요."),
        ],
        assess_script=[
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
            StubAssessment(
                simple_assessment(
                    "THOUGHTFUL_SELF_DISCLOSURE",
                    RelationshipAxis.TRUST,
                    topics=(
                        TopicEventCandidate(
                            activity=TopicActivity.MUSICAL,
                            kind=TopicEventKind.AFFECTION_DISCLOSED,
                            actor=TopicActor.CHARACTER,
                            evidence="마음이 있었어요",
                        ),
                    ),
                )
            ),
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
            StubAssessment(simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)),
            StubAssessment(simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)),
        ],
        final_script=[StubDialogue("저도 그래요. 앞으로 더 자주 봐요.")],
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(by_chapter={"FIRST_DATE_MUSICAL": pipeline})
    )
    seed_chapter_unlock(store, "han-seoyun", "FIRST_DATE_MUSICAL")
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_DATE_MUSICAL")
    run_id = run["runId"]

    # 5 normal turns — turn 5 is ch2's SHOW_BEGINS beat trigger, and the confirm
    # proposal at turn 6 clears the phase gate (`max_proposal_turn=5` requires the
    # proposal turn to be > 5).
    for message in (
        "안녕하세요, 오늘 기대돼요.",
        "저도 궁금한 게 많아요.",
        "공연 시작 전에 커피 한 잔 할까요?",
        "저는 이런 분위기가 좋아요.",
        "곧 시작하나 봐요.",
    ):
        store.send_message(run_id, message)

    dto = store.send_message(run_id, "서윤 씨가 좋아요. 앞으로 더 자주 봐요.")

    assert dto["settlement"]["outcome"] == "PASS"
    assert dto["settlement"]["requiredCharacterAct"] == "ACCEPT"
    assert dto["characterDialogue"] == "저도 그래요. 앞으로 더 자주 봐요."

    rec = store._runs[run_id]
    assert rec.pass_archive is not None


# ---------------------------------------------------------------------------
# Task W2 — writer r5-v2 register + POC placeholder user profile name: the store
# must thread `pipeline_factory.user_display_name` into every dialogue/final
# `PromptInput` it builds, not just hold the value on the factory unread.
# ---------------------------------------------------------------------------


def test_dialogue_prompt_input_carries_pipeline_factory_user_display_name() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("반가워요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline, user_display_name="차성우")
    )
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    store.send_message(run["runId"], "안녕하세요.")

    assert pipeline.dialogue_prompt_inputs[0].user_display_name == "차성우"


def test_dialogue_prompt_input_user_display_name_is_none_when_factory_has_none() -> None:
    """Invariance pin: a factory double that never sets the field (every
    pre-existing test in this module) keeps building a `None`-named prompt input —
    the pre-W2 default, unchanged."""
    pipeline = ScriptedPipeline(
        dialogue_script=[StubDialogue("반가워요.")],
        assess_script=[StubAssessment(simple_assessment())],
    )
    store = RunStore(pipeline_factory=ScriptedPipelineFactory(pipeline))
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")

    store.send_message(run["runId"], "안녕하세요.")

    assert pipeline.dialogue_prompt_inputs[0].user_display_name is None


def test_final_prompt_input_carries_pipeline_factory_user_display_name() -> None:
    pipeline = ScriptedPipeline(
        dialogue_script=list(_CH1_PASS_DIALOGUE_SCRIPT),
        assess_script=list(_CH1_PASS_ASSESS_SCRIPT),
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline, user_display_name="차성우")
    )
    run = store.create(character_id="han-seoyun", chapter_id="FIRST_MEETING_CAFE")
    run_id = run["runId"]
    for message in _CH1_PASS_MESSAGES:
        store.send_message(run_id, message)

    store.send_message(run_id, _CH1_PASS_PROPOSAL)

    assert pipeline.final_prompt_inputs[0].user_display_name == "차성우"
