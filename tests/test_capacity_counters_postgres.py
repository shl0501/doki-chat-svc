"""The database owns lifecycle admission accounting, including legacy writers."""

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_lifecycle_counter_retained_until_exact_ack(pg_clean):
    from tests.test_lifecycle_commands_postgres import _created, _finalize, _store

    lifecycle, repository = _store(pg_clean)
    _created(repository, "counter-life")
    lifecycle.accept(_finalize("counter-op", run_id="counter-life"))
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='lifecycle'")
            )
            == 1
        )
    # Admission replay must not reserve twice.
    lifecycle.accept(_finalize("counter-op", run_id="counter-life"))
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='lifecycle'")
            )
            == 1
        )


def test_database_reservation_is_idempotent_and_rollback_owned(pg_clean):
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO runtime.capacity_counters(scope,hard_limit) VALUES ('db-test',1)")
        )
        first = conn.scalar(sa.text("SELECT runtime.reserve_capacity('db-test','one',NULL,false)"))
        assert first == conn.scalar(
            sa.text("SELECT runtime.reserve_capacity('db-test','one',NULL,false)")
        )
        assert (
            conn.scalar(sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='db-test'"))
            == 1
        )
        assert conn.scalar(
            sa.text("SELECT runtime.release_capacity(:id,'RESERVED')"), {"id": first}
        )
        assert not conn.scalar(
            sa.text("SELECT runtime.release_capacity(:id,'RESERVED')"), {"id": first}
        )


def test_legacy_cutover_pauses_new_work_and_backfills_bounded_debt(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import (
        backfill_lifecycle,
    )
    from relationship_quest_chat.adapters.storage.postgres.lifecycle import LifecycleBacklogFull
    from tests.test_lifecycle_commands_postgres import _created, _finalize, _store

    lifecycle, repository = _store(pg_clean)
    for i in range(3):
        _created(repository, f"legacy-counter-{i}", user_id=f"legacy-owner-{i}")
    for i in range(2):
        lifecycle.accept(
            _finalize(f"legacy-op-{i}", run_id=f"legacy-counter-{i}", user_id=f"legacy-owner-{i}")
        )
    # Represent pre-cutover accepted commands, without inventing new run identities.
    with pg_clean.begin() as conn:
        rows = (
            conn.execute(
                sa.text(
                    "UPDATE runtime.lifecycle_commands SET capacity_reservation_id=NULL "
                    "RETURNING operation_id"
                )
            )
            .scalars()
            .all()
        )
        for operation in rows:
            conn.execute(
                sa.text(
                    "SELECT runtime.release_capacity(reservation_id,'RESERVED') "
                    "FROM runtime.capacity_reservations WHERE scope='lifecycle' AND identity=:op"
                ),
                {"op": operation},
            )
        conn.execute(
            sa.text("UPDATE runtime.capacity_counters SET hard_limit=1 WHERE scope='lifecycle'")
        )
    with pytest.raises(LifecycleBacklogFull):
        lifecycle.accept(_finalize("new-op", run_id="legacy-counter-2", user_id="legacy-owner-2"))
    assert backfill_lifecycle(pg_clean, batch=1) == 1
    with pytest.raises(LifecycleBacklogFull):
        lifecycle.accept(_finalize("new-op", run_id="legacy-counter-2", user_id="legacy-owner-2"))
    assert backfill_lifecycle(pg_clean, batch=1) == 1
    assert backfill_lifecycle(pg_clean, batch=1) == 0
    with pg_clean.connect() as conn:
        assert conn.execute(
            sa.text("SELECT used,hard_limit FROM runtime.capacity_counters WHERE scope='lifecycle'")
        ).one() == (2, 1)
    # Existing accepted identity survives policy debt; new work does not.
    lifecycle.accept(_finalize("legacy-op-0", run_id="legacy-counter-0", user_id="legacy-owner-0"))
    with pytest.raises(LifecycleBacklogFull):
        lifecycle.accept(_finalize("new-op", run_id="legacy-counter-2", user_id="legacy-owner-2"))


def test_opposite_order_ack_batches_release_exactly_once(pg_clean):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from relationship_quest_chat.adapters.storage.postgres.lifecycle import LifecycleAck
    from tests.test_lifecycle_commands_postgres import _close, _created, _store

    lifecycle, repository = _store(pg_clean)
    for i in range(2):
        _created(repository, f"ack-counter-{i}")
        lifecycle.accept(_close(f"ack-op-{i}", f"ack-counter-{i}"))
        assert lifecycle.run_ready(limit=20).succeeded == 1
    completions = lifecycle.claim_completions(limit=20)
    assert len(completions) == 2
    acks = [
        LifecycleAck(
            operation_id=c.operation_id,
            claim_token=c.claim_token,
            result_version=c.result_version,
            result_digest=c.result_digest,
        )
        for c in completions
    ]
    barrier = Barrier(2)

    def ack(items):
        barrier.wait(timeout=2)
        return lifecycle.ack_completions(items)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(ack, [acks, list(reversed(acks))]))
    assert all(len(result) == 2 for result in results)
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='lifecycle'")
            )
            == 0
        )
