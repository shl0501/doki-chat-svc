"""R02 evidence: the single-claim execution contract against real PostgreSQL.

Ordering is fixed with threading.Barrier and threading.Event, never with sleeps, so
a passing result here is a structural one. The runner and its slots are not
involved: this file asks what one claim does, and what two consumers do to each
other, at the store level.
"""

from __future__ import annotations

import threading
from uuid import uuid4

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LIFECYCLE_CLAIM_LIMIT,
    LifecycleCommandConflict,
    LifecycleCommandState,
    _WorkClaim,
)
from tests.support.lifecycle_commands import finalize_command, lifecycle_store
from tests.support.run_scenarios import commit_turn, created_run

pytestmark = pytest.mark.pg


def _row(pg_clean, operation_id: str):
    table = schema.lifecycle_commands
    with pg_clean.connect() as conn:
        return conn.execute(
            sa.select(table).where(table.c.operation_id == operation_id)
        ).mappings().one()


def _expire_the_lease(pg_clean, operation_id: str) -> None:
    """Move an existing lease into the past. No command state is invented."""

    table = schema.lifecycle_commands
    with pg_clean.begin() as conn:
        conn.execute(
            sa.update(table)
            .where(table.c.operation_id == operation_id)
            .values(claim_until=sa.text("clock_timestamp() - interval '1 second'"))
        )


def _two_ready_runs(pg_clean):
    """Two independent runs, each with one ready command, as R00 built them.

    The runs belong to different owners because one owner may hold only one open
    run per character. That is what makes them independent: no shared aggregate,
    run row or lock.
    """
    lifecycle, repository = lifecycle_store(pg_clean)
    for run_id, operation_id, user_id in (
        ("one-run-a", "one-op-a", "user_alice"),
        ("one-run-b", "one-op-b", "user_bob"),
    ):
        created_run(repository, run_id, user_id=user_id)
        lifecycle.accept(finalize_command(operation_id, run_id, user_id=user_id))
    return lifecycle


def test_run_one_ready_claims_and_executes_exactly_one_command(pg_clean):
    """claimed is 0 or 1. Two ready commands take two calls, never one batch."""

    lifecycle = _two_ready_runs(pg_clean)
    first = lifecycle.run_one_ready()
    second = lifecycle.run_one_ready()
    third = lifecycle.run_one_ready()

    assert first.claimed == 1
    assert second.claimed == 1
    assert third.claimed == 0
    assert first.succeeded + second.succeeded == 2
    for operation_id in ("one-op-a", "one-op-b"):
        assert _row(pg_clean, operation_id)["state"] == LifecycleCommandState.SUCCEEDED.value


def test_two_single_claim_consumers_execute_independent_runs_at_the_same_time(pg_clean):
    """The inverted R00 result, proven by a barrier rather than by a timeout.

    Each consumer stops inside its own execution and waits for the other to arrive.
    If the two executions could not overlap, the barrier would break instead of
    releasing, so this cannot pass on timing luck.
    """

    lifecycle = _two_ready_runs(pg_clean)
    both_inside = threading.Barrier(2, timeout=30)
    original = lifecycle._run_claim
    overlapped: list[str] = []
    lock = threading.Lock()

    def traced(claim, **kwargs):
        both_inside.wait()
        with lock:
            overlapped.append(claim.operation_id)
        return original(claim, **kwargs)

    lifecycle._run_claim = traced
    results: list = []
    failures: list[BaseException] = []

    def consume():
        try:
            results.append(lifecycle.run_one_ready())
        except BaseException as error:  # noqa: BLE001 - reported, not swallowed
            failures.append(error)

    threads = [
        threading.Thread(target=consume, name=f"r02-one-ready-{index}") for index in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert all(not thread.is_alive() for thread in threads)
    assert failures == []
    assert sorted(overlapped) == ["one-op-a", "one-op-b"]
    assert sum(result.claimed for result in results) == 2


def test_two_single_claim_consumers_never_execute_the_same_run_twice(pg_clean):
    """Same run, same lock order, same answer as before R02: exactly one execution."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "one-same-run")
    lifecycle.accept(finalize_command("one-same-op", "one-same-run"))

    original = lifecycle._run_claim
    concurrent = threading.Semaphore(1)
    entered = threading.Barrier(2, timeout=30)
    overlapped: list[str] = []
    executions: list[str] = []
    lock = threading.Lock()

    def traced(claim, **kwargs):
        if not concurrent.acquire(blocking=False):
            with lock:
                overlapped.append(claim.operation_id)
        try:
            with lock:
                executions.append(claim.operation_id)
            return original(claim, **kwargs)
        finally:
            concurrent.release()

    lifecycle._run_claim = traced
    results: list = []

    def consume():
        # Both consumers reach the claim query together, so the race is real.
        entered.wait()
        results.append(lifecycle.run_one_ready())

    threads = [threading.Thread(target=consume, name=f"r02-same-{index}") for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert all(not thread.is_alive() for thread in threads)
    assert overlapped == []
    assert executions == ["one-same-op"]
    assert sum(result.claimed for result in results) == 1


def test_a_run_already_holding_a_lifecycle_command_rejects_a_second_operation(pg_clean):
    """Single-claim execution cannot run two operations of one run: there is one."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "one-dup-run")
    lifecycle.accept(finalize_command("one-dup-op", "one-dup-run"))
    with pytest.raises(LifecycleCommandConflict):
        lifecycle.accept(finalize_command("one-dup-op-2", "one-dup-run"))
    assert lifecycle.run_one_ready().claimed == 1
    assert lifecycle.run_one_ready().claimed == 0


def test_a_claim_abandoned_by_a_crash_waits_for_its_lease_to_expire(pg_clean):
    """A claim whose process died holds its lease; the next attempt counts up."""

    lifecycle = _two_ready_runs(pg_clean)
    abandoned = lifecycle._claim_work(limit=1)
    assert len(abandoned) == 1
    assert abandoned[0].attempt_count == 1
    lost = abandoned[0].operation_id

    # The surviving consumer takes the other run and cannot take the leased one.
    assert lifecycle.run_one_ready().claimed == 1
    assert lifecycle.run_one_ready().claimed == 0
    assert _row(pg_clean, lost)["state"] != LifecycleCommandState.SUCCEEDED.value

    _expire_the_lease(pg_clean, lost)
    reclaimed = lifecycle.run_one_ready()
    assert reclaimed.claimed == 1
    row = _row(pg_clean, lost)
    assert row["attempt_count"] == 2
    assert row["state"] == LifecycleCommandState.SUCCEEDED.value


def test_a_stale_claim_token_executes_nothing(pg_clean):
    """Fencing is unchanged: the lease is re-read under the command lock."""

    lifecycle = _two_ready_runs(pg_clean)
    claims = lifecycle._claim_work(limit=1)
    held = claims[0]
    stale = _WorkClaim(held.operation_id, uuid4(), held.attempt_count, run_id=held.run_id)

    assert lifecycle._run_claim(stale) is LifecycleCommandState.PENDING
    row = _row(pg_clean, held.operation_id)
    assert row["state"] == LifecycleCommandState.PENDING.value
    assert row["claim_token"] == held.claim_token


def test_a_command_that_returns_to_waiting_releases_its_claim(pg_clean):
    """A claim that goes back to durable waiting frees the command and the call.

    The readiness filter is the one run_ready used, so the parked command is not
    claimed again until its cutoff is reached.
    """

    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "one-wait-run")
    commit_turn(
        repository, runtime, "one-wait-run", snapshot, version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="one-wait-cm-1", enqueue=False,
    )
    lifecycle.accept(finalize_command("one-wait-op", "one-wait-run"))

    progress = lifecycle.run_one_ready()
    assert progress.claimed == 1
    assert progress.waiting == 1
    row = _row(pg_clean, "one-wait-op")
    assert row["state"] == LifecycleCommandState.WAITING_ASSESSMENT.value
    assert row["claim_token"] is None
    assert lifecycle.run_one_ready().claimed == 0


def test_an_emit_failure_after_the_commit_leaves_the_durable_success_alone(pg_clean):
    """The terminal event is emitted after the transaction, so a failure there
    must not rewrite a committed success or manufacture a retry."""

    lifecycle = _two_ready_runs(pg_clean)

    def broken(_row):
        raise RuntimeError("emit failed after the commit")

    lifecycle._emit_terminal_event = broken
    progress = lifecycle.run_one_ready()

    assert progress.claimed == 1
    succeeded = [
        operation_id
        for operation_id in ("one-op-a", "one-op-b")
        if _row(pg_clean, operation_id)["state"] == LifecycleCommandState.SUCCEEDED.value
    ]
    assert len(succeeded) == 1
    row = _row(pg_clean, succeeded[0])
    # The success committed before the emit was attempted, and the failed emit
    # changed no row: the fenced out retry matches nothing.
    assert row["failure_count"] == 0
    assert row["claim_token"] is None
    # The caller counts an execution that raised as waiting. That accounting is
    # the one run_ready already had, and it does not touch the durable row.
    assert progress.waiting == 1


def test_the_global_recovery_sweep_is_not_repeated_for_every_claim(pg_clean):
    """It keeps its own period and batch; the per-run check stays on every claim."""

    lifecycle = _two_ready_runs(pg_clean)
    repository = lifecycle._repository
    original = repository.recover_expired_inline_generation_leases
    calls: list[dict] = []

    def traced(**kwargs):
        calls.append(kwargs)
        return original(**kwargs)

    repository.recover_expired_inline_generation_leases = traced
    try:
        lifecycle.run_one_ready()
        per_claim = list(calls)
        lifecycle.run_one_ready(recover_expired=True)
        scheduled = calls[len(per_claim):]
    finally:
        repository.recover_expired_inline_generation_leases = original

    # A plain claim performs the per-run necessity check and nothing global.
    assert per_claim == [{"run_id": per_claim[0].get("run_id"), "batch": 1}]
    assert per_claim[0]["run_id"] in {"one-run-a", "one-run-b"}
    # The scheduled sweep keeps the batch run_ready used, and the per-run check
    # still happens for the command that executes.
    assert scheduled[0] == {"batch": LIFECYCLE_CLAIM_LIMIT}
    assert len(scheduled) == 2
