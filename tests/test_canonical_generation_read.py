from __future__ import annotations

import time
from dataclasses import replace

import pytest

from relationship_quest_chat.application.canonical_generation_read import (
    CanonicalGenerationRead,
)
from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import (
    CanonicalGenerationResult,
    CanonicalResultsConflict,
    CanonicalResultsTooLarge,
    GenerationReference,
)
from tests.test_split_run_repository_contract import _created
from tests.test_turn_output_repository_contract import _commit_ready, _start_inline

pytest_plugins = ("tests.test_split_run_repository_contract",)


def _reference(index: int = 1) -> GenerationReference:
    return GenerationReference(
        run_id=f"run-{index}",
        client_message_id=f"message-{index}",
        generation_job_id=f"job-{index}",
        attempt=index,
        terminal_event_id=100 + index,
        execution_mode=GenerationExecutionMode.WORKER,
    )


def _body(reference: GenerationReference) -> dict[str, object]:
    return {
        "runId": reference.run_id,
        "clientMessageId": reference.client_message_id,
        "generationJobId": reference.generation_job_id,
        "turnNo": reference.attempt,
        "attempt": reference.attempt,
        "executionMode": reference.execution_mode.value,
        "status": "ready",
        "userMessage": f"user {reference.attempt}",
        "terminal": {
            "eventId": reference.terminal_event_id,
            "eventType": "output_ready",
            "occurredAt": "2026-09-09T00:00:00+00:00",
            "data": {"attempt": reference.attempt, "segments": []},
        },
    }


class _BatchOnlyRepository:
    def __init__(self, results: tuple[CanonicalGenerationResult, ...]) -> None:
        self.results = results
        self.calls: list[tuple[tuple[GenerationReference, ...], str, float]] = []

    def canonical_generation_results(
        self,
        references: tuple[GenerationReference, ...],
        *,
        user_id: str,
        deadline_monotonic: float,
    ) -> tuple[CanonicalGenerationResult, ...]:
        self.calls.append((references, user_id, deadline_monotonic))
        return self.results

    def generation_result_for_message(self, *_args, **_kwargs):
        raise AssertionError("batch reads must not repeat the point-read")

    def load_run(self, *_args, **_kwargs):
        raise AssertionError("batch reads must not hydrate a run")


@pytest.mark.parametrize("count", [1, 20])
def test_canonical_read_returns_exact_results_in_input_order(count: int) -> None:
    references = tuple(_reference(index) for index in range(1, count + 1))
    results = tuple(CanonicalGenerationResult(ref, _body(ref)) for ref in references)
    repository = _BatchOnlyRepository(results)

    returned = CanonicalGenerationRead(repository).read(
        references,
        user_id="owner",
        deadline_monotonic=time.monotonic() + 1,
    )

    assert returned == tuple(result.body for result in results)
    assert len(repository.calls) == 1
    assert repository.calls[0][0] == references
    assert repository.calls[0][1] == "owner"


@pytest.mark.parametrize(
    "references",
    [
        (),
        tuple(_reference(index) for index in range(1, 22)),
        (_reference(), _reference()),
        [_reference()],
    ],
)
def test_canonical_read_rejects_invalid_batch_before_repository(references: object) -> None:
    repository = _BatchOnlyRepository(())

    with pytest.raises((CanonicalResultsConflict, CanonicalResultsTooLarge, TypeError)):
        CanonicalGenerationRead(repository).read(
            references,  # type: ignore[arg-type]
            user_id="owner",
            deadline_monotonic=time.monotonic() + 1,
        )

    assert repository.calls == []


def test_canonical_read_rejects_partial_or_reordered_repository_results() -> None:
    first, second = _reference(1), _reference(2)
    repository = _BatchOnlyRepository(
        (
            CanonicalGenerationResult(second, _body(second)),
            CanonicalGenerationResult(first, _body(first)),
        )
    )

    with pytest.raises(CanonicalResultsConflict):
        CanonicalGenerationRead(repository).read(
            (first, second),
            user_id="owner",
            deadline_monotonic=time.monotonic() + 1,
        )


def test_canonical_read_rejects_body_that_disagrees_with_exact_reference() -> None:
    reference = _reference()
    wrong_body = dict(_body(reference), generationJobId="different-job")
    repository = _BatchOnlyRepository((CanonicalGenerationResult(reference, wrong_body),))

    with pytest.raises(CanonicalResultsConflict):
        CanonicalGenerationRead(repository).read(
            (reference,),
            user_id="owner",
            deadline_monotonic=time.monotonic() + 1,
        )


def test_generation_reference_requires_exact_immutable_types() -> None:
    reference = _reference()

    with pytest.raises((TypeError, ValueError)):
        replace(reference, attempt=True)
    with pytest.raises((TypeError, ValueError)):
        replace(reference, terminal_event_id=0)
    with pytest.raises((TypeError, ValueError)):
        replace(reference, execution_mode="worker")  # type: ignore[arg-type]


def test_storage_adapters_return_the_same_ready_contract(repository) -> None:
    _created(repository, "canonical-adapter", user_id="owner")
    job = _start_inline(repository, "canonical-adapter", "message-1").job
    _commit_ready(repository, "canonical-adapter", job.job_id, job, text="stored reply")
    snapshot = repository.generation_result_for_message("canonical-adapter", "message-1")
    reference = GenerationReference(
        run_id=job.run_id,
        client_message_id=job.client_message_id,
        generation_job_id=job.job_id,
        attempt=job.attempts,
        terminal_event_id=snapshot.terminal.event_id,
        execution_mode=job.execution_mode,
    )

    result = CanonicalGenerationRead(repository).read(
        (reference,),
        user_id="owner",
        deadline_monotonic=time.monotonic() + 2,
    )

    assert result[0]["userMessage"] == "hello"
    assert result[0]["terminal"]["data"]["segments"] == [
        {"segmentId": "s1", "text": "stored reply"}
    ]


def test_canonical_failed_committed_history_matches_point_read(repository):
    from relationship_quest_chat.domain.turn_output import TextSegment

    runtime, before, version = _created(repository, "failed-history", user_id="owner")
    started = repository.start_generation_attempt(
        "failed-history",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = runtime.commit_dialogue(before, user_message="hello", character_dialogue="kept forever")
    repository.project_generation_text(
        started.job.job_id,
        before=before,
        after=after,
        expected_state_version=version,
        claim_attempt=1,
        segments=(TextSegment("s", "kept forever"),),
    )
    terminal = repository.fail_generation(
        started.job.job_id,
        error_code="OUTPUT_INTERRUPTED",
        retryable=True,
        message="",
        claim_attempt=1,
    )
    ref = GenerationReference(
        run_id="failed-history",
        client_message_id="message",
        generation_job_id=started.job.job_id,
        attempt=1,
        terminal_event_id=terminal.event_id,
        execution_mode=GenerationExecutionMode.INLINE,
    )
    result = CanonicalGenerationRead(repository).read(
        (ref,), user_id="owner", deadline_monotonic=time.monotonic() + 2
    )[0]
    from relationship_quest_chat.domain.generation_result_read import generation_result_body

    assert result == generation_result_body(
        repository.generation_result_for_message("failed-history", "message")
    )
    assert result["terminal"]["data"]["segments"] == [{"segmentId": "s", "text": "kept forever"}]
