"""Shared generation-job persistence contract for both storage adapters."""

from __future__ import annotations

import inspect

import pytest

from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.safety import SAFE_BOUNDARY_RESPONSE
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.turn_output import (
    GenerationAttemptDisposition,
    GenerationExecutionMode,
    GenerationStatus,
    TextSegment,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    GenerationInProgress,
    StaleGenerationClaim,
    TurnSuperseded,
    UnknownRun,
)
from tests.test_split_run_repository_contract import _created

pytest_plugins = ("tests.test_split_run_repository_contract",)


def _start_inline(repository, run_id: str, message_id: str, *, lease_seconds: float = 30):
    return repository.start_generation_attempt(
        run_id, message_id, "hello", execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None, lease_seconds=lease_seconds,
    )


def _begin_close(repository, run_id: str):
    stored = repository.load_run(run_id)
    return repository.begin_final(
        run_id, expected_state_version=stored.state_version, before=stored.snapshot,
        after=ChapterRuntime().begin_finalization(stored.snapshot),
    )


def test_generation_eligibility_precheck_reads_persisted_status(repository) -> None:
    _created(repository, "run_1")
    repository.require_generation_eligible("run_1")
    _begin_close(repository, "run_1")

    with pytest.raises(TurnSuperseded):
        repository.require_generation_eligible("run_1")
    with pytest.raises(UnknownRun):
        repository.require_generation_eligible("missing")


@pytest.mark.parametrize("retry", [False, True])
def test_closed_run_rejects_new_and_retryable_generation_attempts(repository, retry) -> None:
    _created(repository, "run_1")
    if retry:
        job = _start_inline(repository, "run_1", "m_1").job
        repository.fail_generation(
            job.job_id, error_code="PROVIDER_TIMEOUT", retryable=True, message="",
            claim_attempt=job.attempts,
        )
    _begin_close(repository, "run_1")

    with pytest.raises(TurnSuperseded):
        _start_inline(repository, "run_1", "m_1")
    assert repository.load_run("run_1").snapshot.status is ChapterStatus.RESOLVING
    if retry:
        assert repository.generation_job_for_message("run_1", "m_1").attempts == 1
    else:
        assert repository.generation_job_for_message("run_1", "m_1") is None


@pytest.mark.parametrize("ready", [False, True])
def test_closed_run_keeps_ready_and_nonretryable_failed_replay(repository, ready) -> None:
    _created(repository, "run_1")
    job = _start_inline(repository, "run_1", "m_1").job
    if ready:
        _commit_ready(repository, "run_1", job.job_id, job, text="saved dialogue")
    else:
        repository.fail_generation(
            job.job_id, error_code="FILTERED", retryable=False, message="",
            claim_attempt=job.attempts,
        )
    _begin_close(repository, "run_1")

    replay = _start_inline(repository, "run_1", "m_1")

    assert replay.disposition is (
        GenerationAttemptDisposition.READY_REPLAY
        if ready else GenerationAttemptDisposition.FAILED_REPLAY
    )
    assert replay.job.attempts == 1
    assert replay.terminal.event_type == ("output_ready" if ready else "failed")


def test_begin_final_rechecks_generation_and_preserves_active_run(repository) -> None:
    _created(repository, "run_1")
    _start_inline(repository, "run_1", "m_1")

    with pytest.raises(GenerationInProgress):
        _begin_close(repository, "run_1")

    stored = repository.load_run("run_1")
    assert stored.snapshot.status is ChapterStatus.ACTIVE
    assert stored.state_version == 0


def test_closed_run_fences_retry_before_reporting_assessment_backlog(repository) -> None:
    _created(repository, "run_1")
    job = _start_inline(repository, "run_1", "m_1").job
    repository.fail_generation(
        job.job_id, error_code="PROVIDER_TIMEOUT", retryable=True, message="",
        claim_attempt=job.attempts,
    )
    for turn in range(3):
        before = repository.load_run("run_1")
        after = ChapterRuntime().commit_dialogue(
            before.snapshot, user_message=f"message {turn}", character_dialogue="saved turn"
        )
        repository.commit_turn(
            "run_1", before=before.snapshot, after=after,
            expected_state_version=before.state_version, client_message_id=f"committed-{turn}",
            enqueue_assessment=True,
        )
    assert repository.pending_assessment_count("run_1") == 3
    _begin_close(repository, "run_1")

    with pytest.raises(TurnSuperseded):
        _start_inline(repository, "run_1", "m_1")


def test_scoped_inline_recovery_preserves_other_runs_and_worker_attempts(repository) -> None:
    for run_id in ("run_a", "run_b", "run_worker", "run_live"):
        _created(repository, run_id, user_id=run_id)
    stale = _start_inline(repository, "run_a", "m_1", lease_seconds=0).job
    _start_inline(repository, "run_b", "m_1", lease_seconds=0)
    _start_inline(repository, "run_live", "m_1", lease_seconds=300)
    repository.enqueue_generation("run_worker", "m_1", "hello")
    repository.claim_generation_jobs(batch=1, lease_seconds=0)

    assert repository.recover_expired_inline_generation_leases("run_a") == 1
    assert repository.recover_expired_inline_generation_leases("run_a") == 0
    assert repository.recover_expired_inline_generation_leases("run_worker") == 0
    assert repository.recover_expired_inline_generation_leases("run_live") == 0
    assert repository.generation_job_for_run("run_b").status is GenerationStatus.GENERATING_TEXT
    assert (
        repository.generation_job_for_run("run_worker").status is GenerationStatus.GENERATING_TEXT
    )
    terminal = repository.generation_terminal_event(stale.job_id, claim_attempt=stale.attempts)
    assert terminal.event_type == "failed"
    assert dict(terminal.payload) == {
        "errorCode": "INLINE_LEASE_EXPIRED", "retryable": True, "attempt": 1,
    }
    with pytest.raises(StaleGenerationClaim):
        _commit_ready(repository, "run_a", stale.job_id, stale, text="stale output")
    with pytest.raises(StaleGenerationClaim):
        repository.append_generation_event(
            stale.job_id, "sentence", {"text": "stale output"}, claim_attempt=stale.attempts
        )


def test_scoped_recovery_retains_committed_text_and_assessment_in_close_cutoff(repository) -> None:
    _created(repository, "run_1")
    job = _start_inline(repository, "run_1", "m_1").job
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="hello", character_dialogue="committed before crash"
    )
    repository.project_generation_text(
        job.job_id, before=before.snapshot, after=after,
        expected_state_version=before.state_version, claim_attempt=job.attempts,
        segments=(TextSegment("s1", "committed before crash"),),
    )
    repository.renew_generation_lease(job.job_id, claim_attempt=job.attempts, lease_seconds=0)

    assert repository.recover_expired_inline_generation_leases("run_1") == 1
    _begin_close(repository, "run_1")

    stored = repository.load_run("run_1").snapshot
    assert stored.settlement_cutoff_turn == 1
    assert stored.dialogue_turns[0].character_dialogue == "committed before crash"
    assert repository.pending_assessment_count("run_1") == 1
    claimed = repository.claim_assessment_jobs(batch=1, lease_seconds=30)
    assert [job.turn_no for job in claimed] == [1]


def _commit_ready(repository, run_id: str, job_id: str, claimed, *, text: str) -> None:
    before = repository.load_run(run_id)
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue=text
    )
    repository.commit_generation_text(
        job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("s1", text),),
    )


def _assert_text_only_commit(repository, run_id: str) -> None:
    events = repository.generation_events_after(run_id, after_event_id=0)
    assert [e.event_type for e in events if e.event_type in {"audio", "video"}] == []
    assert not hasattr(repository, "claim_presentation_jobs")
    types = [e.event_type for e in events]
    assert types[0] == "accepted"
    assert "sentence" in types
    assert types[-1] == "output_ready"


def test_postgres_renew_generation_lease_does_not_pass_secs_to_sqlalchemy_func() -> None:
    """Catch the SQLAlchemy keyword that never becomes make_interval(secs => n)."""
    source = inspect.getsource(PostgresChapterRunRepository.renew_generation_lease)
    assert "sa.func.make_interval" not in source
    assert "_db_now_plus" in source


def test_same_active_client_message_id_is_retryable_conflict(repository) -> None:
    _created(repository, "run_1")
    repository.enqueue_generation("run_1", "m_1", "hello")
    with pytest.raises(GenerationInProgress):
        repository.enqueue_generation("run_1", "m_1", "hello")


def test_generation_result_is_scoped_to_the_run_owner(repository) -> None:
    """Catch a thin result lookup exposing a job when its owner predicate is omitted."""

    _created(repository, "run_1", user_id="owner-a")
    _start_inline(repository, "run_1", "m_1")

    owned = repository.generation_result_for_message(
        "run_1", "m_1", user_id="owner-a"
    )

    assert owned is not None
    assert owned.job.client_message_id == "m_1"
    assert (
        repository.generation_result_for_message(
            "run_1", "m_1", user_id="owner-b"
        )
        is None
    )
    assert repository.generation_result_for_message("run_1", "m_1") == owned


def test_enqueue_stores_the_voice_channel_id_and_claim_returns_it(repository) -> None:
    """Catch a worker (separate process) that cannot see which channel to speak on."""
    _created(repository, "run_1")

    job = repository.enqueue_generation("run_1", "m_1", "hello", tts_client_id="cl_ab12cd")
    assert job.tts_client_id == "cl_ab12cd"

    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)
    assert [item.tts_client_id for item in claimed] == ["cl_ab12cd"]
    assert repository.generation_job_for_run("run_1").tts_client_id == "cl_ab12cd"


def test_enqueue_without_voice_channel_id_leaves_it_none(repository) -> None:
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    assert job.tts_client_id is None
    assert repository.claim_generation_jobs(batch=1, lease_seconds=30)[0].tts_client_id is None


def test_active_retry_does_not_rebind_voice_channel(repository) -> None:
    _created(repository, "run_1")
    repository.enqueue_generation("run_1", "m_1", "hello", tts_client_id="cl_first")
    with pytest.raises(GenerationInProgress):
        repository.enqueue_generation("run_1", "m_1", "hello", tts_client_id="cl_second")
    assert repository.generation_job_for_message("run_1", "m_1").tts_client_id == "cl_first"


def test_retry_visibility_hides_attempt_n_minus_one_terminal(repository) -> None:
    _created(repository, "run_1")
    started = repository.start_generation_attempt(
        "run_1",
        "m_1",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    repository.fail_generation(
        started.job.job_id,
        error_code="PROVIDER_TIMEOUT",
        retryable=True,
        message="",
        claim_attempt=1,
    )
    retried = repository.start_generation_attempt(
        "run_1",
        "m_1",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message="hello", character_dialogue="안녕."
    )
    repository.commit_generation_text(
        retried.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=2,
        segments=(TextSegment("s1", "안녕."),),
    )
    visible = repository.generation_events_after("run_1", after_event_id=0)
    assert not any(e.event_type == "failed" and e.payload.get("attempt") == 1 for e in visible)
    assert [e.payload.get("attempt") for e in visible if e.event_type == "output_ready"] == [2]
    terminal = repository.generation_terminal_event(retried.job.job_id, claim_attempt=2)
    assert terminal is not None and [dict(item) for item in terminal.payload["segments"]] == [
        {"segmentId": "s1", "text": "안녕."}
    ]


def test_active_generation_blocks_a_different_message(repository) -> None:
    """Catch a run accepting a second message before its first output settles."""
    _created(repository, "run_1")
    repository.enqueue_generation("run_1", "m_1", "hello")

    with pytest.raises(GenerationInProgress):
        repository.enqueue_generation("run_1", "m_2", "again")


def test_live_text_committed_lease_is_not_stolen_by_another_claim(repository) -> None:
    """Catch a healthy TTS/media worker losing its job the moment text is committed."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="정식 대사."
    )
    repository.project_generation_text(
        job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("s1", "정식 대사."),),
    )

    assert repository.claim_generation_jobs(batch=1, lease_seconds=30) == ()


def test_safe_projection_commits_one_boundary_turn_and_one_assessment_job(repository) -> None:
    """Catch the filtered projection taking a duplicate or non-atomic persistence path."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message=claimed.user_text,
        character_dialogue=SAFE_BOUNDARY_RESPONSE,
    )

    committed = repository.project_generation_text(
        job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("safety-boundary", SAFE_BOUNDARY_RESPONSE),),
    )

    assert repository.load_run("run_1").snapshot.dialogue_turns[-1].character_dialogue == (
        SAFE_BOUNDARY_RESPONSE
    )
    assert committed.committed_segments == (TextSegment("safety-boundary", SAFE_BOUNDARY_RESPONSE),)
    assert repository.pending_assessment_stats()[0] == 1


def test_commit_generation_text_has_no_presentation_outbox(repository) -> None:
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_ready(repository, "run_1", job.job_id, claimed, text="first. second.")
    _assert_text_only_commit(repository, "run_1")


def test_append_generation_event_records_an_incremental_sentence(repository) -> None:
    """Catch sentence pieces that never become durable SSE events."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]

    event = repository.append_generation_event(
        job.job_id,
        "sentence",
        {"seq": 0, "segmentId": "s1", "text": "반가워요."},
        claim_attempt=claimed.attempts,
    )

    events = repository.generation_events_after("run_1", after_event_id=0)
    assert [item.event_type for item in events] == ["accepted", "sentence"]
    assert event.payload["text"] == "반가워요."


def test_expired_generation_lease_becomes_retryable_failed_before_new_attempt(repository) -> None:
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")

    assert [item.job_id for item in repository.claim_generation_jobs(batch=1, lease_seconds=0)] == [
        job.job_id
    ]
    assert repository.recover_expired_generation_leases() == 1
    assert repository.claim_generation_jobs(batch=1, lease_seconds=30) == ()
    failed = repository.generation_job_for_message("run_1", "m_1")
    assert failed.last_error_retryable is True
    restarted = repository.start_generation_attempt(
        "run_1", "m_1", "hello", execution_mode=GenerationExecutionMode.WORKER,
        tts_client_id=None, lease_seconds=30,
    )
    assert restarted.job.attempts == 2


def test_renew_generation_lease_keeps_a_live_claim_from_being_stolen(repository) -> None:
    """Catch a mid-generate renew that cannot even compile its interval SQL."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]

    renewed = repository.renew_generation_lease(
        job.job_id, claim_attempt=claimed.attempts, lease_seconds=30
    )

    assert renewed.job_id == job.job_id
    assert repository.recover_expired_generation_leases() == 0
    assert repository.claim_generation_jobs(batch=1, lease_seconds=30) == ()


def test_generation_events_replay_strictly_after_cursor_in_order(repository) -> None:
    """Catch SSE replay that repeats a delivered event or loses output readiness."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_ready(repository, "run_1", job.job_id, claimed, text="hello")

    events = repository.generation_events_after("run_1", after_event_id=0)

    _assert_text_only_commit(repository, "run_1")
    assert [event.event_id for event in events] == sorted(event.event_id for event in events)
    replayed = repository.generation_events_after("run_1", after_event_id=events[0].event_id)
    assert replayed == events[1:]


def test_stale_generation_claim_cannot_complete_after_lease_recovery(repository) -> None:
    """Catch a crashed worker finalizing output after another worker reclaimed its lease."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    stale_claim = repository.claim_generation_jobs(batch=1, lease_seconds=0)[0]
    assert repository.recover_expired_generation_leases() == 1
    repository.start_generation_attempt(
        "run_1", "m_1", "hello", execution_mode=GenerationExecutionMode.WORKER,
        tts_client_id=None, lease_seconds=30,
    )
    live_claim = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    assert (stale_claim.attempts, live_claim.attempts) == (1, 2)
    with pytest.raises(ChapterRepositoryError, match="stale generation claim"):
        _commit_ready(repository, "run_1", job.job_id, stale_claim, text="hello")
    _commit_ready(repository, "run_1", job.job_id, live_claim, text="hello")
    _assert_text_only_commit(repository, "run_1")


def test_completion_is_idempotent_and_does_not_append_a_second_ready_event(repository) -> None:
    """Catch retrying a terminal completion that creates another output/event."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    before = repository.load_run("run_1")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue="hello"
    )
    kwargs = {
        "before": before.snapshot,
        "after": after,
        "expected_state_version": before.state_version,
        "claim_attempt": claimed.attempts,
        "segments": (TextSegment("s1", "hello"),),
    }
    first = repository.commit_generation_text(job.job_id, **kwargs)
    second = repository.commit_generation_text(job.job_id, **kwargs)
    assert second == first
    _assert_text_only_commit(repository, "run_1")


def test_failure_after_ready_is_rejected_without_another_terminal_event(repository) -> None:
    """Catch a late worker failure overwriting an already-ready turn."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    _commit_ready(repository, "run_1", job.job_id, claimed, text="hello")

    winner = repository.fail_generation(
        job.job_id,
        error_code="WORKER_FAILURE",
        retryable=False,
        message="late failure",
        claim_attempt=claimed.attempts,
    )
    assert winner.event_type == "output_ready"
    _assert_text_only_commit(repository, "run_1")
