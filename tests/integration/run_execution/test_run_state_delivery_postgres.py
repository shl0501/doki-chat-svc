import pytest
import sqlalchemy as sa

from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_control_version_tracks_cursor_without_invalidating_generation_cas(pg_clean):
    created_run(postgres_contract_repository(pg_clean), "state-run")
    with pg_clean.begin() as conn:
        before = conn.execute(
            sa.text(
                "SELECT state_version,COALESCE(control_version,state_version) AS control_version "
                "FROM runtime.chapter_runs WHERE id='state-run'"
            )
        ).one()
        conn.execute(
            sa.text("UPDATE runtime.chapter_runs SET assessed_through_turn=1 WHERE id='state-run'")
        )
        after = conn.execute(
            sa.text(
                "SELECT state_version,COALESCE(control_version,state_version) AS control_version "
                "FROM runtime.chapter_runs WHERE id='state-run'"
            )
        ).one()
    assert after.state_version == before.state_version
    assert after.control_version == before.control_version + 1


def test_ack_keeps_future_publication_capacity_until_producers_and_facts_finish(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
        finish_producer,
        publish_state,
        register_producer,
    )

    created_run(postgres_contract_repository(pg_clean), "state-run")
    with pg_clean.begin() as conn:
        register_producer(conn, "state-run", "generation:job:1", kind="generation", enable=True)
        publish_state(conn, "state-run")
    store = PostgresRunEventStore(pg_clean)
    first = store.claim(limit=20)[0]
    assert store.ack(first.reference())
    with pg_clean.begin() as conn:
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 2
        )
        conn.execute(
            sa.text(
                "UPDATE runtime.capacity_counters SET hard_limit=0 WHERE scope='run_state_delivery'"
            )
        )
        conn.execute(
            sa.text("UPDATE runtime.chapter_runs SET assessed_through_turn=1 WHERE id='state-run'")
        )
        publish_state(conn, "state-run")
        finish_producer(conn, "state-run", "generation:job:1")
    second = store.claim(limit=20)[0]
    assert second.event.to_wire()["stateVersion"] > first.event.to_wire()["stateVersion"]
    assert store.ack(second.reference())
    assert store.ack(second.reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.run_state_channels")).scalar_one()
            == 0
        )
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.run_state_producers")).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 0
        )


def test_generation_and_assessment_hold_state_slots_until_final_snapshot_ack(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.relationship.models import RelationshipAxis
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TextSegment
    from tests.support.run_scenarios import turn_assessment

    runtime, before, version = created_run(postgres_contract_repository(pg_clean), "state-run")
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    started = writer.start_generation_attempt(
        "state-run",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = runtime.commit_dialogue(before, user_message="hello", character_dialogue="world")
    writer.commit_generation_text(
        started.job.job_id,
        before=before,
        after=after,
        expected_state_version=version,
        claim_attempt=1,
        segments=(TextSegment("s", "world"),),
    )
    store = PostgresRunEventStore(pg_clean)
    first = store.claim(limit=20)
    assert {x.event.to_wire()["eventKind"] for x in first} == {"GENERATION_TERMINAL", "RUN_STATE"}
    for event in first:
        assert store.ack(event.reference())
    with pg_clean.connect() as conn:
        assert conn.execute(
            sa.text("SELECT kind FROM runtime.run_state_producers WHERE run_id='state-run'")
        ).scalars().all() == ["assessment"]
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 2
        )
    assessed = runtime.submit_assessment(
        after, turn_no=1, assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY")
    )
    writer.record_assessment("state-run", turn_no=1, before=after, after=assessed)
    last = store.claim(limit=20)
    assert len(last) == 1
    assert last[0].event.to_wire()["assessedThroughTurn"] == 1
    assert store.ack(last[0].reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 0
        )


def test_lifecycle_only_admission_reserves_slots_and_publishes_closed_snapshot(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
        PostgresLifecycleCommandStore,
    )
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from tests.support.lifecycle_commands import finalize_command

    created_run(postgres_contract_repository(pg_clean), "state-run")
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    lifecycle = PostgresLifecycleCommandStore(pg_clean, repository=writer, runtime=ChapterRuntime())
    lifecycle.accept(finalize_command("state-finalize", "state-run"))
    feed = PostgresRunEventStore(pg_clean)
    first = feed.claim(limit=20)
    assert len(first) == 1
    assert first[0].event.to_wire()["admissionClosed"] is True
    assert feed.ack(first[0].reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 2
        )
    assert lifecycle.run_ready(limit=20).succeeded == 1
    last = feed.claim(limit=20)
    assert len(last) == 1
    assert last[0].event.to_wire()["status"] == "COMPLETED"
    assert last[0].event.to_wire()["stateVersion"] > first[0].event.to_wire()["stateVersion"]
    assert feed.ack(last[0].reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 0
        )


def test_raw_assessment_completion_retains_future_state_until_contiguous_projection(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.assessment_worker.projector import project_assessment_results
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TextSegment
    from tests.support.assessment_results import stored_result_for_turn

    runtime, before, version = created_run(postgres_contract_repository(pg_clean), "state-run")
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    for turn in (1, 2):
        started = writer.start_generation_attempt(
            "state-run",
            f"message-{turn}",
            "hello",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )
        after = runtime.commit_dialogue(
            before, user_message="hello", character_dialogue=f"world{turn}"
        )
        writer.commit_generation_text(
            started.job.job_id,
            before=before,
            after=after,
            expected_state_version=version,
            claim_attempt=1,
            segments=(TextSegment(f"s{turn}", f"world{turn}"),),
        )
        persisted = writer.load_run("state-run")
        before, version = persisted.snapshot, persisted.state_version
    claims = {
        claim.turn_no: claim for claim in writer.claim_assessment_jobs(batch=2, lease_seconds=30)
    }
    writer.store_claimed_assessment_result(
        "state-run",
        result=stored_result_for_turn(writer, "state-run", 2),
        claim_version=claims[2].claim_version,
    )
    writer.project_assessment_results("state-run", projector=project_assessment_results)
    assert writer.read_run_control("state-run", "user_alice").assessed_through_turn == 0
    feed = PostgresRunEventStore(pg_clean)
    for fact in feed.claim(limit=20):
        assert feed.ack(fact.reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(
                sa.text("SELECT count(*) FROM runtime.run_state_producers WHERE kind='assessment'")
            ).scalar_one()
            == 2
        )
    writer.store_claimed_assessment_result(
        "state-run",
        result=stored_result_for_turn(writer, "state-run", 1),
        claim_version=claims[1].claim_version,
    )
    writer.project_assessment_results("state-run", projector=project_assessment_results)
    last = feed.claim(limit=20)
    assert len(last) == 1
    assert last[0].event.to_wire()["assessedThroughTurn"] == 2
    assert feed.ack(last[0].reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.run_state_channels")).scalar_one()
            == 0
        )


def test_control_version_backfill_is_bounded_and_restartable(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
        backfill_control_versions,
    )

    for i in range(3):
        created_run(postgres_contract_repository(pg_clean), f"backfill-{i}", user_id=f"owner-{i}")
    first = backfill_control_versions(pg_clean, batch=1)
    assert first == (1, "backfill-0")
    second = backfill_control_versions(pg_clean, batch=1, after_id=first[1])
    assert second == (1, "backfill-1")
    last = backfill_control_versions(pg_clean, batch=1, after_id=second[1])
    assert last == (1, "backfill-2")
    assert backfill_control_versions(pg_clean, batch=10) == (0, None)


def test_new_attempt_after_idle_state_ack_does_not_rewrite_same_version(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode

    created_run(postgres_contract_repository(pg_clean), "state-run")
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    feed = PostgresRunEventStore(pg_clean)
    for attempt in (1, 2):
        started = writer.start_generation_attempt(
            "state-run",
            "message",
            "hello",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
            target_attempt=attempt,
        )
        writer.fail_generation(
            started.job.job_id,
            error_code="TIMEOUT",
            retryable=True,
            message="",
            claim_attempt=attempt,
        )
        facts = feed.claim(limit=20)
        assert len(facts) == (2 if attempt == 1 else 1)
        for fact in facts:
            assert feed.ack(fact.reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.run_state_channels")).scalar_one()
            == 0
        )


def test_enabled_legacy_direct_commit_joins_the_same_state_delivery(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore

    runtime, before, version = created_run(postgres_contract_repository(pg_clean), "state-run")
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    after = runtime.commit_dialogue(
        before, user_message="hello", character_dialogue="legacy preserved"
    )
    writer.commit_turn(
        "state-run",
        expected_state_version=version,
        before=before,
        after=after,
        client_message_id="legacy-message",
        enqueue_assessment=True,
    )
    state = PostgresRunEventStore(pg_clean).claim(limit=20)
    assert len(state) == 1
    assert state[0].event.to_wire()["usedTurns"] == 1
    with pg_clean.connect() as conn:
        assert conn.execute(
            sa.text("SELECT kind FROM runtime.run_state_producers WHERE run_id='state-run'")
        ).scalars().all() == ["assessment"]


@pytest.mark.parametrize("kind", ["generation", "lifecycle"])
def test_state_slot_exhaustion_rolls_back_admission_and_partial_pair(pg_clean, kind):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import CapacityFull
    from relationship_quest_chat.adapters.storage.postgres.lifecycle import (
        PostgresLifecycleCommandStore,
    )
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
    from tests.support.lifecycle_commands import finalize_command

    created_run(postgres_contract_repository(pg_clean), "state-run")
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO runtime.capacity_counters(scope,hard_limit) "
                "VALUES ('run_state_delivery',1)"
            )
        )
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    with pytest.raises(CapacityFull):
        if kind == "generation":
            writer.start_generation_attempt(
                "state-run",
                "message",
                "hello",
                execution_mode=GenerationExecutionMode.INLINE,
                tts_client_id=None,
                lease_seconds=30,
            )
        else:
            PostgresLifecycleCommandStore(
                pg_clean, repository=writer, runtime=ChapterRuntime()
            ).accept(finalize_command("limited", "state-run"))
    with pg_clean.connect() as conn:
        for table in (
            "run_state_channels",
            "run_state_producers",
            "capacity_reservations",
            "generation_jobs",
            "lifecycle_commands",
        ):
            assert conn.execute(sa.text(f"SELECT count(*) FROM runtime.{table}")).scalar_one() == 0
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 0
        )


def test_concurrent_ack_and_state_publication_keep_latest_fact_and_exact_capacity(pg_clean):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
        finish_producer,
        publish_state,
        register_producer,
    )

    created_run(postgres_contract_repository(pg_clean), "state-run")
    feed = PostgresRunEventStore(pg_clean)
    for i in range(5):
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE runtime.chapter_runs SET assessed_through_turn=:n WHERE id='state-run'"
                ),
                {"n": i * 2},
            )
            register_producer(conn, "state-run", "publisher", kind="generation", enable=True)
            publish_state(conn, "state-run")
        first = feed.claim(limit=20)[0]
        barrier = Barrier(2)

        def publish(barrier=barrier, i=i):
            barrier.wait(timeout=3)
            with pg_clean.begin() as conn:
                conn.execute(
                    sa.text(
                        "UPDATE runtime.chapter_runs SET assessed_through_turn=:n "
                        "WHERE id='state-run'"
                    ),
                    {"n": i * 2 + 1},
                )
                publish_state(conn, "state-run")

        def acknowledge(barrier=barrier, first=first):
            barrier.wait(timeout=3)
            return feed.ack(first.reference())

        with ThreadPoolExecutor(max_workers=2) as pool:
            published = pool.submit(publish)
            acknowledged = pool.submit(acknowledge)
            assert acknowledged.result(timeout=5)
            published.result(timeout=5)
        with pg_clean.begin() as conn:
            finish_producer(conn, "state-run", "publisher")
        latest = feed.claim(limit=20)[0]
        assert latest.event.to_wire()["assessedThroughTurn"] == i * 2 + 1
        assert feed.ack(latest.reference())
    with pg_clean.connect() as conn:
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='run_state_delivery'"
                )
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize("pending", [0, 20])
def test_legacy_assessment_enrollment_is_one_deadline_bounded_statement(pg_clean, pending):
    from relationship_quest_chat.adapters.storage.postgres.run_state_delivery import (
        register_producer,
    )

    created_run(postgres_contract_repository(pg_clean), "state-enroll")
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO runtime.assessment_jobs(run_id,turn_no) "
                "SELECT 'state-enroll',i FROM generate_series(1,:pending) i"
            ),
            {"pending": pending},
        )
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    sa.event.listen(pg_clean, "before_cursor_execute", capture)
    try:
        with pg_clean.begin() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout='900ms'")
            register_producer(
                conn, "state-enroll", "generation:job:1", kind="generation", enable=True
            )
            assert conn.scalar(sa.text("SHOW statement_timeout")) == "900ms"
            assert (
                conn.scalar(
                    sa.text(
                        "SELECT count(*) FROM runtime.run_state_producers WHERE kind='assessment'"
                    )
                )
                == pending
            )
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", capture)
    enrollment = [
        s
        for s in statements
        if "insert into runtime.run_state_producers" in s and "assessment_jobs" in s
    ]
    assert len(enrollment) == 1
    assert "select" in enrollment[0]
    assert any("set_config" in s and "statement_timeout" in s for s in statements)
