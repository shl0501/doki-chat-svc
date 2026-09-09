"""Exercise the production repository's terminal shortcut without database I/O."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.http.bounded_calls import BoundedCallCapacityExceeded
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.inline_generation import InlineGenerationSession
from relationship_quest_chat.ports.chapter_run_repository import StaleGenerationClaim


def repository_at_terminal(status, attempt):
    row = {"job_id": "synthetic-job", "status": status, "attempts": attempt}
    terminal = SimpleNamespace(
        event_type="output_ready" if status == "READY" else "failed", payload={"attempt": attempt}
    )
    repo = object.__new__(PostgresChapterRunRepository)
    repo._engine = SimpleNamespace(begin=lambda: nullcontext(object()))
    repo._locked_generation_job = lambda conn, job_id: row
    repo._terminal_generation_event = lambda conn, job_id, kind: terminal

    # Terminal idempotency must not need a still-active lease or execute a write.
    def forbidden(*args):
        raise AssertionError("terminal shortcut consulted active lease")

    repo._require_active_generation_claim = forbidden
    return repo, row, terminal


@pytest.mark.parametrize("status", ["READY", "FAILED"])
def test_stale_failure_cannot_return_a_replacement_terminal(status):
    repo, row, _ = repository_at_terminal(status, 2)
    before = dict(row)
    with pytest.raises(StaleGenerationClaim):
        repo.fail_generation(
            "synthetic-job", error_code="LATE", retryable=True, message="", claim_attempt=1
        )
    assert row == before


@pytest.mark.parametrize("status", ["READY", "FAILED"])
def test_same_attempt_terminal_is_idempotent_without_active_lease(status):
    repo, row, terminal = repository_at_terminal(status, 2)
    assert (
        repo.fail_generation(
            "synthetic-job", error_code="LATE", retryable=True, message="", claim_attempt=2
        )
        is terminal
    )
    assert row["attempts"] == 2


@pytest.mark.parametrize("status", ["READY", "FAILED"])
def test_capacity_retry_cannot_emit_replacement_attempt_terminal(status):
    async def scenario():
        repo, row, _ = repository_at_terminal(status, 2)
        row.update(status="GENERATING_TEXT", attempts=1)
        repo.generation_terminal_event = lambda *args, **kwargs: None
        rejected = False

        class Calls:
            async def run(self, operation, *args, **kwargs):
                nonlocal rejected
                if operation.__name__ == "fail_generation" and not rejected:
                    rejected = True
                    # Replacement finishes between exact lookup and retry of an
                    # operation rejected before submission. No first write ran.
                    row.update(status=status, attempts=2)
                    raise BoundedCallCapacityExceeded("pre-submission rejection")
                return operation(*args, **kwargs)

        service = SimpleNamespace(_repository=repo, _calls=Calls(), _terminal_commit_wait=0.1)
        job = SimpleNamespace(job_id="synthetic-job", run_id="synthetic-run", attempts=1)
        session = InlineGenerationSession(service, job, None, None, None)
        session._execution = object()
        with pytest.raises(StaleGenerationClaim):
            await session._fail("LATE", retryable=True)
        assert rejected and not session._committed
        assert row["attempts"] == 2 and row["status"] == status

    asyncio.run(scenario())


@pytest.mark.parametrize("claim_attempt", [1, 2])
def test_opening_terminal_shortcut_requires_same_attempt(claim_attempt):
    repo, row, terminal = repository_at_terminal("READY", 2)
    repo._generation_job_from_row = lambda value: SimpleNamespace(attempts=value["attempts"])
    repo._generation_events_for_attempt = lambda *args: ()

    def commit():
        return repo.commit_opening_text(
            "synthetic-job",
            before=None,
            after=None,
            expected_state_version=0,
            claim_attempt=claim_attempt,
            segments=(),
            source=None,
        )

    if claim_attempt == 1:
        with pytest.raises(StaleGenerationClaim):
            commit()
    else:
        result = commit()
        assert result.output_ready is terminal and result.job.attempts == 2
