"""Shared generation-job persistence contract for both storage adapters."""

from __future__ import annotations

import pytest

from relationship_quest_chat.domain.turn_output import TextSegment, TurnOutput
from relationship_quest_chat.ports.split_run_repository import GenerationInProgress
from tests.test_split_run_repository_contract import _created

pytest_plugins = ("tests.test_split_run_repository_contract",)


def test_same_client_message_id_returns_one_generation_job(repository) -> None:
    """Catch retry requests that create duplicate generation work."""
    _created(repository, "run_1")

    first = repository.enqueue_generation("run_1", "m_1", "hello")
    second = repository.enqueue_generation("run_1", "m_1", "hello")

    assert second.job_id == first.job_id


def test_active_generation_blocks_a_different_message(repository) -> None:
    """Catch a run accepting a second message before its first output settles."""
    _created(repository, "run_1")
    repository.enqueue_generation("run_1", "m_1", "hello")

    with pytest.raises(GenerationInProgress):
        repository.enqueue_generation("run_1", "m_2", "again")


def test_expired_generation_lease_can_be_claimed_again(repository) -> None:
    """Catch orphaned worker leases that permanently strand a generation job."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")

    assert [item.job_id for item in repository.claim_generation_jobs(batch=1, lease_seconds=0)] == [
        job.job_id
    ]
    assert repository.recover_expired_generation_leases() == 1
    assert [
        item.job_id for item in repository.claim_generation_jobs(batch=1, lease_seconds=30)
    ] == [job.job_id]


def test_generation_events_replay_strictly_after_cursor_in_order(repository) -> None:
    """Catch SSE replay that repeats a delivered event or loses output readiness."""
    _created(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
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
    )

    events = repository.generation_events_after("run_1", after_event_id=0)

    assert [event.event_type for event in events] == ["accepted", "output_ready"]
    assert [event.event_id for event in events] == sorted(event.event_id for event in events)
    assert repository.generation_events_after("run_1", after_event_id=events[0].event_id) == (
        events[1],
    )
