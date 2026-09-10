"""`ChapterModelPipeline`/`PipelineFactory` test doubles and the scripted ch1 PASS."""

from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.application.chapter_generation import (
    SplitOutputInvalidAfterRepair,
)
from relationship_quest_chat.domain.assessment.models import TurnAssessment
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
from tests.support.assessment_drain import drain_store_assessments
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
)
from tests.support.uid_run_store import UidRunStore as RunStore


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

    @property
    def pipeline(self) -> ScriptedPipeline | None:
        """챕터별 스크립트를 쓰지 않는 테스트가 갈아끼우는 기본 파이프라인."""

        return self._default_pipeline

    @pipeline.setter
    def pipeline(self, value: ScriptedPipeline | None) -> None:
        self._default_pipeline = value

    def persona_for(self, persona_revision: str):
        return self._personas_by_revision.get(persona_revision, self.persona)

    def make(
        self,
        *,
        content,
        background: str | None = None,
    ):
        self.make_calls.append({"content": content, "background": background})
        chapter_key = content.chapter.definition.chapter_key
        if chapter_key in self._by_chapter:
            return self._by_chapter[chapter_key]
        if self._default_pipeline is None:
            raise AssertionError(f"no scripted pipeline registered for {chapter_key}")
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


def final_dialogue_stage_failure() -> SplitOutputInvalidAfterRepair:
    return SplitOutputInvalidAfterRepair(
        operation_name="generate-final-dialogue",
        first_codes=("SOME_CODE",),
        second_codes=("SOME_CODE",),
    )


def assessment_stage_failure() -> SplitOutputInvalidAfterRepair:
    """워커의 assessment 재시도 테스트가 쓰는 스크립트된 평가 단계 실패."""
    return SplitOutputInvalidAfterRepair(
        operation_name="assess-character-turn",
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


def final_dialogue_transport_failure() -> AuthorClientError:
    return AuthorClientError("gemini request timed out")


CH1_PASS_DIALOGUE_SCRIPT = [
    StubDialogue("아, 그런 생각 자주 해요."),
    StubDialogue("조금 더 이야기해 볼래요?"),
    StubDialogue("저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."),
    StubDialogue("계속해 주실래요?"),
]


CH1_PASS_ASSESS_SCRIPT = [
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


CH1_PASS_MESSAGES = (
    "안녕하세요, 만나서 반가워요.",
    "저는 평소에 조용한 카페에서 책 읽는 걸 즐기는 편이에요.",
    "이 동네에는 자주 오시는 편인가요?",
    "저는 주말마다 이 근처를 산책하곤 해요.",
)


CH1_PASS_PROPOSAL = "다음에 같이 뮤지컬 보러 가실래요?"


CH1_PASS_MUSICAL_LINE = "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."


def ch1_pass_pipeline() -> ScriptedPipeline:
    """대표 활성 캐릭터 ch1을 PASS까지 끌고 가는 결정론적 스크립트."""

    return ScriptedPipeline(
        dialogue_script=[
            StubDialogue("아, 그런 생각 자주 해요. 오늘은 날도 괜찮네요."),
            StubDialogue("음… 듣고 보니 그렇네요. 조금 더 이야기해 볼래요?"),
            StubDialogue(CH1_PASS_MUSICAL_LINE),
            StubDialogue("그 말, 의외로 마음에 남네요. 계속해 주실래요?"),
        ],
        assess_script=[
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
        ],
        final_script=[StubDialogue("좋아요. 작품이랑 일정은 맞춰 봐요.")],
    )


def store_for_ch1_pass() -> RunStore:
    return RunStore(pipeline_factory=ScriptedPipelineFactory(ch1_pass_pipeline()))


def pass_ch1_run(store: RunStore) -> dict:
    run = store.create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        meeting_context="ARRANGED_INTRODUCTION",
    )
    for message in CH1_PASS_MESSAGES:
        store.send_message(run["runId"], message)
    drain_store_assessments(store)
    final = store.send_message(run["runId"], "다음에 같이 뮤지컬 보러 가실래요?")
    assert final["settlement"] is not None
    assert final["settlement"]["outcome"] == "PASS", final["settlement"]
    return final


CH1_FINAL_LINE = "좋아요. 작품이랑 일정은 맞춰 봐요."


def ch1_pass_pipeline_with_user_final() -> ScriptedPipeline:
    """ch1 PASS를 결정론적으로 유도하는 스크립트(`tests/test_poc_carryover_lineage.py`와 같은 패턴).

    홀수 턴 RESPECTFUL_CURIOSITY/FAMILIARITY, 짝수 턴 THOUGHTFUL_SELF_DISCLOSURE/TRUST →
    4턴이면 positiveMeaningfulTurns>=4·distinctPositiveReasons>=2. 3턴째 캐릭터 대사가
    `CHARACTER_PREFERENCE_DISCLOSED:MUSICAL`을 실어 prerequisite까지 채운다.
    """

    return ScriptedPipeline(
        dialogue_script=[
            StubDialogue("아, 그런 생각 자주 해요. 오늘은 날도 괜찮네요."),
            StubDialogue("음… 듣고 보니 그렇네요. 조금 더 이야기해 볼래요?"),
            StubDialogue(CH1_PASS_MUSICAL_LINE),
            StubDialogue("그 말, 의외로 마음에 남네요. 계속해 주실래요?"),
        ],
        assess_script=[
            StubAssessment(
                simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
            ),
            StubAssessment(
                simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)
            ),
            StubAssessment(
                simple_assessment(
                    "RESPECTFUL_CURIOSITY",
                    RelationshipAxis.FAMILIARITY,
                    topics=(musical_preference_disclosed("뮤지컬을 자주 보러 가요"),),
                )
            ),
            StubAssessment(
                simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)
            ),
        ],
        user_final_script=[StubUserFinalMessage(CH1_PASS_PROPOSAL)],
        final_script=[StubDialogue(CH1_FINAL_LINE)],
    )
