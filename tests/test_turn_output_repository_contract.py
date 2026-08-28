"""Shared generation-job persistence contract for both storage adapters."""

from __future__ import annotations

import inspect

import pytest

from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.safety import SAFE_BOUNDARY_RESPONSE
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    TextSegment,
    TurnOutput,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRepositoryError,
    GenerationInProgress,
    StaleGenerationClaim,
)
from tests.test_split_run_repository_contract import _created

pytest_plugins = ("tests.test_split_run_repository_contract",)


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


def test_presentation_reclaim_fences_stale_claim_and_projects_idempotently(repository) -> None:
    _created(repository, "run_presentation")
    started = repository.start_generation_attempt(
        "run_presentation",
        "m-presentation",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="client-voice",
        lease_seconds=30,
    )
    before = repository.load_run("run_presentation")
    after = ChapterRuntime().commit_dialogue(
        before.snapshot,
        user_message="hello",
        character_dialogue="first. second.",
    )
    repository.commit_generation_text(
        started.job.job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=started.job.attempts,
        segments=(TextSegment("s1", "first."), TextSegment("s2", "second.")),
    )

    stale = repository.claim_presentation_jobs(batch=1, lease_seconds=0)[0]
    assert repository.recover_expired_presentation_leases() == 1
    current = repository.claim_presentation_jobs(batch=1, lease_seconds=30)[0]
    assert current.claim_version == stale.claim_version + 1
    output = TurnOutput.ready(
        run_id="run_presentation",
        turn_no=1,
        segments=current.segments,
        audio_refs=("audio-1", "audio-2"),
        preset_ref=None,
        video_ref="video-1",
    )

    with pytest.raises(StaleGenerationClaim):
        repository.complete_presentation(
            current.job_id,
            output,
            claim_version=stale.claim_version,
        )
    first = repository.complete_presentation(
        current.job_id,
        output,
        claim_version=current.claim_version,
    )
    replay = repository.complete_presentation(
        current.job_id,
        output,
        claim_version=stale.claim_version,
    )

    assert replay == first
    visible = repository.generation_events_after("run_presentation", after_event_id=0)
    assert [event.event_type for event in visible].count("audio") == 2
    assert [event.event_type for event in visible].count("video") == 1


def test_append_generation_event_records_an_incremental_sentence(repository) -> None:
    """Catch presentation pieces that never become durable SSE events."""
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
    repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "hello"),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="request_1",
        claim_attempt=claimed.attempts,
    )

    events = repository.generation_events_after("run_1", after_event_id=0)

    assert [event.event_type for event in events] == ["accepted", "output_ready"]
    assert [event.event_id for event in events] == sorted(event.event_id for event in events)
    assert repository.generation_events_after("run_1", after_event_id=events[0].event_id) == (
        events[1],
    )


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

    output = TurnOutput.ready(
        run_id="run_1",
        turn_no=1,
        segments=(TextSegment("s1", "hello"),),
        audio_refs=(None,),
        preset_ref="preset/cafe",
        video_ref=None,
    )
    with pytest.raises(ChapterRepositoryError, match="stale generation claim"):
        repository.complete_generation(
            job.job_id,
            output,
            correlation_id="stale",
            claim_attempt=stale_claim.attempts,
        )
    repository.complete_generation(
        job.job_id,
        output,
        correlation_id="live",
        claim_attempt=live_claim.attempts,
    )


def test_completion_is_idempotent_and_does_not_append_a_second_ready_event(repository) -> None:
    """Catch retrying a terminal completion that creates another output/event."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    output = TurnOutput.ready(
        run_id="run_1",
        turn_no=1,
        segments=(TextSegment("s1", "hello"),),
        audio_refs=(None,),
        preset_ref="preset/cafe",
        video_ref=None,
    )

    first = repository.complete_generation(
        job.job_id, output, correlation_id="request_1", claim_attempt=claimed.attempts
    )
    second = repository.complete_generation(
        job.job_id, output, correlation_id="request_1", claim_attempt=claimed.attempts
    )

    assert second == first
    events = repository.generation_events_after("run_1", after_event_id=0)
    assert [event.event_type for event in events] == [
        "accepted",
        "output_ready",
    ]


def test_failure_after_ready_is_rejected_without_another_terminal_event(repository) -> None:
    """Catch a late worker failure overwriting an already-ready turn."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    repository.complete_generation(
        job.job_id,
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "hello"),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        ),
        correlation_id="request_1",
        claim_attempt=claimed.attempts,
    )

    winner = repository.fail_generation(
        job.job_id,
        error_code="WORKER_FAILURE",
        retryable=False,
        message="late failure",
        claim_attempt=claimed.attempts,
    )
    assert winner.event_type == "output_ready"
    events = repository.generation_events_after("run_1", after_event_id=0)
    assert [event.event_type for event in events] == [
        "accepted",
        "output_ready",
    ]
