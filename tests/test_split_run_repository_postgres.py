"""PostgreSQL adapter 전용 — 계약 스위트가 볼 수 없는 것만.

`tests/test_split_run_repository_contract.py`가 이미 두 adapter에 같은 의미를 요구한다.
여기 있는 것은 **한 프로세스·한 잠금으로는 재현할 수 없는 성질**뿐이다: 두 커넥션의
동시 claim, DB 시계 기반 lease 회수, 같은 run에 대한 동시 커밋의 낙관 잠금, 그리고
스키마 술어 자체.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.chapter_assets import RunChapterRuntime
from relationship_quest_chat.adapters.storage.postgres import content_schema, schema
from relationship_quest_chat.adapters.storage.postgres import repository as repository_module
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.domain.content.run_pins import PIN_SLOT_KINDS
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import (
    ConcurrentRunUpdate,
    StaleAssessmentClaim,
)
from tests.test_split_run_repository_contract import (
    _MUSICAL_LINE,
    CHAPTER_UID,
    CHARACTER_UID,
    _assessment,
    _commit,
    _created,
    _enqueue_turns,
    _new_run,
    _play_barrier_run,
    _start,
    postgres_contract_repository,
)

pytestmark = pytest.mark.pg


@pytest.fixture
def uid_direct_content_repository(pg_content_clean, pg_clean, monkeypatch):
    del pg_content_clean
    run_id = "run_pguuid0001"
    runtime, snapshot = _start(run_id, "FIRST_MEETING_CAFE")
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message="뮤지컬 이야기를 더 듣고 싶어요.",
        character_dialogue=_MUSICAL_LINE,
    )
    snapshot = runtime.submit_assessment(
        snapshot,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    new_run = _new_run(run_id, legacy=False)
    definitions = sorted(
        {
            (PIN_SLOT_KINDS[slot], revision)
            for slot, revision in new_run.content_revisions.items()
        }
    )
    with pg_clean.begin() as connection:
        connection.execute(
            content_schema.content_releases.insert().values(
                id=new_run.content_release_id,
                manifest_hash="0" * 64,
                published_by="repository-uuid-test",
            )
        )
        connection.execute(
            content_schema.content_definitions.insert(),
            [
                {
                    "kind": kind,
                    "revision": revision,
                    "content": "{}",
                    "content_hash": "0" * 64,
                }
                for kind, revision in definitions
            ],
        )
        connection.execute(
            content_schema.content_release_definitions.insert(),
            [
                {
                    "release_id": new_run.content_release_id,
                    "kind": kind,
                    "revision": revision,
                }
                for kind, revision in definitions
            ],
        )

    resolved_chapter_uids = []
    direct_source = object()

    def resolve_direct_runtime(source, *, chapter_uid, **_kwargs):
        assert source is direct_source
        resolved_chapter_uids.append(chapter_uid)
        return RunChapterRuntime(
            contract=snapshot.contract,
            initial_state=snapshot.state,
            assets=snapshot.assets,
        )

    monkeypatch.setattr(
        repository_module,
        "resolve_run_chapter_runtime",
        resolve_direct_runtime,
    )
    repository = PostgresChapterRunRepository(pg_clean, content_source=direct_source)
    return repository, new_run, snapshot, resolved_chapter_uids


def test_repository_round_trips_native_uuid_identity(
    uid_direct_content_repository, pg_clean
) -> None:
    repository, new_run, snapshot, resolved_chapter_uids = uid_direct_content_repository
    run_id = new_run.run_id
    repository.create_run(new_run, initial_snapshot=snapshot)

    loaded = repository.load_run(run_id)
    (listed,) = repository.list_runs(
        user_id=new_run.user_id,
        character_uid=new_run.character_uid,
    )
    (playthrough,) = repository.list_playthroughs(user_id=new_run.user_id, limit=10)
    with pg_clean.connect() as connection:
        character_uid, chapter_uid = connection.execute(
            sa.select(
                schema.quest_playthroughs.c.character_uid,
                schema.chapter_runs.c.chapter_uid,
            ).select_from(
                schema.chapter_runs.join(
                    schema.quest_playthroughs,
                    schema.quest_playthroughs.c.id
                    == schema.chapter_runs.c.playthrough_id,
                )
            )
        ).one()

    assert loaded == listed
    assert loaded.character_uid == CHARACTER_UID
    assert loaded.chapter_uid == CHAPTER_UID
    assert loaded.snapshot == snapshot
    assert type(loaded.character_uid) is type(CHARACTER_UID)
    assert type(loaded.chapter_uid) is type(CHAPTER_UID)
    assert playthrough.character_uid == CHARACTER_UID
    assert playthrough.latest_chapter_uid == CHAPTER_UID
    assert character_uid == CHARACTER_UID
    assert chapter_uid == CHAPTER_UID
    assert type(character_uid) is type(CHARACTER_UID)
    assert type(chapter_uid) is type(CHAPTER_UID)
    assert resolved_chapter_uids == [CHAPTER_UID, CHAPTER_UID]


def _wait_for_database_condition(
    connection,
    statement: sa.TextClause,
    parameters: dict[str, object] | None = None,
    *,
    timeout_seconds: float = 10.0,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while connection.execute(statement, parameters or {}).scalar_one() is not True:
        if time.monotonic() >= deadline:
            raise AssertionError("database synchronization condition was not reached")
        threading.Event().wait(0.01)


def test_claim_skip_locked_does_not_deliver_a_job_twice(pg_clean) -> None:
    """두 커넥션이 동시에 claim해도 같은 잡을 두 번 집지 않는다.

    잡 6개를 한 run에 몰아 두고 둘이 나눠 집는지 본다. 다만 스레드가 실제로 겹칠지는
    스케줄러 몫이라 이 테스트는 **안전성(중복 없음)**의 보증이지 D7의 보증이 아니다 —
    겹치지 않으면 순차 실행과 구별되지 않는다. D7을 결정적으로 고정하는 것은 아래
    `test_claim_steps_past_a_run_row_locked_by_an_in_flight_transition`이다.
    """

    repository = postgres_contract_repository(pg_clean)
    run_id = "run_pgskip0001"
    _enqueue_turns(repository, run_id, 6)

    barrier = threading.Barrier(2)

    def claim() -> tuple[tuple[str, int], ...]:
        worker = postgres_contract_repository(pg_clean)
        barrier.wait(timeout=30)
        return tuple(
            (job.run_id, job.turn_no)
            for job in worker.claim_assessment_jobs(batch=4, lease_seconds=30.0)
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = (future.result() for future in [pool.submit(claim), pool.submit(claim)])

    assert set(first).isdisjoint(second)
    assert set(first) | set(second) == {(run_id, turn) for turn in range(1, 7)}
    # 전부 RUNNING으로 넘어갔으니 세 번째 claim은 빈손이다.
    assert repository.claim_assessment_jobs(batch=10, lease_seconds=30.0) == ()


def test_claim_steps_past_a_run_row_locked_by_an_in_flight_transition(pg_clean) -> None:
    """D7: 진행 중인 전이가 잡은 `chapter_runs` 행 잠금이 그 run의 잡 claim을 막지 않는다.

    스펙 §6 주석의 SQL은 `FOR UPDATE SKIP LOCKED`를 테이블 목록 없이 써서 조인된
    `chapter_runs` 행까지 잠근다. 그러면 여기 재현한 형상 — 같은 run에 `commit_turn`의
    state_version CAS가 떠 있는 동안 — 에서 그 run의 **모든** 잡이 SKIP되어 빈 배치가
    나온다. barrier drain 중에 이러면 정산이 영영 안 끝난다. `OF j`가 그것을 끊는다.
    """

    repository = postgres_contract_repository(pg_clean)
    run_id = "run_pglock001"
    _enqueue_turns(repository, run_id, 3)

    holder = pg_clean.connect()
    holder.begin()
    # `commit_turn`의 CAS가 잡는 것과 같은 행 잠금.
    holder.execute(
        sa.text("SELECT 1 FROM chapter_runs WHERE id = :run_id FOR UPDATE"),
        {"run_id": run_id},
    )
    try:
        claimed = repository.claim_assessment_jobs(batch=5, lease_seconds=30.0)
    finally:
        holder.rollback()
        holder.close()

    assert [(job.run_id, job.turn_no) for job in claimed] == [
        (run_id, 1),
        (run_id, 2),
        (run_id, 3),
    ]


def test_resolving_priority_orders_a_single_claim_batch(pg_clean) -> None:
    """barrier가 기다리는 RESOLVING run의 잡이 한 배치 안에서도 FIFO를 앞지른다.

    계약 스위트는 claim을 두 번 나눠 우선순위를 본다. 여기서는 한 번의 배치 안 **정렬**이
    SQL의 `ORDER BY (r.status='RESOLVING') DESC, j.created_at` 그대로인지를 고정한다.
    """

    repository = postgres_contract_repository(pg_clean)
    _enqueue_turns(repository, "run_pgprio0001", 3)
    # canonical ACTIVE invariant: the priority comparison needs two independent
    # playthroughs, so the barrier run belongs to another opaque platform user.
    _play_barrier_run(repository, "run_pgprio0002", user_id="user_bob")

    claimed = repository.claim_assessment_jobs(batch=4, lease_seconds=30.0)
    assert [(job.run_id, job.turn_no) for job in claimed] == [
        ("run_pgprio0002", 1),
        ("run_pgprio0001", 1),
        ("run_pgprio0001", 2),
        ("run_pgprio0001", 3),
    ]


def test_lease_recovery_after_a_worker_crash(pg_clean) -> None:
    """RUNNING인 채 lease만 지난 잡(=워커 사망)은 회수돼 다시 집힌다."""

    repository = postgres_contract_repository(pg_clean)
    run_id = "run_pglease01"
    _enqueue_turns(repository, run_id, 2)

    claimed = repository.claim_assessment_jobs(batch=2, lease_seconds=300.0)
    assert len(claimed) == 2
    # 살아있는 lease는 회수 대상이 아니다.
    assert repository.recover_expired_leases() == 0

    # 워커 사망: 갱신 주체가 사라져 DB 시계가 lease를 지나친 상태.
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE assessment_jobs SET lease_expires_at = now() - interval '1 minute' "
                "WHERE run_id = :run_id AND turn_no = 1"
            ),
            {"run_id": run_id},
        )

    assert repository.recover_expired_leases() == 1
    assert repository.recover_expired_leases() == 0

    reclaimed = repository.claim_assessment_jobs(batch=5, lease_seconds=30.0)
    assert [(job.run_id, job.turn_no) for job in reclaimed] == [(run_id, 1)]
    # 임대 회수는 재시도이지 실패가 아니다 — attempts는 그대로다.
    assert reclaimed[0].attempts == 0


def test_stale_assessment_claim_cannot_cross_a_reclaim_transaction(pg_clean) -> None:
    worker_a = postgres_contract_repository(pg_clean)
    worker_b = postgres_contract_repository(pg_clean)
    run_id = "run_pgfence01"
    runtime, before, version = _created(worker_a, run_id)
    before, _ = _commit(
        worker_a,
        runtime,
        run_id,
        before,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
    )
    (stale,) = worker_a.claim_assessment_jobs(batch=1, lease_seconds=300.0)

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE assessment_jobs SET lease_expires_at = now() - interval '1 minute' "
                "WHERE run_id = :run_id AND turn_no = 1"
            ),
            {"run_id": run_id},
        )
    assert worker_b.recover_expired_leases() == 1
    (current,) = worker_b.claim_assessment_jobs(batch=1, lease_seconds=300.0)
    after = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )

    with pytest.raises(StaleAssessmentClaim):
        worker_a.record_claimed_assessment(
            stale.run_id,
            turn_no=stale.turn_no,
            before=before,
            after=after,
            claim_version=stale.claim_version,
        )
    with pytest.raises(StaleAssessmentClaim):
        worker_a.fail_assessment_job(
            stale.run_id,
            stale.turn_no,
            retry_delay_seconds=0.0,
            claim_version=stale.claim_version,
        )

    with pg_clean.connect() as conn:
        status = conn.execute(
            sa.text("SELECT status FROM assessment_jobs WHERE run_id = :run_id AND turn_no = 1"),
            {"run_id": run_id},
        ).scalar_one()
        stored = conn.execute(
            sa.text("SELECT count(*) FROM turn_assessments WHERE run_id = :run_id"),
            {"run_id": run_id},
        ).scalar_one()
    assert status == "RUNNING"
    assert stored == 0
    assert worker_b.load_run(run_id).snapshot == before

    worker_b.record_claimed_assessment(
        current.run_id,
        turn_no=current.turn_no,
        before=before,
        after=after,
        claim_version=current.claim_version,
    )

    with pg_clean.connect() as conn:
        status = conn.execute(
            sa.text("SELECT status FROM assessment_jobs WHERE run_id = :run_id AND turn_no = 1"),
            {"run_id": run_id},
        ).scalar_one()
        stored = conn.execute(
            sa.text("SELECT count(*) FROM turn_assessments WHERE run_id = :run_id"),
            {"run_id": run_id},
        ).scalar_one()
    assert status == "DONE"
    assert stored == 1
    assert worker_b.load_run(run_id).snapshot == after


def test_claimed_assessment_and_done_roll_back_together(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_pgatomic01"
    runtime, before, version = _created(repository, run_id)
    before, _ = _commit(
        repository,
        runtime,
        run_id,
        before,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
    )
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)
    after = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                """
                CREATE FUNCTION runtime.test_fail_assessment_done() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'forced failure between assessment persistence and DONE';
                END
                $$
                """
            )
        )
        conn.execute(
            sa.text(
                """
                CREATE TRIGGER test_fail_assessment_done
                BEFORE UPDATE OF status ON runtime.assessment_jobs
                FOR EACH ROW
                WHEN (OLD.status = 'RUNNING' AND NEW.status = 'DONE')
                EXECUTE FUNCTION runtime.test_fail_assessment_done()
                """
            )
        )
    try:
        with pytest.raises(
            sa.exc.DBAPIError,
            match="forced failure between assessment persistence and DONE",
        ):
            repository.record_claimed_assessment(
                claim.run_id,
                turn_no=claim.turn_no,
                before=before,
                after=after,
                claim_version=claim.claim_version,
            )
    finally:
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text(
                    "DROP TRIGGER IF EXISTS test_fail_assessment_done "
                    "ON runtime.assessment_jobs"
                )
            )
            conn.execute(sa.text("DROP FUNCTION IF EXISTS runtime.test_fail_assessment_done()"))

    with pg_clean.connect() as conn:
        status, stored = conn.execute(
            sa.text(
                """
                SELECT j.status, count(a.run_id)
                FROM runtime.assessment_jobs AS j
                LEFT JOIN runtime.turn_assessments AS a
                  ON a.run_id = j.run_id AND a.turn_no = j.turn_no
                WHERE j.run_id = :run_id AND j.turn_no = 1
                GROUP BY j.status
                """
            ),
            {"run_id": run_id},
        ).one()
    assert status == "RUNNING"
    assert stored == 0
    assert repository.load_run(run_id).snapshot == before

    repository.record_claimed_assessment(
        claim.run_id,
        turn_no=claim.turn_no,
        before=before,
        after=after,
        claim_version=claim.claim_version,
    )
    assert repository.load_run(run_id).snapshot == after
    with pg_clean.connect() as conn:
        status, stored = conn.execute(
            sa.text(
                """
                SELECT j.status, count(a.run_id)
                FROM runtime.assessment_jobs AS j
                LEFT JOIN runtime.turn_assessments AS a
                  ON a.run_id = j.run_id AND a.turn_no = j.turn_no
                WHERE j.run_id = :run_id AND j.turn_no = 1
                GROUP BY j.status
                """
            ),
            {"run_id": run_id},
        ).one()
    assert status == "DONE"
    assert stored == 1


def test_claimed_assessment_job_lock_serializes_expiry_recovery(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_pglockfence01"
    runtime, before, version = _created(repository, run_id)
    before, _ = _commit(
        repository,
        runtime,
        run_id,
        before,
        version,
        user_message="저도 뮤지컬 좋아해요.",
        character_dialogue=_MUSICAL_LINE,
    )
    (claim,) = repository.claim_assessment_jobs(batch=1, lease_seconds=1.0)
    after = runtime.submit_assessment(
        before,
        turn_no=1,
        assessment=_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    advisory_key = 814_240_014

    with pg_clean.begin() as conn:
        conn.execute(
            sa.text(
                f"""
                CREATE FUNCTION runtime.test_block_assessment_insert() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    PERFORM pg_advisory_xact_lock({advisory_key});
                    RETURN NEW;
                END
                $$
                """
            )
        )
        conn.execute(
            sa.text(
                """
                CREATE TRIGGER test_block_assessment_insert
                BEFORE INSERT ON runtime.turn_assessments
                FOR EACH ROW
                EXECUTE FUNCTION runtime.test_block_assessment_insert()
                """
            )
        )

    coordinator = pg_clean.connect()
    coordinator.execute(sa.text("SELECT pg_advisory_lock(:key)"), {"key": advisory_key})
    pool = ThreadPoolExecutor(max_workers=2)
    record_future = None
    recover_future = None
    try:
        record_future = pool.submit(
            repository.record_claimed_assessment,
            claim.run_id,
            turn_no=claim.turn_no,
            before=before,
            after=after,
            claim_version=claim.claim_version,
        )
        _wait_for_database_condition(
            coordinator,
            sa.text(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_locks
                    WHERE locktype = 'advisory'
                      AND objid = :key
                      AND NOT granted
                )
                """
            ),
            {"key": advisory_key},
        )
        _wait_for_database_condition(
            coordinator,
            sa.text(
                """
                SELECT runtime.assessment_jobs.lease_expires_at <= clock_timestamp()
                FROM runtime.assessment_jobs
                WHERE run_id = :run_id AND turn_no = 1
                """
            ),
            {"run_id": run_id},
        )

        recover_future = pool.submit(repository.recover_expired_leases)
        _wait_for_database_condition(
            coordinator,
            sa.text(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_locks
                    WHERE locktype = 'transactionid'
                      AND NOT granted
                )
                """
            ),
        )
        assert not record_future.done()
        assert not recover_future.done()

        coordinator.execute(
            sa.text("SELECT pg_advisory_unlock(:key)"), {"key": advisory_key}
        )
        record_future.result(timeout=10)
        assert recover_future.result(timeout=10) == 0
    finally:
        coordinator.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": advisory_key})
        coordinator.close()
        pool.shutdown(wait=True, cancel_futures=True)
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text(
                    "DROP TRIGGER IF EXISTS test_block_assessment_insert "
                    "ON runtime.turn_assessments"
                )
            )
            conn.execute(
                sa.text("DROP FUNCTION IF EXISTS runtime.test_block_assessment_insert()")
            )

    assert repository.load_run(run_id).snapshot == after
    assert repository.claim_assessment_jobs(batch=1, lease_seconds=30.0) == ()
    with pg_clean.connect() as conn:
        status = conn.execute(
            sa.text(
                """
                SELECT status
                FROM runtime.assessment_jobs
                WHERE run_id = :run_id AND turn_no = 1
                """
            ),
            {"run_id": run_id},
        ).scalar_one()
    assert status == "DONE"


def test_concurrent_commit_turn_leaves_exactly_one_loser(pg_clean) -> None:
    """같은 run을 동시에 커밋하면 한쪽만 이기고 진 쪽은 아무것도 남기지 않는다.

    패자가 `ConcurrentRunUpdate`로 떨어지는 것이 핵심이다 — CAS를 append보다 뒤에 두면
    패자가 대사 기본키 충돌(일반 `ChapterRepositoryError`)로 먼저 죽어 계약이 뒤집힌다.
    """

    repository = postgres_contract_repository(pg_clean)
    run_id = "run_pgcas0001"
    runtime, snapshot, version = _created(repository, run_id)
    afters = [
        runtime.commit_dialogue(
            snapshot, user_message=f"동시 발화 {index}", character_dialogue=f"대사 {index}"
        )
        for index in (0, 1)
    ]

    barrier = threading.Barrier(2)

    def attempt(index: int) -> int | ConcurrentRunUpdate:
        writer = postgres_contract_repository(pg_clean)
        barrier.wait(timeout=30)
        try:
            return writer.commit_turn(
                run_id,
                expected_state_version=version,
                before=snapshot,
                after=afters[index],
                client_message_id=f"cm-{index}",
                enqueue_assessment=True,
            )
        except ConcurrentRunUpdate as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (0, 1)))

    won = [index for index, result in enumerate(results) if isinstance(result, int)]
    lost = [
        index for index, result in enumerate(results)
        if isinstance(result, ConcurrentRunUpdate)
    ]
    assert len(won) == 1, results
    assert len(lost) == 1, results
    assert results[won[0]] == version + 1

    persisted = repository.load_run(run_id)
    assert persisted.state_version == version + 1
    assert len(persisted.snapshot.dialogue_turns) == 1
    assert persisted.snapshot == afters[won[0]]
    # 진 쪽은 clientMessageId도 잡도 남기지 않는다 — 트랜잭션 전체가 롤백됐다.
    assert repository.find_client_message_turn(run_id, f"cm-{won[0]}") == 1
    assert repository.find_client_message_turn(run_id, f"cm-{lost[0]}") is None
    assert repository.pending_assessment_stats()[0] == 1


def test_open_run_index_predicate_pins_active_and_resolving(pg_clean) -> None:
    """`uq_chapter_runs_open`은 이름만이 아니라 **술어**까지 계보 점유 규칙이다.

    ACTIVE만 걸려 있으면 proposal을 낸 RESOLVING run이 정산되기 전에 같은 계보로 새 run이
    열린다. 인덱스 이름만 고정하면 그 회귀를 잡지 못한다.
    """

    with pg_clean.connect() as conn:
        indexdef = conn.execute(
            sa.text(
                "SELECT pg_get_indexdef(oid) FROM pg_class WHERE relname = :name"
            ),
            {"name": "uq_chapter_runs_open"},
        ).scalar_one()

    assert "UNIQUE INDEX" in indexdef
    predicate = indexdef.split(" WHERE ", 1)[1]
    assert "ACTIVE" in predicate
    assert "RESOLVING" in predicate
