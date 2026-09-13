import asyncio
import json
import logging
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import DBAPIError

from relationship_quest_chat.adapters.http.bounded_calls import (
    BoundedCallCapacityExceeded,
    BoundedCallRunner,
)
from relationship_quest_chat.adapters.storage.postgres.admission import map_admission_error
from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentBacklog,
    AssessmentCapacityExceeded,
)


@pytest.mark.parametrize(
    "message,state,reason,exception",
    [
        (
            "private SQL token owner dialogue",
            "55P03",
            "sql_lock_timeout",
            AssessmentCapacityExceeded,
        ),
        ("ASSESSMENT_CAPACITY_EXCEEDED", "P0001", "capacity_limit", AssessmentCapacityExceeded),
        (
            "ASSESSMENT_CAPACITY_BACKFILL_REQUIRED",
            "P0001",
            "backfill_required",
            AssessmentCapacityExceeded,
        ),
        ("ASSESSMENT_BACKLOG", "P0001", "backlog_limit", AssessmentBacklog),
    ],
)
def test_admission_reason_is_fixed_and_contains_no_database_payload(
    caplog, message, state, reason, exception
):
    class Original(Exception):
        sqlstate = state
        diag = SimpleNamespace(message_primary=message, context="private SQL token owner dialogue")

    @map_admission_error
    def operation():
        raise DBAPIError("private SQL", {"owner": "private"}, Original("private error"), False)

    with caplog.at_level(logging.INFO), pytest.raises(exception):
        operation()
    events = [json.loads(r.message) for r in caplog.records if r.message.startswith("{")]
    assert len(events) == 1
    assert events[0]["event"] == "assessment.admission_rejected"
    assert events[0]["rejectionReason"] == reason
    assert set(events[0]) == {"event", "schemaVersion", "rejectionReason", "count"}
    assert "private" not in caplog.text


@pytest.mark.parametrize("waiters,reason", [(0, "queue_full"), (1, "wait_timeout")])
def test_runner_rejection_has_bounded_unknown_operation_and_exact_count(caplog, waiters, reason):
    async def scenario():
        runner = BoundedCallRunner(1, max_waiters=waiters, wait_timeout=0.01)
        # Hold admission itself; rejected operations must never reach the executor.
        await runner._semaphore.acquire()

        def operation():
            raise AssertionError("must not execute")

        operation.__name__ = "private-owner-dialogue-token"
        try:
            for _ in range(2):
                with pytest.raises(BoundedCallCapacityExceeded):
                    await runner.run(operation)
        finally:
            runner._semaphore.release()
            await runner.close()

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    events = [json.loads(r.message) for r in caplog.records if r.message.startswith("{")]
    assert [e["count"] for e in events] == [1, 2]
    assert all(e["operationName"] == "other" and e["rejectionReason"] == reason for e in events)
    assert "private" not in caplog.text


@pytest.mark.parametrize(
    "field,value", [("operationName", "private dialogue"), ("rejectionReason", "55P03 private SQL")]
)
def test_diagnostic_fields_reject_unapproved_values(field, value):
    with pytest.raises(ValueError):
        emit_operational_event(logging.getLogger(__name__), "db.call_rejected", **{field: value})


def test_unrelated_database_error_is_not_reclassified_or_logged(caplog):
    class Original(Exception):
        sqlstate = "23505"
        diag = SimpleNamespace(message_primary="private duplicate key")

    error = DBAPIError("private SQL", {}, Original(), False)

    @map_admission_error
    def operation():
        raise error

    with caplog.at_level(logging.INFO), pytest.raises(DBAPIError) as caught:
        operation()
    assert caught.value is error and not caplog.records


def test_known_operation_counter_is_preserved_and_bounded(caplog):
    async def scenario():
        runner = BoundedCallRunner(1, max_waiters=0)
        await runner._semaphore.acquire()

        def commit_generation_text():
            pass

        runner._rejection_counts[("commit_generation_text", "queue_full")] = 1_000_000
        try:
            with pytest.raises(BoundedCallCapacityExceeded):
                await runner.run(commit_generation_text, "private argument")
        finally:
            runner._semaphore.release()
            await runner.close()

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    event = json.loads(caplog.records[-1].message)
    assert event["operationName"] == "commit_generation_text"
    assert event["count"] == 1_000_000
    assert "private" not in caplog.text


def test_execution_rejections_are_named_rather_than_labelled_other(caplog):
    """run_one_ready is the execution entry point, so its refusals must say so.

    It was missing from the known operation names, and every refusal raised
    against it was published as operationName="other", indistinguishable from
    anything else the runner turned away.
    """

    async def scenario():
        runner = BoundedCallRunner(1, max_waiters=0)
        await runner._semaphore.acquire()

        def run_one_ready(*, recover_expired=False, pass_id=None):
            raise AssertionError("must not execute")

        try:
            with pytest.raises(BoundedCallCapacityExceeded):
                await runner.run(run_one_ready)
        finally:
            runner._semaphore.release()
            await runner.close()

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    event = json.loads(caplog.records[-1].message)
    assert event["operationName"] == "run_one_ready"
    assert event["rejectionReason"] == "queue_full"
