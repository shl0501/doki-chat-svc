"""The database owns lifecycle admission accounting, including legacy writers."""

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_lifecycle_counter_retained_until_exact_ack(pg_clean):
    from tests.support.lifecycle_commands import finalize_command, lifecycle_store
    from tests.support.run_scenarios import created_run

    lifecycle, repository = lifecycle_store(pg_clean)
    created_run(repository, "counter-life")
    lifecycle.accept(finalize_command("counter-op", run_id="counter-life"))
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='lifecycle'")
            )
            == 1
        )
    # Admission replay must not reserve twice.
    lifecycle.accept(finalize_command("counter-op", run_id="counter-life"))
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
    from tests.support.lifecycle_commands import finalize_command, lifecycle_store
    from tests.support.run_scenarios import created_run

    lifecycle, repository = lifecycle_store(pg_clean)
    for i in range(3):
        created_run(repository, f"legacy-counter-{i}", user_id=f"legacy-owner-{i}")
    for i in range(2):
        lifecycle.accept(
            finalize_command(
                f"legacy-op-{i}", run_id=f"legacy-counter-{i}", user_id=f"legacy-owner-{i}"
            )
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
        lifecycle.accept(
            finalize_command("new-op", run_id="legacy-counter-2", user_id="legacy-owner-2")
        )
    assert backfill_lifecycle(pg_clean, batch=1) == 1
    with pytest.raises(LifecycleBacklogFull):
        lifecycle.accept(
            finalize_command("new-op", run_id="legacy-counter-2", user_id="legacy-owner-2")
        )
    assert backfill_lifecycle(pg_clean, batch=1) == 1
    assert backfill_lifecycle(pg_clean, batch=1) == 0
    with pg_clean.connect() as conn:
        assert conn.execute(
            sa.text("SELECT used,hard_limit FROM runtime.capacity_counters WHERE scope='lifecycle'")
        ).one() == (2, 1)
    # Existing accepted identity survives policy debt; new work does not.
    lifecycle.accept(
        finalize_command("legacy-op-0", run_id="legacy-counter-0", user_id="legacy-owner-0")
    )
    with pytest.raises(LifecycleBacklogFull):
        lifecycle.accept(
            finalize_command("new-op", run_id="legacy-counter-2", user_id="legacy-owner-2")
        )


def test_opposite_order_ack_batches_release_exactly_once(pg_clean):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from relationship_quest_chat.adapters.storage.postgres.lifecycle import LifecycleAck
    from tests.support.lifecycle_commands import close_command, lifecycle_store
    from tests.support.run_scenarios import created_run

    lifecycle, repository = lifecycle_store(pg_clean)
    for i in range(2):
        created_run(repository, f"ack-counter-{i}")
        lifecycle.accept(close_command(f"ack-op-{i}", f"ack-counter-{i}"))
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


def test_assessment_counters_follow_exact_credit_transfer_and_projection(pg_clean):
    from tests.support.generation_jobs import commit_ready_text, configure, start
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    repo = postgres_contract_repository(pg_clean)
    created_run(repo, "assessment-counter", user_id="counter-member")
    configure(repo, global_limit=2, member_limit=2, members=("counter-member",))
    job = start(repo, "assessment-counter").job
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='assessment'")
            )
            == 1
        )
        assert (
            conn.scalar(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters "
                    "WHERE scope='assessment_member:counter-member'"
                )
            )
            == 1
        )
    commit_ready_text(repo, "assessment-counter", job.job_id, job, text="committed")
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='assessment'")
            )
            == 1
        )
        assert (
            conn.scalar(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters "
                    "WHERE scope='assessment_run:assessment-counter'"
                )
            )
            == 1
        )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.chapter_runs SET assessed_through_turn=1 "
                "WHERE id='assessment-counter'"
            )
        )
    assert repo.assessment_admission_snapshot()["outstanding"] == 0
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='assessment'")
            )
            == 0
        )


def test_twenty_assessment_admissions_share_one_global_slot(pg_clean):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from relationship_quest_chat.ports.chapter_run_repository import AssessmentCapacityExceeded
    from tests.support.generation_jobs import configure, start
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    repo = postgres_contract_repository(pg_clean)
    members = tuple(f"cap-member-{i}" for i in range(20))
    for i, member in enumerate(members):
        created_run(repo, f"cap-assessment-{i}", user_id=member)
    configure(repo, global_limit=1, member_limit=1, members=members)
    barrier = Barrier(20)

    def admit(i):
        barrier.wait(timeout=5)
        try:
            return start(repo, f"cap-assessment-{i}").job.job_id
        except AssessmentCapacityExceeded:
            return None

    with ThreadPoolExecutor(max_workers=20) as pool:
        admitted = list(pool.map(admit, range(20)))
    assert sum(value is not None for value in admitted) == 1
    assert repo.assessment_admission_snapshot()["outstanding"] == 1


def test_assessment_policy_shrink_keeps_accepted_debt(pg_clean):
    from relationship_quest_chat.ports.chapter_run_repository import (
        AdmissionPolicy,
        AssessmentCapacityExceeded,
    )
    from tests.support.generation_jobs import configure, start
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    repo = postgres_contract_repository(pg_clean)
    for i in range(3):
        created_run(repo, f"debt-assessment-{i}", user_id=f"debt-member-{i}")
    members = tuple(f"debt-member-{i}" for i in range(3))
    configure(repo, global_limit=2, member_limit=2, members=members)
    start(repo, "debt-assessment-0")
    start(repo, "debt-assessment-1")
    repo.configure_assessment_admission(
        AdmissionPolicy(mode="enforce", global_limit=1, member_limit=1, enforce_members=members),
        actor="test",
        reason="shrink capacity",
        expected_version=1,
    )
    with pg_clean.connect() as conn:
        assert conn.execute(
            sa.text(
                "SELECT used,hard_limit FROM runtime.capacity_counters WHERE scope='assessment'"
            )
        ).one() == (2, 1)
    with pg_clean.connect() as conn:
        assert conn.execute(
            sa.text(
                "SELECT DISTINCT policy_version FROM runtime.assessment_admission_credits "
                "WHERE state='RESERVED'"
            )
        ).scalars().all() == [1]
    with pytest.raises(AssessmentCapacityExceeded):
        start(repo, "debt-assessment-2")
    assert repo.assessment_admission_snapshot()["outstanding"] == 2


def test_explicit_reconciliation_detects_drift_without_repair(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.admission import reconcile
    from tests.support.generation_jobs import configure, start
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    repo = postgres_contract_repository(pg_clean)
    created_run(repo, "reconcile-credit", user_id="member")
    configure(repo)
    start(repo, "reconcile-credit")
    assert reconcile(pg_clean)["consistent"]
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text("UPDATE runtime.capacity_counters SET used=used+1 WHERE scope='assessment'")
        )
    report = reconcile(pg_clean)
    assert not report["consistent"]
    assert report["mismatches"] == [{"scope": "assessment", "expected": 1, "actual": 2}]
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='assessment'")
            )
            == 2
        )
