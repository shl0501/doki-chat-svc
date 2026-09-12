"""R00 evidence: how the current lifecycle drain orders independent runs.

These are deterministic structural reproductions, not performance measurements.
Execution order is fixed with `threading.Event`, so nothing here passes or fails
because of how fast the host happens to be.
"""

from __future__ import annotations

import threading

import pytest

from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LIFECYCLE_CLAIM_LIMIT,
)
from tests.support.lifecycle_commands import finalize_command, lifecycle_store
from tests.support.run_scenarios import created_run

pytestmark = pytest.mark.pg


def _two_ready_runs(pg_clean):
    """Two independent runs, each with one ready lifecycle command.

    The two runs belong to different owners, because one owner may hold only one
    open run per character. That is what makes them independent: they share no
    aggregate, run row or lock.
    """
    lifecycle, repository = lifecycle_store(pg_clean)
    for run_id, operation_id, user_id in (
        ("drain-run-a", "drain-op-a", "user_alice"),
        ("drain-run-b", "drain-op-b", "user_bob"),
    ):
        created_run(repository, run_id, user_id=user_id)
        lifecycle.accept(finalize_command(operation_id, run_id, user_id=user_id))
    return lifecycle


def _trace_executions(lifecycle, *, release):
    """Record start/finish order and block whichever operation executes first.

    `_claim_work` returns the rows of an `UPDATE ... RETURNING`, whose order is
    not the ordering used to select them, so the test never assumes which claim
    the batch runs first. Holding the first entrant makes the reproduction
    independent of that, and the question being asked is the same either way:
    while one claimed command is held, may another claimed command start?
    """
    original = lifecycle._run_claim
    order: list[tuple[str, str]] = []
    started = {"drain-op-a": threading.Event(), "drain-op-b": threading.Event()}
    first_started = threading.Event()
    lock = threading.Lock()
    held: list[str] = []

    def traced(claim):
        with lock:
            order.append(("start", claim.operation_id))
            first = not held
            if first:
                held.append(claim.operation_id)
        started[claim.operation_id].set()
        if first:
            first_started.set()
            assert release.wait(30), "the held execution was never released"
        try:
            return original(claim)
        finally:
            with lock:
                order.append(("finish", claim.operation_id))

    lifecycle._run_claim = traced
    return order, started, held, first_started


def test_serial_drain_blocks_an_independent_run_until_the_first_finishes(pg_clean):
    """CHARACTERIZATION of today's serial drain. Stage R02 owns inverting this.

    `run_ready` claims a batch and then executes those claims one after another in
    a for loop on the single thread that entered it. While run A's execution is
    held, run B's execution does not start, even though B is an entirely separate
    run with no lock, aggregate or state in common with A.

    This test pins the current behavior so the change that fixes it is visible.
    When stage R02 gives each ready command its own execution consumer, R02 must
    invert the two assertions marked below to "B starts while A is held" and
    "the recorded order interleaves". R02 owns that edit; R00 only records that
    today the answer is no.
    """
    lifecycle = _two_ready_runs(pg_clean)
    release = threading.Event()
    order, started, held, first_started = _trace_executions(lifecycle, release=release)
    progress: list = []
    drain = threading.Thread(
        target=lambda: progress.append(lifecycle.run_ready(limit=LIFECYCLE_CLAIM_LIMIT)),
        name="r00-drain",
    )
    drain.start()
    try:
        assert first_started.wait(30), "no execution began"
        first = held[0]
        other = next(name for name in started if name != first)
        # R02 inverts this: after R02 an independent run must start here.
        assert not started[other].wait(2), (
            "the second run started while the first was held; the serial drain no longer blocks "
            "independent runs and this characterization must be inverted"
        )
    finally:
        release.set()
        drain.join(60)
    assert not drain.is_alive()

    # R02 inverts this too: the order must be allowed to interleave afterwards.
    assert order == [
        ("start", first),
        ("finish", first),
        ("start", other),
        ("finish", other),
    ]
    assert progress[0].claimed == 2


def test_same_run_commands_stay_serialized_under_the_existing_lock_order(pg_clean):
    """The same run is never executed twice at once, before or after R02.

    Two drain consumers race for the same ready command. `_claim_work` takes the
    row with `FOR UPDATE SKIP LOCKED` and `_run_claim` re-checks the lease under
    the aggregate, run and command locks, so exactly one consumer executes it.
    R02 may let different runs overlap; it must not change this result.
    """
    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "same-run")
    lifecycle.accept(finalize_command("same-op", "same-run"))

    original = lifecycle._run_claim
    concurrent = threading.Semaphore(1)
    entered = threading.Barrier(2, timeout=30)
    overlapped: list[str] = []
    executions: list[str] = []
    lock = threading.Lock()

    def traced(claim):
        if not concurrent.acquire(blocking=False):
            with lock:
                overlapped.append(claim.operation_id)
        try:
            with lock:
                executions.append(claim.operation_id)
            return original(claim)
        finally:
            concurrent.release()

    lifecycle._run_claim = traced

    results: list = []

    def drain():
        # Both consumers reach the claim query together, so the race is real
        # rather than two calls that simply happened to run one after the other.
        entered.wait()
        results.append(lifecycle.run_ready(limit=LIFECYCLE_CLAIM_LIMIT))

    threads = [threading.Thread(target=drain, name=f"r00-same-{index}") for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert all(not thread.is_alive() for thread in threads)

    assert overlapped == []
    assert executions == ["same-op"]
    assert sum(result.claimed for result in results) == 1
