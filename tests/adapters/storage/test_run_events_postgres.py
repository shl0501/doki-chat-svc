from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa

from tests.support.run_events import payload

pytestmark = pytest.mark.pg


def test_capacity_one_concurrent_reservation_and_rollback(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import (
        CapacityFull,
        reserve,
    )

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO runtime.capacity_counters(scope,hard_limit) VALUES ('test',1)")
        )

    def attempt(i):
        try:
            with pg_clean.begin() as conn:
                return reserve(conn, "test", str(i)).reservation_id
        except CapacityFull:
            return None

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(attempt, range(20)))
    assert sum(value is not None for value in results) == 1
    with pg_clean.connect() as conn:
        assert (
            conn.execute(
                sa.text("SELECT used FROM runtime.capacity_counters WHERE scope='test'")
            ).scalar_one()
            == 1
        )


def test_exact_claim_release_ack_tombstone_and_reservation(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import reserve
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.run_event import RunEventV1

    store = PostgresRunEventStore(pg_clean)
    with pg_clean.begin() as conn:
        reservation = reserve(conn, "generation_delivery", "job:1")
        store.persist(conn, RunEventV1.create(payload()), reservation.reservation_id)
    claimed = store.claim(limit=20)
    assert len(claimed) == 1
    assert store.claim(limit=20) == ()
    ref = claimed[0].reference()
    assert not store.ack(ref | {"digest": "f" * 64})
    assert not store.ack(ref | {"claimToken": "wrong"})
    assert store.release(ref, retry_after_seconds=1)
    assert not store.ack(ref)
    assert store.claim(limit=20) == ()
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.run_events SET available_at=clock_timestamp()-interval '1 second'"
            )
        )
    reclaimed = store.claim(limit=20)[0]
    assert reclaimed.claim_token != claimed[0].claim_token
    assert not store.ack(ref)
    assert store.ack(reclaimed.reference())
    assert store.ack(reclaimed.reference())
    with pg_clean.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM runtime.run_events")).scalar_one() == 0
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.capacity_reservations")).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='generation_delivery'"
                )
            ).scalar_one()
            == 0
        )


def test_transaction_rollback_has_no_receipt_or_capacity(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import reserve
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.run_event import RunEventV1

    store = PostgresRunEventStore(pg_clean)
    with pytest.raises(RuntimeError), pg_clean.begin() as conn:
        reservation = reserve(conn, "generation_delivery", "job:1")
        store.persist(conn, RunEventV1.create(payload()), reservation.reservation_id)
        raise RuntimeError("process before commit")
    assert store.claim(limit=20) == ()


def test_generation_admission_reserves_terminal_and_commit_atomically_emits(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode, TextSegment
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    repository = postgres_contract_repository(pg_clean)
    runtime, before, version = created_run(repository, "receipt-run")
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    accepted = writer.start_generation_attempt(
        "receipt-run",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    with pg_clean.begin() as conn:
        assert (
            conn.execute(
                sa.text(
                    "SELECT used FROM runtime.capacity_counters WHERE scope='generation_delivery'"
                )
            ).scalar_one()
            == 1
        )
        conn.execute(
            sa.text(
                "UPDATE runtime.capacity_counters SET hard_limit=0 "
                "WHERE scope='generation_delivery'"
            )
        )
    after = runtime.commit_dialogue(before, user_message="hello", character_dialogue="world")
    committed = writer.commit_generation_text(
        accepted.job.job_id,
        before=before,
        after=after,
        expected_state_version=version,
        claim_attempt=accepted.job.attempts,
        segments=(TextSegment("s", "world"),),
    )
    event = PostgresRunEventStore(pg_clean).claim(limit=20)[0].event.to_wire()
    assert event["outcome"] == "READY"
    assert event["terminalEventId"] == str(committed.output_ready.event_id)
    assert event["segmentCount"] == 1
    assert committed.output_ready.payload["runEvent"] == event
    assert "world" not in str(event)


def test_state_claim_is_immutable_and_successor_is_bounded(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.run_event import RunEventV1

    store = PostgresRunEventStore(pg_clean)

    def state(version):
        data = {
            k: v
            for k, v in payload().items()
            if k
            in {
                "eventId",
                "eventKind",
                "schemaVersion",
                "ownerId",
                "runId",
                "characterUid",
                "chapterUid",
                "stateVersion",
                "committedAt",
            }
        }
        return RunEventV1.create(
            data
            | dict(
                eventId=f"state:{version}",
                eventKind="RUN_STATE",
                stateVersion=version,
                admissionClosed=False,
                status="ACTIVE",
                turnLimit=None,
                usedTurns=version,
                assessedThroughTurn=0,
                cutoffTurn=None,
                contentRef="release",
            )
        )

    with pg_clean.begin() as conn:
        store.persist_state(conn, state(1))
    first = store.claim(limit=20)[0]
    with pg_clean.begin() as conn:
        store.persist_state(conn, state(2))
        store.persist_state(conn, state(3))
    assert store.claim(limit=20) == ()
    assert first.event.to_wire()["stateVersion"] == 1
    with pg_clean.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM runtime.run_events")).scalar_one() == 2
    assert store.ack(first.reference())
    successor = store.claim(limit=20)[0]
    assert successor.event.to_wire()["stateVersion"] == 3
    assert store.ack(successor.reference())


def test_same_identity_twenty_reservations_charge_once_and_policy_debt_survives(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import (
        CapacityFull,
        release,
        reserve,
    )

    def acquire(_):
        with pg_clean.begin() as conn:
            return reserve(conn, "generation_delivery", "identical").reservation_id

    with ThreadPoolExecutor(max_workers=20) as pool:
        identities = list(pool.map(acquire, range(20)))
    assert len(set(identities)) == 1
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.capacity_counters SET hard_limit=0 "
                "WHERE scope='generation_delivery'"
            )
        )
        assert reserve(conn, "generation_delivery", "identical").reservation_id == identities[0]
        with pytest.raises(CapacityFull):
            reserve(conn, "generation_delivery", "new")
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.capacity_reservations")).scalar_one()
            == 1
        )
        assert not release(conn, identities[0], expected_state="WRONG")
        assert release(conn, identities[0])
        assert not release(conn, identities[0])


def test_two_claimers_and_late_lower_id_commit_cannot_lose_events(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import reserve
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.run_event import RunEventV1

    store = PostgresRunEventStore(pg_clean)

    def publish(conn, identity):
        event = RunEventV1.create(payload() | {"eventId": identity})
        store.persist(conn, event, reserve(conn, "generation_delivery", identity).reservation_id)

    with pg_clean.begin() as conn:
        publish(conn, "z")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: store.claim(limit=20), range(2)))
    assert sum(map(len, results)) == 1
    first = next(batch[0] for batch in results if batch)
    assert store.ack(first.reference())
    with pg_clean.begin() as conn:
        publish(conn, "a")
    assert store.claim(limit=20)[0].event.to_wire()["eventId"] == "a"


def test_recovery_flag_off_still_emits_failed_reserved_attempt(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    created_run(postgres_contract_repository(pg_clean), "receipt-run")
    enabled = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    accepted = enabled.start_generation_attempt(
        "receipt-run",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    disabled = PostgresChapterRunRepository(pg_clean)
    terminal = disabled.fail_generation(
        accepted.job.job_id,
        error_code="PROVIDER_TIMEOUT",
        retryable=True,
        message="private detail",
        claim_attempt=1,
    )
    fact = PostgresRunEventStore(pg_clean).claim(limit=20)[0].event.to_wire()
    assert fact["outcome"] == "FAILED"
    assert fact["canonicalResultRef"] is None
    assert fact["committedTurnNo"] is None
    assert terminal.payload["runEvent"] == fact
    assert "private detail" not in str(fact)


def test_full_backlog_rejects_new_admission_without_job_or_lease(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.capacity_accounting import CapacityFull
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
    from tests.support.run_scenarios import created_run, postgres_contract_repository

    created_run(postgres_contract_repository(pg_clean), "receipt-run")
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO runtime.capacity_counters(scope,hard_limit) "
                "VALUES ('generation_delivery',0)"
            )
        )
    enabled = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    with pytest.raises(CapacityFull):
        enabled.start_generation_attempt(
            "receipt-run",
            "message",
            "hello",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        )
    with pg_clean.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.generation_jobs")).scalar_one() == 0
        )
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.generation_events")).scalar_one()
            == 0
        )
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.capacity_reservations")).scalar_one()
            == 0
        )
    # The rollout flag changes new admission only; the explicit opt-out path stays usable.
    disabled = PostgresChapterRunRepository(pg_clean, run_events_enabled=False)
    assert (
        disabled.start_generation_attempt(
            "receipt-run",
            "message",
            "hello",
            execution_mode=GenerationExecutionMode.INLINE,
            tts_client_id=None,
            lease_seconds=30,
        ).job.attempts
        == 1
    )


def test_pinned_opening_reserves_and_emits_without_fake_accepted_event(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.repository import (
        PostgresChapterRunRepository,
    )
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
    from tests.support.content import start_kwargs
    from tests.support.run_scenarios import new_contract_run, postgres_contract_repository

    repository = postgres_contract_repository(pg_clean)
    snapshot = ChapterRuntime().start(
        "receipt-pinned", opening_dialogue="pinned dialogue", **start_kwargs()
    )
    repository.create_run(new_contract_run("receipt-pinned"), initial_snapshot=snapshot)
    writer = PostgresChapterRunRepository(pg_clean, run_events_enabled=True)
    started = writer.start_opening_attempt(
        "receipt-pinned",
        "opening",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    assert started.accepted is None
    facts = PostgresRunEventStore(pg_clean).claim(limit=20)
    assert {item.event.to_wire()["eventKind"] for item in facts} == {
        "GENERATION_TERMINAL",
        "RUN_STATE",
    }
    facts = tuple(
        item for item in facts if item.event.to_wire()["eventKind"] == "GENERATION_TERMINAL"
    )
    assert facts[0].event.to_wire()["turnNo"] == 0
    assert started.terminal.payload["runEvent"] == facts[0].event.to_wire()


def test_released_state_fact_is_not_coalesced_away(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.run_event import RunEventV1

    store = PostgresRunEventStore(pg_clean)

    def state(v):
        return RunEventV1.create(
            dict(
                eventId=f"state:{v}",
                eventKind="RUN_STATE",
                schemaVersion=1,
                ownerId="owner",
                runId="run",
                characterUid="char",
                chapterUid="chapter",
                stateVersion=v,
                committedAt="2026-09-09T00:00:00Z",
                admissionClosed=False,
                status="ACTIVE",
                turnLimit=None,
                usedTurns=v,
                assessedThroughTurn=0,
                cutoffTurn=None,
                contentRef="release",
            )
        )

    with pg_clean.begin() as conn:
        store.persist_state(conn, state(1))
    first = store.claim(limit=20)[0]
    assert store.release(first.reference())
    with pg_clean.begin() as conn:
        store.persist_state(conn, state(2))
    with pg_clean.connect() as conn:
        ids = (
            conn.execute(sa.text("SELECT event_id FROM runtime.run_events ORDER BY event_id"))
            .scalars()
            .all()
        )
    assert ids == ["state:1", "state:2"]


def test_acknowledged_state_replay_does_not_leak_a_reservation(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.run_events import PostgresRunEventStore
    from relationship_quest_chat.domain.run_event import RunEventV1

    fact = RunEventV1.create(
        dict(
            eventId="state:1",
            eventKind="RUN_STATE",
            schemaVersion=1,
            ownerId="owner",
            runId="run",
            characterUid="char",
            chapterUid="chapter",
            stateVersion=1,
            committedAt="2026-09-09T00:00:00Z",
            admissionClosed=False,
            status="ACTIVE",
            turnLimit=None,
            usedTurns=1,
            assessedThroughTurn=0,
            cutoffTurn=None,
            contentRef="release",
        )
    )
    store = PostgresRunEventStore(pg_clean)
    with pg_clean.begin() as conn:
        store.persist_state(conn, fact)
    assert store.ack(store.claim(limit=20)[0].reference())
    with pg_clean.begin() as conn:
        store.persist_state(conn, fact)
        assert (
            conn.execute(sa.text("SELECT count(*) FROM runtime.capacity_reservations")).scalar_one()
            == 0
        )
