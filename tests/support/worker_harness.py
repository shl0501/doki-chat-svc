"""Assessment worker harness: turn-keyed pipeline, store/worker builders."""

from __future__ import annotations

import time

from relationship_quest_chat.adapters.http.service import (
    RunStore,
)
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
)
from tests.support.scripted_pipeline import (
    ScriptedPipelineFactory,
    StubAssessment,
    StubDialogue,
    musical_preference_disclosed,
    simple_assessment,
)

WORKER_MUSICAL_LINE = "저는 뮤지컬을 자주 보러 가요. 같은 장면도 배우마다 달라서 재미있더라고요."


WORKER_FINAL_LINE = "좋아요. 작품이랑 일정은 맞춰 봐요."


WORKER_PROPOSAL = "다음에 같이 뮤지컬 보러 가실래요?"


# 4턴이면 ch1 PASS 조건(positive meaningful >= 4, distinct reasons >= 2, 3턴째 대사의
# CHARACTER_PREFERENCE_DISCLOSED:MUSICAL)을 정확히 채운다 —
# `tests/test_poc_store_persistence.py`의 PASS 스크립트와 같은 구성이다.
WORKER_TURNS: tuple[tuple[str, str], ...] = (
    ("안녕하세요, 만나서 반가워요.", "아, 그런 생각 자주 해요. 오늘은 날도 괜찮네요."),
    ("저는 조용한 카페에서 책 읽는 걸 즐겨요.", "음… 듣고 보니 그렇네요. 조금 더 이야기해 볼래요?"),
    ("요즘 공연은 자주 보시는 편인가요?", WORKER_MUSICAL_LINE),
    ("저는 주말마다 이 근처를 산책해요.", "그 말, 의외로 마음에 남네요. 계속해 주실래요?"),
)


class TurnKeyedPipeline:
    """`ChapterModelPipeline` 모양 더블 — 스크립트를 **순서**가 아니라 사용자 발화로 찾는다."""

    def __init__(
        self,
        *,
        dialogue: dict[str, str] | None = None,
        assessments: dict[str, object] | None = None,
        final_dialogue: str = WORKER_FINAL_LINE,
        assess_error: BaseException | None = None,
        relationship_rules: RelationshipRuleSet | None = None,
    ) -> None:
        # 실 파이프라인처럼 "이 run의 규칙표"를 노출한다. 기본은 v1 — 기존 스크립트가
        # 쓰는 8코드 그대로.
        self.relationship_rules = relationship_rules or RelationshipRuleSet.bootstrap()
        self._dialogue = dialogue or {user: line for user, line in WORKER_TURNS}
        self._assessments = assessments or default_assessments()
        self._final_dialogue = final_dialogue
        self._assess_error = assess_error
        self.assess_calls: list[object] = []
        self.dialogue_calls: list[object] = []
        self.dialogue_kwargs: list[dict[str, object]] = []
        self.final_calls: list[object] = []

    def generate_dialogue(self, *, persona, prompt_input, **kwargs):
        self.dialogue_calls.append(prompt_input)
        self.dialogue_kwargs.append(kwargs)
        return StubDialogue(self._dialogue[prompt_input.current_user_message])

    def assess_turn(self, *, persona, prompt_input, **kwargs):
        self.assess_calls.append(prompt_input)
        if self._assess_error is not None:
            raise self._assess_error
        return StubAssessment(self._assessments[prompt_input.current_user_message])

    def generate_final_dialogue(self, *, persona, prompt_input, **kwargs):
        self.final_calls.append(prompt_input)
        return StubDialogue(self._final_dialogue)


def default_assessments() -> dict[str, object]:
    users = [user for user, _ in WORKER_TURNS]
    return {
        users[0]: simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY),
        users[1]: simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
        users[2]: simple_assessment(
            "RESPECTFUL_CURIOSITY",
            RelationshipAxis.FAMILIARITY,
            topics=(musical_preference_disclosed("뮤지컬을 자주 보러 가요"),),
        ),
        users[3]: simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST),
    }


def assessment_store(
    repository,
    pipeline: TurnKeyedPipeline,
    *,
    final_barrier_timeout_seconds: float = 5.0,
    content_repository=None,
) -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        repository=repository,
        content_repository=content_repository,
        final_barrier_timeout_seconds=final_barrier_timeout_seconds,
    )


def assessment_worker(
    repository,
    pipeline: TurnKeyedPipeline,
    *,
    config: WorkerConfig | None = None,
    clock=time.time,
) -> AssessmentWorker:
    return AssessmentWorker(
        repository=repository,
        pipeline_factory=ScriptedPipelineFactory(pipeline),
        config=config or WorkerConfig(),
        clock=clock,
    )


def open_run(store: RunStore) -> str:
    created = store.create(character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID)
    return created["runId"]


def send_turns(store: RunStore, run_id: str, count: int) -> dict:
    dto: dict = {}
    for user_message, _ in WORKER_TURNS[:count]:
        dto = store.send_message(run_id, user_message)
    return dto


def open_runs(repository, pipeline, count):
    store = assessment_store(repository, pipeline)
    runs = []
    for index in range(count):
        owner = f"assessment-user-{index}"
        run = store.create(
            character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID, user_id=owner
        )["runId"]
        store.send_message(run, WORKER_TURNS[0][0], user_id=owner)
        runs.append(run)
    return runs
