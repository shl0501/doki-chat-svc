"""PostgreSQL-only generation persistence behavior."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.domain.turn_output import GenerationStatus
from relationship_quest_chat.ports.chapter_run_repository import (
    GenerationInProgress,
    StaleGenerationClaim,
    TurnSuperseded,
)
from tests.support.generation_jobs import begin_close, commit_ready_text, start_inline_attempt
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_committed_terminal_has_no_historical_delivery_queue(pg_clean) -> None:
    """은퇴한 presentation outbox 표는 head 스키마에 없다 — 커밋이 거기 쓸 수도 없다."""

    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "run-no-delivery")
    job = start_inline_attempt(repository, "run-no-delivery", "message-1").job

    commit_ready_text(repository, "run-no-delivery", job.job_id, job, text="stored reply")

    stored = repository.load_run("run-no-delivery")
    events = repository.generation_events_after("run-no-delivery", after_event_id=0)
    with pg_clean.connect() as connection:
        retired = set(
            connection.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'runtime' AND table_name IN "
                    "('terminal_delivery_jobs', 'turn_outputs', 'presentation_jobs')"
                )
            ).scalars()
        )
    assert stored.snapshot.dialogue_turns[-1].character_dialogue == "stored reply"
    assert events[-1].event_type == "output_ready"
    assert retired == set()


@pytest.mark.parametrize("winner", ["admission", "close"])
@pytest.mark.parametrize("retry", [False, True])
def test_admission_and_close_serialize_on_the_run_row(pg_clean, winner, retry) -> None:
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "run_race")
    if retry:
        job = start_inline_attempt(repository, "run_race", "m_1").job
        repository.fail_generation(
            job.job_id, error_code="PROVIDER_TIMEOUT", retryable=True, message="",
            claim_attempt=job.attempts,
        )
    engines = {name: sa.create_engine(pg_clean.url) for name in ("admission", "close")}
    repositories = {
        name: PostgresChapterRunRepository(engine) for name, engine in engines.items()
    }
    winner_locked, loser_attempted = Event(), Event()
    backend_pids = {}
    loser = "close" if winner == "admission" else "admission"

    def is_run_lock(statement):
        return "runtime.chapter_runs" in statement and (
            statement.startswith("UPDATE") or "FOR UPDATE" in statement
        )

    def hold_winner(conn, _cursor, statement, _parameters, _context, _executemany):
        if is_run_lock(statement) and not winner_locked.is_set():
            backend_pids[winner] = conn.connection.driver_connection.info.backend_pid
            winner_locked.set()
            assert loser_attempted.wait(timeout=5)

    def observe_loser(conn, _cursor, statement, _parameters, _context, _executemany):
        if is_run_lock(statement):
            backend_pids[loser] = conn.connection.driver_connection.info.backend_pid
            loser_attempted.set()

    sa.event.listen(engines[winner], "after_cursor_execute", hold_winner)
    sa.event.listen(engines[loser], "before_cursor_execute", observe_loser)
    actions = {
        "admission": lambda: start_inline_attempt(repositories["admission"], "run_race", "m_1"),
        "close": lambda: begin_close(repositories["close"], "run_race"),
    }
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(actions[winner])
            try:
                assert winner_locked.wait(timeout=5)
                second = pool.submit(actions[loser])
                first.result(timeout=5)
                with pytest.raises(GenerationInProgress if loser == "close" else TurnSuperseded):
                    second.result(timeout=5)
            finally:
                loser_attempted.set()
    finally:
        for engine in engines.values():
            engine.dispose()

    assert len(set(backend_pids.values())) == 2
    stored = repository.load_run("run_race")
    job = repository.generation_job_for_message("run_race", "m_1")
    if winner == "admission":
        assert stored.snapshot.status is ChapterStatus.ACTIVE
        assert stored.state_version == 0
        assert job.status is GenerationStatus.GENERATING_TEXT
        assert job.attempts == (2 if retry else 1)
    else:
        assert stored.snapshot.status is ChapterStatus.RESOLVING
        assert stored.state_version == 1
        assert job is None or (job.status is GenerationStatus.FAILED and job.attempts == 1)


def test_scoped_recovery_fences_a_waiting_writer_on_another_connection(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "run_a", user_id="user_a")
    created_run(repository, "run_b", user_id="user_b")
    stale = start_inline_attempt(repository, "run_a", "m_1", lease_seconds=300).job
    start_inline_attempt(repository, "run_b", "m_1", lease_seconds=300)
    with pg_clean.begin() as conn:
        conn.execute(sa.text(
            "UPDATE runtime.generation_jobs "
            "SET lease_expires_at = now() - interval '1 minute'"
        ))
    recovery_engine, writer_engine = (sa.create_engine(pg_clean.url) for _ in range(2))
    recovery = PostgresChapterRunRepository(recovery_engine)
    writer = PostgresChapterRunRepository(writer_engine)
    recovery_locked, writer_attempted = Event(), Event()
    backend_pids = set()

    def hold_recovery(conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.startswith("UPDATE runtime.generation_jobs"):
            backend_pids.add(conn.connection.driver_connection.info.backend_pid)
            recovery_locked.set()
            assert writer_attempted.wait(timeout=5)

    def observe_writer(conn, _cursor, statement, _parameters, _context, _executemany):
        if "runtime.generation_jobs" in statement and "FOR UPDATE" in statement:
            backend_pids.add(conn.connection.driver_connection.info.backend_pid)
            writer_attempted.set()

    sa.event.listen(recovery_engine, "after_cursor_execute", hold_recovery)
    sa.event.listen(writer_engine, "before_cursor_execute", observe_writer)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            recovering = pool.submit(recovery.recover_expired_inline_generation_leases, "run_a")
            try:
                assert recovery_locked.wait(timeout=5)
                writing = pool.submit(
                    commit_ready_text, writer, "run_a", stale.job_id, stale, text="late output"
                )
                assert recovering.result(timeout=5) == 1
                with pytest.raises(StaleGenerationClaim):
                    writing.result(timeout=5)
            finally:
                writer_attempted.set()
    finally:
        recovery_engine.dispose()
        writer_engine.dispose()

    assert len(backend_pids) == 2
    assert repository.load_run("run_a").snapshot.dialogue_turns == ()
    assert repository.generation_job_for_run("run_b").status is GenerationStatus.GENERATING_TEXT
    events = repository.generation_events_after("run_a", after_event_id=0)
    assert [event.event_type for event in events] == ["accepted", "failed"]
    assert events[-1].payload["errorCode"] == "INLINE_LEASE_EXPIRED"


def test_generation_lease_recovery_uses_database_clock(pg_clean) -> None:
    """Catch lease recovery that relies on an individual worker's wall clock."""
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "run_1")
    job = repository.enqueue_generation("run_1", "m_1", "hello")
    repository.claim_generation_jobs(batch=1, lease_seconds=300)

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE runtime.generation_jobs "
                "SET lease_expires_at = now() - interval '1 minute' "
                "WHERE job_id = :job_id"
            ),
            {"job_id": job.job_id},
        )

    assert repository.recover_expired_generation_leases() == 1


def test_concurrent_same_message_enqueue_has_one_winner_and_one_active_conflict(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "run_1")

    def enqueue():
        return postgres_contract_repository(pg_clean).enqueue_generation("run_1", "m_1", "hello")

    outcomes = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(enqueue) for _ in range(2)]
        for future in futures:
            try:
                outcomes.append(future.result())
            except Exception as exc:
                outcomes.append(exc)
    assert sum(not isinstance(item, Exception) for item in outcomes) == 1
    assert sum(isinstance(item, GenerationInProgress) for item in outcomes) == 1


def test_publish_assessment_ready_inserts_a_replayable_event(pg_clean) -> None:
    """실 스키마에서 새 event_type이 CHECK에 걸리지 않고, FK가 그 턴의 잡에 붙고,
    재생 조인에 잡히는지를 본다. 인메모리에서는 확인할 수 없는 세 가지다."""

    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "run_chip")
    job = repository.enqueue_generation("run_chip", "m_1", "hello")
    claimed = repository.claim_generation_jobs(batch=1, lease_seconds=30)[0]
    commit_ready_text(repository, "run_chip", job.job_id, claimed, text="hello")

    event = repository.publish_assessment_ready(
        "run_chip",
        turn_no=job.turn_no,
        payload={
            "turnNo": 1,
            "affinity": {"score": 7},
            "reaction": {"category": "INTEREST"},
        },
    )

    assert event is not None
    assert event.event_type == "assessment_ready"
    assert event.job_id == job.job_id
    replayed = repository.generation_events_after("run_chip", after_event_id=0)
    assert event.event_id in [item.event_id for item in replayed]
    assert (
        repository.publish_assessment_ready(
            "run_chip", turn_no=job.turn_no, payload={"turnNo": 1}
        )
        is None
    )
