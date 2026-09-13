"""Admission that also executes: the accept-and-execute contract against PostgreSQL.

A FINALIZE that needs only one transaction is settled inside admission and its
result is leased to the caller. Everything the drain consumer would have done
later is either done here under the same locks, or left exactly as admission
alone would have left it.
"""

from __future__ import annotations

from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
    LifecycleAck,
    LifecycleCommandState,
)
from relationship_quest_chat.domain.chapter.settlement import SettlementNotReady
from tests.support.lifecycle_commands import finalize_command, lifecycle_store
from tests.support.run_scenarios import commit_turn, created_run

pytestmark = pytest.mark.pg


def _row(pg_clean, operation_id: str):
    table = schema.lifecycle_commands
    with pg_clean.connect() as conn:
        return conn.execute(
            sa.select(table).where(table.c.operation_id == operation_id)
        ).mappings().one()


def test_a_ready_finalize_is_settled_and_leased_inside_admission(pg_clean):
    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "inline-run")

    acceptance = lifecycle.accept_and_execute(finalize_command("inline-op", "inline-run"))

    assert acceptance.executed
    assert acceptance.status.state is LifecycleCommandState.SUCCEEDED
    completion = acceptance.completion
    assert completion is not None
    assert completion.operation_id == "inline-op"
    assert completion.run_id == "inline-run"
    assert completion.result["kind"] in {"SETTLED", "CLOSED"}
    row = _row(pg_clean, "inline-op")
    assert row["state"] == LifecycleCommandState.SUCCEEDED.value
    assert row["claim_token"] is None
    assert str(row["completion_claim_token"]) == completion.claim_token
    assert row["result_digest"] == completion.result_digest
    # Nothing is left for the drain, and the claim lane does not hand the leased
    # result out a second time while the lease is live.
    assert lifecycle.run_one_ready().claimed == 0
    assert lifecycle.claim_completions(limit=20) == ()
    # The lease the caller received is a real one: the ordinary ACK retires it.
    acked = lifecycle.ack_completions(
        [
            LifecycleAck(
                operation_id=completion.operation_id,
                claim_token=completion.claim_token,
                result_version=completion.result_version,
                result_digest=completion.result_digest,
            )
        ]
    )
    assert acked == ("inline-op",)
    assert _row(pg_clean, "inline-op")["acked_at"] is not None


def test_a_finalize_that_must_wait_commits_its_waiting_state_for_the_drain(pg_clean):
    lifecycle, repository = lifecycle_store(pg_clean)
    runtime, snapshot, version = created_run(repository, "inline-wait-run")
    commit_turn(
        repository, runtime, "inline-wait-run", snapshot, version,
        user_message="오늘 만나서 반가워요.",
        character_dialogue="저도요, 천천히 이야기해봐요.",
        client_message_id="inline-wait-cm-1", enqueue=False,
    )

    acceptance = lifecycle.accept_and_execute(
        finalize_command("inline-wait-op", "inline-wait-run")
    )

    assert acceptance.executed
    assert acceptance.completion is None
    assert acceptance.status.state is LifecycleCommandState.WAITING_ASSESSMENT
    row = _row(pg_clean, "inline-wait-op")
    assert row["state"] == LifecycleCommandState.WAITING_ASSESSMENT.value
    assert row["claim_token"] is None
    # The readiness filter is unchanged: the parked command is not claimable yet.
    assert lifecycle.run_one_ready().claimed == 0


def test_a_finalize_refused_by_settlement_leaves_the_run_resolving_at_its_cutoff(pg_clean):
    """The one transition persisted on its own: ACTIVE -> RESOLVING before the wait.

    Settlement raises SettlementNotReady after begin_finalization already produced
    the RESOLVING snapshot. That snapshot must reach disk with the header the
    caller loaded, so the drain later finds a RESOLVING run whose derived cutoff
    is the one the parked command recorded.
    """

    lifecycle, repository = lifecycle_store(pg_clean)
    _, _, version_before = created_run(repository, "inline-refused-run")

    def refuse(snapshot, *, terminal_action_present):
        raise SettlementNotReady("assessment still pending")

    lifecycle._runtime.settle = refuse
    acceptance = lifecycle.accept_and_execute(
        finalize_command("inline-refused-op", "inline-refused-run")
    )

    assert acceptance.executed
    assert acceptance.completion is None
    assert acceptance.status.state is LifecycleCommandState.WAITING_ASSESSMENT
    row = _row(pg_clean, "inline-refused-op")
    assert row["state"] == LifecycleCommandState.WAITING_ASSESSMENT.value
    assert row["cutoff_turn"] is not None
    runs = schema.chapter_runs
    with pg_clean.connect() as conn:
        run_row = conn.execute(
            sa.select(runs.c.status, runs.c.state_version)
            .where(runs.c.id == "inline-refused-run")
        ).mappings().one()
    assert run_row["status"] == "RESOLVING"
    assert run_row["state_version"] == version_before + 1
    # The cutoff is derived from the stored RESOLVING state, not a column of its
    # own; the reloaded snapshot carries the cutoff the parked command recorded.
    reloaded = repository.load_run("inline-refused-run").snapshot
    assert reloaded.settlement_cutoff_turn is not None
    assert reloaded.settlement_cutoff_turn == row["cutoff_turn"]


def test_an_execution_error_is_rolled_back_to_the_admitted_barrier(pg_clean):
    """The savepoint keeps admission durable when the attempt itself fails."""

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "inline-fail-run")
    original = lifecycle._advance_locked

    def broken(conn, row, *, waiting=None):
        raise RuntimeError("attempt failed inside admission")

    lifecycle._advance_locked = broken
    acceptance = lifecycle.accept_and_execute(
        finalize_command("inline-fail-op", "inline-fail-run")
    )

    assert acceptance.executed
    assert acceptance.completion is None
    assert acceptance.status.state is LifecycleCommandState.PENDING
    row = _row(pg_clean, "inline-fail-op")
    assert row["state"] == LifecycleCommandState.PENDING.value
    assert row["failure_count"] == 0
    # The drain consumer takes over exactly as if admission alone had happened.
    lifecycle._advance_locked = original
    progress = lifecycle.run_one_ready()
    assert progress.claimed == 1 and progress.succeeded == 1
    assert _row(pg_clean, "inline-fail-op")["state"] == LifecycleCommandState.SUCCEEDED.value


def test_a_replayed_operation_executes_nothing_and_returns_the_existing_result(pg_clean):
    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "inline-replay-run")
    command = finalize_command("inline-replay-op", "inline-replay-run")
    first = lifecycle.accept_and_execute(command)
    assert first.completion is not None

    # While the first lease is live, a replay is handed that same lease: a retry
    # after a lost response sees exactly what the lost response carried.
    replay = lifecycle.accept_and_execute(command)
    assert not replay.executed
    assert replay.status.state is LifecycleCommandState.SUCCEEDED
    assert replay.completion is not None
    assert replay.completion.claim_token == first.completion.claim_token
    assert str(_row(pg_clean, "inline-replay-op")["completion_claim_token"]) == (
        first.completion.claim_token
    )

    # Once that lease has lapsed, a retrying caller gets a fresh one.
    table = schema.lifecycle_commands
    with pg_clean.begin() as conn:
        conn.execute(
            sa.update(table)
            .where(table.c.operation_id == "inline-replay-op")
            .values(completion_claim_until=sa.text("clock_timestamp() - interval '1 second'"))
        )
    again = lifecycle.accept_and_execute(command)
    assert not again.executed
    assert again.completion is not None
    assert again.completion.claim_token != first.completion.claim_token
    assert UUID(again.completion.claim_token)
    assert again.completion.result_digest == first.completion.result_digest


def test_plain_accept_still_only_persists_the_barrier(pg_clean):
    return _plain_accept_only_persists(pg_clean)


def test_two_admissions_of_independent_runs_execute_at_the_same_time(pg_clean):
    """The lifecycle counter no longer serialises admission transactions.

    Each admission stops inside its own execution and waits for the other to
    arrive. Before migration 0022 the second insert blocked on the counter row
    the first transaction held until commit, so the barrier could only break.
    """
    import threading

    lifecycle, repository = lifecycle_store(pg_clean)
    for run_id, user_id in (("inline-par-a", "user_alice"), ("inline-par-b", "user_bob")):
        created_run(repository, run_id, user_id=user_id)
    # The counter rows exist once per database; pg_clean truncated them. Two
    # transactions racing to create one would wait on each other's insert, a
    # first-use event that is not the admission serialisation under test. The
    # run-state channel is likewise created by the first producer of a run,
    # which in production is the opening generation, so it is created here
    # first: its two slot reservations touch the run_state_delivery counter.
    from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
        register_producer,
    )

    with pg_clean.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO runtime.capacity_counters(scope,hard_limit) "
            "VALUES('lifecycle',10000),('run_state_delivery',10000) ON CONFLICT DO NOTHING"
        ))
        for run_id in ("inline-par-a", "inline-par-b"):
            register_producer(conn, run_id, "generation:seed", kind="generation", enable=True)
    both_inside = threading.Barrier(2, timeout=10)
    original = lifecycle._advance_locked

    def traced(conn, row, *, waiting=None):
        both_inside.wait()
        return original(conn, row, waiting=waiting)

    lifecycle._advance_locked = traced
    results, failures = [], []

    def admit(operation_id, run_id, user_id):
        try:
            command = finalize_command(operation_id, run_id, user_id=user_id)
            results.append(lifecycle.accept_and_execute(command))
        except BaseException as error:  # noqa: BLE001 - reported, not swallowed
            failures.append(error)

    threads = [
        threading.Thread(target=admit, args=("inline-par-op-a", "inline-par-a", "user_alice")),
        threading.Thread(target=admit, args=("inline-par-op-b", "inline-par-b", "user_bob")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert all(not thread.is_alive() for thread in threads)
    assert failures == []
    assert [r.status.state for r in results] == [LifecycleCommandState.SUCCEEDED] * 2
    with pg_clean.connect() as conn:
        assert conn.scalar(
            sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='lifecycle'")
        ) == 2


def _plain_accept_only_persists(pg_clean):
    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "inline-plain-run")

    status = lifecycle.accept(finalize_command("inline-plain-op", "inline-plain-run"))

    assert status.state is LifecycleCommandState.PENDING
    assert _row(pg_clean, "inline-plain-op")["state"] == LifecycleCommandState.PENDING.value
    assert lifecycle.run_one_ready().claimed == 1
