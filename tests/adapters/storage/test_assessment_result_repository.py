from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.domain.relationship.rules import RelationshipRuleSet
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentBacklog,
    ChapterRepositoryError,
    ConflictingAssessment,
    StaleAssessmentClaim,
)
from tests.support.assessment_results import stored_assessment_result
from tests.support.clock import FakeClock
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.scripted_pipeline import simple_assessment
from tests.support.worker_harness import (
    WORKER_TURNS,
    TurnKeyedPipeline,
    assessment_store,
    open_run,
)


def _queued_run(repository, *, turns: int = 1):
    pipeline = TurnKeyedPipeline()
    store = assessment_store(repository, pipeline)
    run_id = open_run(store)
    for user_message, _ in WORKER_TURNS[:turns]:
        store.send_message(run_id, user_message)
    jobs = repository.claim_assessment_jobs(batch=turns, lease_seconds=30.0)
    assert {job.turn_no for job in jobs} == set(range(1, turns + 1))
    return store, run_id, {job.turn_no: job for job in jobs}


def _assessment(turn_no: int) -> TurnAssessment:
    if turn_no % 2:
        return simple_assessment("RESPECTFUL_CURIOSITY", RelationshipAxis.FAMILIARITY)
    return simple_assessment("THOUGHTFUL_SELF_DISCLOSURE", RelationshipAxis.TRUST)


def _project(persisted, results):
    snapshot = persisted.snapshot
    contract = persisted.content.chapter.prompt_bundle.assessment
    assert contract is not None
    rules = RelationshipRuleSet.for_version(contract.relationship_rule_set_version)
    runtime = ChapterRuntime()
    for result in results:
        if result.turn_no != snapshot.assessed_through_turn + 1:
            break
        snapshot = runtime.submit_assessment(
            snapshot,
            turn_no=result.turn_no,
            assessment=result.assessment,
            relationship_rules=rules,
        )
    return snapshot


def _store_result(repository, job, *, assessment=None):
    result = stored_assessment_result(
        repository,
        job,
        assessment or _assessment(job.turn_no),
        input_fingerprint=f"{job.turn_no:064x}",
    )
    committed = repository.store_claimed_assessment_result(
        job.run_id,
        result=result,
        claim_version=job.claim_version,
    )
    return result, committed


@pytest.mark.parametrize("abandon_before_store", [False, True])
def test_abandoned_run_retires_projection_work_without_applying_results(abandon_before_store):
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    store, run_id, jobs = _queued_run(repository)
    if abandon_before_store:
        store.abandon(run_id)
    result, _ = _store_result(repository, jobs[1])
    if not abandon_before_store:
        store.abandon(run_id)
    before = repository.load_run(run_id).snapshot

    def forbidden_projection(*args):
        pytest.fail("abandoned run must not apply relationship evidence")

    outcome = repository.project_assessment_results(run_id, projector=forbidden_projection)
    assert outcome is not None
    assert outcome.projected_turns == 0
    assert outcome.pending_gap is False
    assert repository.load_run(run_id).snapshot == before
    clock.advance(5)
    assert repository.pending_assessment_projection_runs(batch=1) == ()
    assert repository.store_claimed_assessment_result(
        run_id, result=result, claim_version=jobs[1].claim_version,
    ) is False


@pytest.mark.parametrize("fails", [False, True])
def test_projection_retry_delay_begins_after_the_attempt_finishes(fails):
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    _, run_id, jobs = _queued_run(repository, turns=2)
    _store_result(repository, jobs[2])

    def slow_attempt(persisted, results):
        clock.advance(5)
        if fails:
            raise RuntimeError("slow failed projection")
        return _project(persisted, results)

    if fails:
        with pytest.raises(RuntimeError, match="slow failed"):
            repository.project_assessment_results(run_id, projector=slow_attempt)
    else:
        outcome = repository.project_assessment_results(run_id, projector=slow_attempt)
        assert outcome.pending_gap is True
    assert repository.pending_assessment_projection_runs(batch=1) == ()
    clock.advance(1)
    assert repository.pending_assessment_projection_runs(batch=1) == (run_id,)


def test_raw_result_is_durable_without_becoming_the_public_snapshot() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    _, run_id, jobs = _queued_run(repository)

    _, committed = _store_result(repository, jobs[1])

    assert committed is True
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_stats() == (0, 0, None)
    assert repository.pending_assessment_count(run_id) == 1
    assert repository.pending_assessment_projection_runs(batch=1) == (run_id,)

    outcome = repository.project_assessment_results(run_id, projector=_project)

    assert outcome is not None
    assert outcome.assessed_through_turn == 1
    assert outcome.projected_turns == 1
    assert outcome.pending_gap is False
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 1
    assert repository.pending_assessment_count(run_id) == 0


def test_store_rejects_invalid_provenance_without_completing_the_claim() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    _, run_id, jobs = _queued_run(repository)
    valid = stored_assessment_result(repository, jobs[1], _assessment(1))
    invalid = replace(valid, input_fingerprint="not-a-sha256")

    with pytest.raises(ChapterRepositoryError):
        repository.store_claimed_assessment_result(
            run_id,
            result=invalid,
            claim_version=jobs[1].claim_version,
        )

    assert repository.pending_assessment_stats()[0] == 0
    assert repository.pending_assessment_count(run_id) == 1
    assert repository.store_claimed_assessment_result(
        run_id,
        result=valid,
        claim_version=jobs[1].claim_version,
    )


def test_exact_accepted_claim_replay_is_a_noop_but_conflicts_remain_visible() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    _, run_id, jobs = _queued_run(repository)
    result, _ = _store_result(repository, jobs[1])

    projected = repository.project_assessment_results(run_id, projector=_project)
    assert projected is not None and projected.assessed_through_turn == 1

    assert repository.store_claimed_assessment_result(
        run_id,
        result=result,
        claim_version=jobs[1].claim_version,
    ) is False
    assert repository.pending_assessment_projection_runs(batch=10) == ()

    with pytest.raises(ConflictingAssessment):
        repository.store_claimed_assessment_result(
            run_id,
            result=replace(result, assessment=TurnAssessment()),
            claim_version=jobs[1].claim_version,
        )
    with pytest.raises(StaleAssessmentClaim):
        repository.store_claimed_assessment_result(
            run_id,
            result=result,
            claim_version=jobs[1].claim_version + 1,
        )


def test_store_accepts_an_identical_legacy_projection_and_rejects_a_different_one() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    store = assessment_store(repository, TurnKeyedPipeline())
    run_id = open_run(store)
    store.send_message(run_id, WORKER_TURNS[0][0])
    before = repository.load_run(run_id).snapshot
    legacy_assessment = _assessment(1)
    after = ChapterRuntime().submit_assessment(
        before,
        turn_no=1,
        assessment=legacy_assessment,
        relationship_rules=RelationshipRuleSet.for_version(
            repository.load_run(run_id)
            .content.chapter.prompt_bundle.assessment.relationship_rule_set_version
        ),
    )
    repository.record_assessment(run_id, turn_no=1, before=before, after=after)
    job, = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)

    different = stored_assessment_result(repository, job, TurnAssessment())
    with pytest.raises(ConflictingAssessment):
        repository.store_claimed_assessment_result(
            run_id,
            result=different,
            claim_version=job.claim_version,
        )

    identical = stored_assessment_result(repository, job, legacy_assessment)
    assert repository.store_claimed_assessment_result(
        run_id,
        result=identical,
        claim_version=job.claim_version,
    )
    outcome = repository.project_assessment_results(run_id, projector=_project)
    assert outcome is not None
    assert outcome.projected_turns == 0
    assert outcome.assessed_through_turn == 1
    assert outcome.pending_gap is False


def test_expired_or_reclaimed_claim_cannot_store_a_result() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    _, run_id, jobs = _queued_run(repository)
    stale = jobs[1]
    result = stored_assessment_result(repository, stale, _assessment(1))
    clock.advance(31.0)
    assert repository.recover_expired_leases() == 1
    current, = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)

    with pytest.raises(StaleAssessmentClaim):
        repository.store_claimed_assessment_result(
            run_id,
            result=result,
            claim_version=stale.claim_version,
        )
    assert repository.store_claimed_assessment_result(
        run_id,
        result=result,
        claim_version=current.claim_version,
    )


def test_reverse_arrival_waits_for_the_gap_then_projects_both_turns() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    _, run_id, jobs = _queued_run(repository, turns=2)
    _store_result(repository, jobs[2])

    gap = repository.project_assessment_results(
        run_id,
        projector=_project,
        retry_delay_seconds=10.0,
    )

    assert gap is not None
    assert gap.projected_turns == 0
    assert gap.assessed_through_turn == 0
    assert gap.pending_gap is True
    assert repository.pending_assessment_projection_runs(batch=10) == ()

    _store_result(repository, jobs[1])
    assert repository.pending_assessment_projection_runs(batch=10) == (run_id,)
    projected = repository.project_assessment_results(run_id, projector=_project)
    assert projected is not None
    assert projected.projected_turns == 2
    assert projected.assessed_through_turn == 2
    assert projected.pending_gap is False


def test_failed_predecessor_keeps_later_raw_result_dirty_and_in_backlog() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    _, run_id, jobs = _queued_run(repository, turns=2)
    repository.fail_assessment_job(
        run_id,
        1,
        retry_delay_seconds=None,
        claim_version=jobs[1].claim_version,
    )
    _store_result(repository, jobs[2])

    outcome = repository.project_assessment_results(run_id, projector=_project)

    assert outcome is not None and outcome.pending_gap
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_count(run_id) == 2


def test_projection_callback_failure_rolls_back_and_delays_the_dirty_job() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    _, run_id, jobs = _queued_run(repository)
    _store_result(repository, jobs[1])

    def broken(persisted, results):
        projected = _project(persisted, results)
        assert projected.assessed_through_turn == 1
        raise RuntimeError("projection failed")

    with pytest.raises(RuntimeError, match="projection failed"):
        repository.project_assessment_results(
            run_id,
            projector=broken,
            retry_delay_seconds=7.0,
        )

    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0
    assert repository.pending_assessment_projection_runs(batch=1) == ()
    clock.advance(7.0)
    assert repository.pending_assessment_projection_runs(batch=1) == (run_id,)


def test_projection_rehydration_failure_delays_the_dirty_job() -> None:
    clock = FakeClock()

    class Repository(InMemoryChapterRunRepository):
        fail_projection_load = False

        def _persisted(self, run_id, run):
            if self.fail_projection_load:
                raise ChapterRepositoryError("projection rehydration failed")
            return super()._persisted(run_id, run)

    repository = Repository(clock=clock)
    _, run_id, jobs = _queued_run(repository)
    _store_result(repository, jobs[1])
    repository.fail_projection_load = True

    with pytest.raises(ChapterRepositoryError, match="rehydration failed"):
        repository.project_assessment_results(
            run_id,
            projector=_project,
            retry_delay_seconds=4.0,
        )

    assert repository.pending_assessment_projection_runs(batch=1) == ()
    clock.advance(4.0)
    assert repository.pending_assessment_projection_runs(batch=1) == (run_id,)
    repository.fail_projection_load = False
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 0


@pytest.mark.parametrize("retry_delay", [0.0, -1.0, float("inf"), float("nan")])
def test_projection_rejects_a_non_positive_or_unbounded_retry_delay(retry_delay: float) -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())

    with pytest.raises(ValueError, match="retry_delay_seconds"):
        repository.project_assessment_results(
            "missing-run",
            projector=_project,
            retry_delay_seconds=retry_delay,
        )


def test_projection_recovers_after_a_legacy_writer_fills_the_gap() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    _, run_id, jobs = _queued_run(repository, turns=2)
    _store_result(repository, jobs[2])
    first_gap = repository.project_assessment_results(
        run_id, projector=_project, retry_delay_seconds=5.0
    )
    assert first_gap is not None and first_gap.pending_gap

    before = repository.load_run(run_id).snapshot
    after = ChapterRuntime().submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(1),
        relationship_rules=RelationshipRuleSet.for_version(
            repository.load_run(run_id)
            .content.chapter.prompt_bundle.assessment.relationship_rule_set_version
        ),
    )
    repository.record_claimed_assessment(
        run_id,
        turn_no=1,
        before=before,
        after=after,
        claim_version=jobs[1].claim_version,
    )
    assert repository.pending_assessment_projection_runs(batch=1) == ()

    clock.advance(5.0)
    projected = repository.project_assessment_results(run_id, projector=_project)
    assert projected is not None
    assert projected.projected_turns == 1
    assert projected.assessed_through_turn == 2


def test_projection_uses_an_out_of_order_legacy_result_after_raw_gap_fill() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    store = assessment_store(repository, TurnKeyedPipeline())
    run_id = open_run(store)
    for user_message, _ in WORKER_TURNS[:2]:
        store.send_message(run_id, user_message)
    before = repository.load_run(run_id).snapshot
    legacy = ChapterRuntime().submit_assessment(
        before,
        turn_no=2,
        assessment=_assessment(2),
        relationship_rules=RelationshipRuleSet.for_version(
            repository.load_run(run_id)
            .content.chapter.prompt_bundle.assessment.relationship_rule_set_version
        ),
    )
    repository.record_assessment(run_id, turn_no=2, before=before, after=legacy)
    jobs = repository.claim_assessment_jobs(batch=2, lease_seconds=30.0)
    by_turn = {job.turn_no: job for job in jobs}
    _store_result(repository, by_turn[1])

    outcome = repository.project_assessment_results(run_id, projector=_project)

    assert outcome is not None
    assert outcome.projected_turns == 2
    assert outcome.assessed_through_turn == 2
    assert outcome.pending_gap is False
    assert [
        submission.turn_no
        for submission in repository.load_run(run_id).snapshot.assessment_submissions
    ] == [1, 2]


def test_pending_projection_runs_are_due_ordered_and_batch_bounded() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    run_ids = []
    for index in range(3):
        pipeline = TurnKeyedPipeline()
        store = assessment_store(repository, pipeline)
        created = store.create(
            run_id=f"projection-fairness-{index}",
            user_id=f"projection-user-{index}",
            character_uid=ACTIVE_CHARACTER_UID,
            chapter_uid=ACTIVE_CH1_UID,
        )
        run_id = created["runId"]
        store.send_message(run_id, WORKER_TURNS[0][0], user_id=f"projection-user-{index}")
        job, = repository.claim_assessment_jobs(batch=1, lease_seconds=30.0)
        _store_result(repository, job)
        run_ids.append(run_id)
        clock.advance(1.0)

    assert repository.pending_assessment_projection_runs(batch=2) == tuple(run_ids[:2])
    assert repository.pending_assessment_projection_runs(batch=0) == ()


def test_result_arriving_during_projection_cannot_be_acknowledged_away() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    _, run_id, jobs = _queued_run(repository, turns=2)
    _store_result(repository, jobs[1])
    entered = threading.Event()
    stored = threading.Event()

    def pausing_projector(persisted, results):
        entered.set()
        assert not stored.wait(0.05)
        return _project(persisted, results)

    projection = threading.Thread(
        target=repository.project_assessment_results,
        args=(run_id,),
        kwargs={"projector": pausing_projector},
    )
    projection.start()
    assert entered.wait(1.0)

    def store_second():
        _store_result(repository, jobs[2])
        stored.set()

    writer = threading.Thread(target=store_second)
    writer.start()
    projection.join(2.0)
    writer.join(2.0)
    assert not projection.is_alive() and not writer.is_alive()
    assert stored.is_set()
    assert repository.load_run(run_id).snapshot.assessed_through_turn == 1
    assert repository.pending_assessment_projection_runs(batch=1) == (run_id,)
    outcome = repository.project_assessment_results(run_id, projector=_project)
    assert outcome is not None and outcome.projected_turns == 1


def test_done_raw_results_still_consume_the_existing_backlog_capacity() -> None:
    repository = InMemoryChapterRunRepository(clock=FakeClock())
    store, run_id, jobs = _queued_run(repository, turns=3)
    for turn_no in range(1, 4):
        _store_result(repository, jobs[turn_no])
    assert repository.pending_assessment_count(run_id) == 3

    with pytest.raises(AssessmentBacklog):
        repository.start_generation_attempt(
            run_id,
            "capacity-client-message",
            WORKER_TURNS[3][0],
            execution_mode=GenerationExecutionMode.WORKER,
            tts_client_id=None,
            lease_seconds=0.0,
        )


def _gap_run(repository):
    """Turn 1 FAILED, turn 2 stored: the projector can never advance on its own."""

    _, run_id, jobs = _queued_run(repository, turns=2)
    repository.fail_assessment_job(
        run_id, 1, retry_delay_seconds=None, claim_version=jobs[1].claim_version
    )
    _store_result(repository, jobs[2])
    return run_id, jobs


@pytest.mark.parametrize("gap_backoff", [False, True])
def test_gap_streak_backs_off_to_sixty_seconds_and_alerts_once_per_hour(gap_backoff) -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    run_id, _ = _gap_run(repository)
    started = clock()

    delays = []
    for expected_streak in range(1, 9):
        outcome = repository.project_assessment_results(
            run_id, projector=_project, gap_backoff=gap_backoff
        )
        assert outcome is not None and outcome.pending_gap
        assert outcome.gap_streak == expected_streak
        assert outcome.gap_seconds == clock() - started
        assert outcome.gap_alert is False
        delay = repository._assessment_projection_jobs[run_id].next_retry_at - clock()
        delays.append(delay)
        clock.advance(delay)
    assert delays == ([1, 2, 4, 8, 16, 32, 60, 60] if gap_backoff else [1.0] * 8)

    clock.now = started + 1801
    alerted = repository.project_assessment_results(
        run_id, projector=_project, gap_backoff=gap_backoff
    )
    assert alerted is not None and alerted.gap_alert is gap_backoff
    clock.advance(60)
    again = repository.project_assessment_results(
        run_id, projector=_project, gap_backoff=gap_backoff
    )
    assert again is not None and again.gap_alert is False
    clock.advance(3600)
    hourly = repository.project_assessment_results(
        run_id, projector=_project, gap_backoff=gap_backoff
    )
    assert hourly is not None and hourly.gap_alert is gap_backoff


def test_filling_the_gap_resets_the_streak_and_projects_through() -> None:
    clock = FakeClock()
    repository = InMemoryChapterRunRepository(clock=clock)
    _, run_id, jobs = _queued_run(repository, turns=2)
    _store_result(repository, jobs[2])
    for _ in range(3):
        repository.project_assessment_results(run_id, projector=_project, gap_backoff=True)
        clock.advance(4)  # past the 1, 2, 4 s backoff, inside the 30 s claim lease
    assert repository.read_assessment_gap(run_id, missing_turn=1).gap_since is not None

    _store_result(repository, jobs[1])
    outcome = repository.project_assessment_results(run_id, projector=_project, gap_backoff=True)

    assert outcome is not None
    assert (outcome.assessed_through_turn, outcome.pending_gap) == (2, False)
    assert (outcome.gap_streak, outcome.gap_seconds, outcome.gap_alert) == (0, None, False)
    observation = repository.read_assessment_gap(run_id, missing_turn=3)
    assert observation.gap_since is None

