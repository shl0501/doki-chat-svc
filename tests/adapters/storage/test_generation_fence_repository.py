"""Attempt fence contract for both storage adapters.

A fence settles that one attempt of one client message ended without being admitted,
so Platform API can stop waiting for a job that will never appear. It must never
undo or duplicate an admitted attempt, and the next attempt must still be admitted.
"""

from __future__ import annotations

import pytest

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import (
    GENERATION_NOT_ADMITTED,
    GenerationAttemptDisposition,
    GenerationExecutionMode,
    GenerationStatus,
    generation_user_text_fingerprint,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    GenerationInProgress,
    IdempotencyKeyReused,
    OpeningWindowClosed,
)
from tests.support.content import start_kwargs
from tests.support.generation_jobs import begin_close
from tests.support.run_scenarios import created_run, new_contract_run

RUN = "fence-run"
OWNER = "user_alice"
TEXT = "오늘 뭐 했어?"


def _fence(repository, target, *, message="m-1", text=TEXT, opening=False,
           user_id=OWNER, run_id=RUN):
    """Platform API names the message only by its fingerprint."""
    return repository.fence_generation_attempt(
        run_id,
        message,
        user_id=user_id,
        target_attempt=target,
        opening=opening,
        user_text_fingerprint=None if opening else generation_user_text_fingerprint(text),
    )


def _admit(repository, *, message="m-1", text=TEXT, target=None):
    kwargs = {} if target is None else {"target_attempt": target}
    return repository.start_generation_attempt(
        RUN,
        message,
        text,
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
        **kwargs,
    )


def _fail(repository, started, *, retryable=True):
    repository.fail_generation(
        started.job.job_id,
        error_code="CLIENT_DISCONNECTED",
        retryable=retryable,
        message="",
        claim_attempt=started.job.attempts,
    )


def _events(repository, job_id, run_id=RUN):
    return [
        (event.event_type, event.payload.get("attempt"), event.payload.get("errorCode"))
        for event in repository.generation_events_after(run_id, after_event_id=0)
        if event.job_id == job_id
    ]


def _assert_fenced(snapshot, attempt):
    job = snapshot.job
    assert job.attempts == attempt
    assert job.status is GenerationStatus.FAILED
    assert job.last_error_code == GENERATION_NOT_ADMITTED
    assert job.last_error_retryable is True
    assert job.execution_mode is GenerationExecutionMode.INLINE
    assert snapshot.terminal is not None
    assert snapshot.terminal.event_type == "failed"
    assert dict(snapshot.terminal.payload) == {
        "errorCode": GENERATION_NOT_ADMITTED,
        "retryable": True,
        "attempt": attempt,
    } | ({"runEvent": snapshot.terminal.payload["runEvent"]}
         if "runEvent" in snapshot.terminal.payload else {})


def test_first_attempt_fence_creates_a_failed_job_that_a_late_admission_only_replays(repository):
    _, _, version = created_run(repository, RUN)

    fenced = _fence(repository, 1)

    _assert_fenced(fenced, 1)
    assert fenced.job.turn_no == 1
    assert fenced.job.user_text == ""
    assert fenced.job.user_text_fingerprint == generation_user_text_fingerprint(TEXT)
    assert _events(repository, fenced.job.job_id) == [
        ("accepted", 1, None),
        ("failed", 1, GENERATION_NOT_ADMITTED),
    ]
    # The fence admits nothing: no turn and no run state change.
    assert repository.load_run(RUN).state_version == version

    late = _admit(repository, target=1)
    assert late.disposition is GenerationAttemptDisposition.FAILED_REPLAY
    assert late.job.attempts == 1
    assert len(_events(repository, fenced.job.job_id)) == 2

    # Fencing the same attempt again changes nothing.
    again = _fence(repository, 1)
    assert again.job == fenced.job
    assert again.terminal.event_id == fenced.terminal.event_id


def test_next_attempt_after_a_fence_is_admitted_normally(repository):
    created_run(repository, RUN)
    fenced = _fence(repository, 1)

    started = _admit(repository, target=2)

    assert started.disposition is GenerationAttemptDisposition.STARTED
    assert started.job.job_id == fenced.job.job_id
    assert started.job.attempts == 2
    assert started.job.status is GenerationStatus.GENERATING_TEXT
    assert _events(repository, fenced.job.job_id)[-1] == ("accepted", 2, None)


def test_fenced_job_learns_the_text_from_the_next_admission(repository):
    created_run(repository, RUN)
    fingerprint = generation_user_text_fingerprint(TEXT)

    fenced = _fence(repository, 1)
    assert fenced.job.message_fingerprint() == fingerprint

    with pytest.raises(IdempotencyKeyReused):
        _admit(repository, text="전혀 다른 말", target=2)
    with pytest.raises(IdempotencyKeyReused):
        _fence(repository, 1, text="전혀 다른 말")

    started = _admit(repository, text=f"  {TEXT} ", target=2)
    assert started.job.attempts == 2
    assert started.job.user_text == f"  {TEXT} "
    assert repository.generation_job_for_message(RUN, "m-1").user_text == f"  {TEXT} "


def test_retryable_failure_fences_exactly_the_next_attempt(repository):
    created_run(repository, RUN)
    first = _admit(repository)
    _fail(repository, first)

    fenced = _fence(repository, 2)

    _assert_fenced(fenced, 2)
    # The durable replay log lists the current attempt only.
    assert _events(repository, first.job.job_id) == [
        ("accepted", 2, None),
        ("failed", 2, GENERATION_NOT_ADMITTED),
    ]
    # A fenced attempt is itself retryable: attempt 3 is admitted.
    assert _admit(repository, target=3).job.attempts == 3


def test_active_or_admitted_attempts_are_never_changed(repository):
    created_run(repository, RUN)
    active = _admit(repository)

    unchanged = _fence(repository, 1)
    assert unchanged.job.status is GenerationStatus.GENERATING_TEXT
    assert unchanged.job.attempts == 1
    assert unchanged.terminal is None
    with pytest.raises(GenerationInProgress):
        _fence(repository, 2)
    assert _events(repository, active.job.job_id) == [("accepted", 1, None)]


def test_targets_other_than_current_or_next_are_conflicts(repository):
    created_run(repository, RUN)
    with pytest.raises(GenerationInProgress):
        _fence(repository, 2)
    first = _admit(repository)
    _fail(repository, first, retryable=False)
    # A terminal non-retryable failure has no next attempt to fence.
    with pytest.raises(GenerationInProgress):
        _fence(repository, 2)
    _admit(repository, message="m-2")
    with pytest.raises(GenerationInProgress):
        _fence(repository, 3, message="m-2")


def test_unknown_foreign_or_closed_runs_change_nothing(repository):
    created_run(repository, RUN)
    assert _fence(repository, 1, run_id="missing-run") is None
    assert _fence(repository, 1, user_id="user_mallory") is None
    first = _admit(repository)
    _fail(repository, first)
    begin_close(repository, RUN)

    # No job: the same 404 as the read, for Platform's closed-run retirement.
    assert _fence(repository, 1, message="m-never") is None
    assert repository.generation_job_for_message(RUN, "m-never") is None
    # Existing job: returned as stored.
    unchanged = _fence(repository, 2)
    assert unchanged.job.attempts == 1
    assert unchanged.job.last_error_code == "CLIENT_DISCONNECTED"
    assert len(_events(repository, first.job.job_id)) == 2


def test_message_and_opening_fences_do_not_cross(repository):
    created_run(repository, RUN)
    _fence(repository, 1, message="open-1", opening=True)
    with pytest.raises(IdempotencyKeyReused):
        _fence(repository, 1, message="open-1")
    _fence(repository, 1, message="m-1")
    with pytest.raises(IdempotencyKeyReused):
        _fence(repository, 1, message="m-1", opening=True)
    # The run already holds an opening under another id.
    with pytest.raises(GenerationInProgress):
        _fence(repository, 1, message="open-2", opening=True)


def _start_opening(repository, run_id, message, **kwargs):
    return repository.start_opening_attempt(
        run_id,
        message,
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="tts-1",
        lease_seconds=30,
        **kwargs,
    )


def test_generated_opening_fence_lets_the_next_request_retry(repository):
    created_run(repository, RUN)
    fenced = _fence(repository, 1, message="open-1", opening=True)
    _assert_fenced(fenced, 1)
    assert fenced.job.turn_no == 0
    assert fenced.job.message_fingerprint() is None

    replay = _start_opening(repository, RUN, "open-1", target_attempt=1)
    assert replay.disposition is GenerationAttemptDisposition.FAILED_REPLAY

    retried = _start_opening(repository, RUN, "open-1")
    assert retried.disposition is GenerationAttemptDisposition.STARTED
    assert retried.job.attempts == 2


@pytest.mark.parametrize("target", [None, 2])
def test_pinned_opening_fence_lets_the_next_request_commit_the_authored_text(repository, target):
    snapshot = ChapterRuntime().start(RUN, opening_dialogue="여기 처음 와봐.", **start_kwargs())
    repository.create_run(new_contract_run(RUN), initial_snapshot=snapshot)
    fenced = _fence(repository, 1, message="open-1", opening=True)
    _assert_fenced(fenced, 1)

    kwargs = {} if target is None else {"target_attempt": target}
    spoken = _start_opening(repository, RUN, "open-1", **kwargs)

    assert spoken.disposition is GenerationAttemptDisposition.READY_SPEAK
    assert spoken.job.attempts == 2
    assert spoken.job.status is GenerationStatus.READY
    assert spoken.terminal.payload["source"] == "pinned"
    assert spoken.terminal.payload["attempt"] == 2
    assert [segment.text for segment in spoken.job.committed_segments] == ["여기 처음 와봐."]
    # Like the first authored commit: no `accepted`, one `output_ready`.
    assert _events(repository, fenced.job.job_id) == [("output_ready", 2, None)]
    # Still a singleton: the same request again replays it.
    again = _start_opening(repository, RUN, "open-1")
    assert again.disposition is GenerationAttemptDisposition.READY_REPLAY
    assert again.job.attempts == 2


def test_pinned_opening_retry_still_respects_a_closed_run(repository):
    snapshot = ChapterRuntime().start(RUN, opening_dialogue="여기 처음 와봐.", **start_kwargs())
    repository.create_run(new_contract_run(RUN), initial_snapshot=snapshot)
    _fence(repository, 1, message="open-1", opening=True)
    begin_close(repository, RUN)

    with pytest.raises(OpeningWindowClosed):
        _start_opening(repository, RUN, "open-1")
    replay = _start_opening(repository, RUN, "open-1", target_attempt=1)
    assert replay.disposition is GenerationAttemptDisposition.FAILED_REPLAY
