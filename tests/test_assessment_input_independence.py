from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.adapters.http.service import RunStore, default_content_repository
from relationship_quest_chat.adapters.llm.stub import (
    StubStructuredAuthorClient,
    StubTextAuthorClient,
)
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.relationship.models import (
    Direction,
    ImpactProposal,
    Magnitude,
    RelationshipAxis,
)
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.ports.author import RoleClients
from tests.content_contracts import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.capacity_scenarios import verified_local_assessment_capacity

_RUN_ID = "assessment-input-independence"
_USER_ID = "assessment-input-user"
_TRANSCRIPT = (
    ("처음 뵙지만 편하게 이야기하고 싶어요.", "저도요. 천천히 이야기해 봐요."),
    ("저는 쉬는 날에는 책을 읽으며 보내요.", "어떤 책을 좋아하는지 궁금하네요."),
    ("요즘에는 산책하면서 생각을 정리해요.", "그런 시간이 꽤 소중하죠."),
)
_EMPTY_ASSESSMENT_PAYLOAD = {
    "schemaVersion": "turn-assessment-v1",
    "impacts": [],
    "flagCandidates": [],
    "blockerCandidates": [],
    "topicEventCandidates": [],
    "meaningful": False,
}


class _LocalRoleClients:
    """Provider factory whose requests stay in process and are available for comparison."""

    def __init__(self) -> None:
        self.dialogue = StubTextAuthorClient(line for _, line in _TRANSCRIPT)
        self.assessor = StubStructuredAuthorClient([_EMPTY_ASSESSMENT_PAYLOAD])
        self.final = StubStructuredAuthorClient([])

    def clients_for(self, *, prompt_bundle, generation_profile) -> RoleClients:
        return RoleClients(
            dialogue=self.dialogue,
            assessor=self.assessor,
            final=self.final,
            user_final=self.final,
        )


@dataclass(frozen=True, slots=True)
class _CompiledRequests:
    writer: object
    assessor: object
    relationship_state: object
    submissions: object


def _impact(
    *, axis: RelationshipAxis, reason_code: str, evidence: str
) -> TurnAssessment:
    return TurnAssessment(
        impacts=(
            ImpactProposal(
                axis=axis,
                direction=Direction.UP,
                magnitude=Magnitude.SMALL,
                reason_code=reason_code,
                evidence=evidence,
            ),
        )
    )


def _complete_earlier_assessments(
    repository: InMemoryChapterRunRepository,
    *,
    values: dict[int, TurnAssessment],
    completion_order: tuple[int, int],
) -> None:
    claimed = repository.claim_assessment_jobs(batch=2, lease_seconds=30.0)
    assert {job.turn_no for job in claimed} == {1, 2}
    by_turn = {job.turn_no: job for job in claimed}
    runtime = ChapterRuntime()
    persisted = repository.load_run(_RUN_ID, user_id=_USER_ID)
    assessment_contract = persisted.content.chapter.prompt_bundle.assessment
    assert assessment_contract is not None
    rules = RelationshipRuleSet.for_version(
        assessment_contract.relationship_rule_set_version
    )

    for turn_no in completion_order:
        job = by_turn[turn_no]
        before = repository.load_run(_RUN_ID, user_id=_USER_ID).snapshot
        after = runtime.submit_assessment(
            before,
            turn_no=turn_no,
            assessment=values[turn_no],
            relationship_rules=rules,
        )
        repository.record_claimed_assessment(
            _RUN_ID,
            turn_no=turn_no,
            before=before,
            after=after,
            claim_version=job.claim_version,
        )


def _compiled_requests_for(
    *, values: dict[int, TurnAssessment], completion_order: tuple[int, int]
) -> _CompiledRequests:
    repository = InMemoryChapterRunRepository()
    clients = _LocalRoleClients()
    pipeline_factory = PipelineFactory(clients)
    content_repository = default_content_repository()
    store = RunStore(
        repository=repository,
        content_repository=content_repository,
        pipeline_factory=pipeline_factory,
    )
    store.create(
        run_id=_RUN_ID,
        user_id=_USER_ID,
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
    )
    for user_message, _ in _TRANSCRIPT[:2]:
        store.send_message(_RUN_ID, user_message, user_id=_USER_ID)

    _complete_earlier_assessments(
        repository,
        values=values,
        completion_order=completion_order,
    )

    # Rehydrate as a separate API process would. This makes turn intake consume the
    # persisted assessment projection rather than the first store's cached snapshot.
    rehydrated = RunStore(
        repository=repository,
        content_repository=content_repository,
        pipeline_factory=pipeline_factory,
    )
    rehydrated.send_message(_RUN_ID, _TRANSCRIPT[2][0], user_id=_USER_ID)
    writer_request = clients.dialogue.requests[-1]

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=pipeline_factory,
        config=WorkerConfig(batch_size=1, max_in_flight=1),
    )
    assert worker.run_once() == 1
    assessor_request = clients.assessor.requests[-1]
    persisted = repository.load_run(_RUN_ID, user_id=_USER_ID)
    return _CompiledRequests(
        writer=writer_request,
        assessor=assessor_request,
        relationship_state=persisted.snapshot.state,
        submissions=persisted.snapshot.assessment_submissions[:2],
    )


def _arms() -> tuple[_CompiledRequests, _CompiledRequests]:
    first_user = _TRANSCRIPT[0][0]
    second_user = _TRANSCRIPT[1][0]
    projected_in_order = _compiled_requests_for(
        values={
            1: _impact(
                axis=RelationshipAxis.FAMILIARITY,
                reason_code="RESPECTFUL_CURIOSITY",
                evidence=first_user,
            ),
            2: TurnAssessment(),
        },
        completion_order=(1, 2),
    )
    completed_out_of_order = _compiled_requests_for(
        values={
            1: TurnAssessment(),
            2: _impact(
                axis=RelationshipAxis.TRUST,
                reason_code="THOUGHTFUL_SELF_DISCLOSURE",
                evidence=second_user,
            ),
        },
        completion_order=(2, 1),
    )
    assert projected_in_order.relationship_state != completed_out_of_order.relationship_state
    assert projected_in_order.submissions != completed_out_of_order.submissions
    return projected_in_order, completed_out_of_order


def test_compiled_writer_input_ignores_earlier_assessment_values_and_completion_order() -> None:
    """Adding aggregate assessment state to ordinary writer input would fail this test."""
    projected_in_order, completed_out_of_order = _arms()

    assert projected_in_order.writer == completed_out_of_order.writer


def test_compiled_assessor_input_ignores_earlier_assessment_values_and_completion_order() -> None:
    """Adding aggregate assessment state to a committed turn's input would fail this test."""
    projected_in_order, completed_out_of_order = _arms()

    assert projected_in_order.assessor == completed_out_of_order.assessor


def test_local_capacity_probe_bounds_calls_and_refills_around_a_long_first_job() -> None:
    """Removing the vacant-slot refill or K bound would fail this local scheduler probe."""
    report = verified_local_assessment_capacity(jobs=12, max_in_flight=3)

    assert report.throughput_jobs_per_second > 0
    assert report.completion_latency.max_ms >= report.completion_latency.p50_ms
    assert report.provider_timing.max_ms >= report.provider_timing.p50_ms
    assert report.persistence_timing.max_ms >= report.persistence_timing.p50_ms
