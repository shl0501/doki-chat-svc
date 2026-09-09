"""Real concurrent transactions and durable credit lifetime contracts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.assessment_worker.projector import project_assessment_results
from relationship_quest_chat.domain.chapter.models import ChapterStatus
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentBacklog,
    AssessmentCapacityExceeded,
    StaleGenerationClaim,
)
from tests.test_assessment_admission import configure, start
from tests.test_assessment_projection_postgres import _result
from tests.test_split_run_repository_contract import (
    _created,
    _enqueue_turns,
    postgres_contract_repository,
)
from tests.test_turn_output_repository_contract import _commit_ready

pytestmark = pytest.mark.pg


def test_concurrent_connections_reserve_global_budget_atomically(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    for i in range(12):
        _created(repo, f"concurrent-{i}", user_id=f"u{i}")
    configure(repo, global_limit=3, member_limit=2, members=tuple(f"u{i}" for i in range(12)))
    barrier = Barrier(12)

    def attempt(i):
        worker = PostgresChapterRunRepository(pg_clean)
        barrier.wait(timeout=10)
        try:
            start(worker, f"concurrent-{i}")
            return True
        except AssessmentCapacityExceeded:
            return False

    with ThreadPoolExecutor(max_workers=12) as pool:
        assert sum(pool.map(attempt, range(12))) == 3
    assert repo.assessment_admission_snapshot()["outstanding"] == 3
    with pg_clean.connect() as conn:
        assert conn.scalar(sa.select(sa.func.count()).select_from(schema.generation_jobs)) == 3


def test_ready_raw_and_failed_gap_hold_credit_until_cursor_projection(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    _created(repo, "gap", user_id="member")
    configure(repo, global_limit=4, member_limit=4)
    for i in (1, 2):
        job = start(repo, "gap", f"m{i}").job
        _commit_ready(repo, "gap", job.job_id, job, text="stored reply")
    assert repo.assessment_admission_snapshot()["outstanding"] == 2
    claims = {job.turn_no: job for job in repo.claim_assessment_jobs(batch=2, lease_seconds=60)}
    repo.store_claimed_assessment_result(
        "gap", result=_result(repo, "gap", 2), claim_version=claims[2].claim_version
    )
    repo.project_assessment_results("gap", projector=project_assessment_results)
    assert repo.assessment_admission_snapshot()["outstanding"] == 2
    repo.store_claimed_assessment_result(
        "gap", result=_result(repo, "gap", 1), claim_version=claims[1].claim_version
    )
    repo.project_assessment_results("gap", projector=project_assessment_results)
    assert repo.assessment_admission_snapshot()["outstanding"] == 0
    assert (
        PostgresChapterRunRepository(pg_clean).assessment_admission_snapshot()["outstanding"] == 0
    )


@pytest.mark.parametrize("terminal_status", ["READY", "FAILED"])
def test_stale_failure_cannot_release_retried_or_committed_credit(pg_clean, terminal_status):
    repo = postgres_contract_repository(pg_clean)
    _created(repo, "retry", user_id="member")
    configure(repo, global_limit=1, member_limit=1)
    first = start(repo, "retry").job
    repo.fail_generation(
        first.job_id, error_code="TIMEOUT", retryable=True, message="", claim_attempt=1
    )
    assert repo.assessment_admission_snapshot()["outstanding"] == 0
    second = start(repo, "retry").job
    with pytest.raises(StaleGenerationClaim):
        repo.fail_generation(
            first.job_id, error_code="LATE", retryable=True, message="", claim_attempt=1
        )
    assert repo.assessment_admission_snapshot()["outstanding"] == 1
    assert second.attempts == 2
    if terminal_status == "READY":
        _commit_ready(repo, "retry", second.job_id, second, text="committed")
    else:
        repo.fail_generation(
            second.job_id, error_code="SECOND_FAILED", retryable=True, message="", claim_attempt=2
        )
    terminal = repo.generation_terminal_event(second.job_id, claim_attempt=2)
    before = _terminal_fence_rows(pg_clean, "retry")
    with pytest.raises(StaleGenerationClaim):
        repo.fail_generation(
            second.job_id, error_code="STALE_AFTER_TERMINAL", retryable=True,
            message="", claim_attempt=1,
        )
    assert _terminal_fence_rows(pg_clean, "retry") == before
    assert repo.fail_generation(
        second.job_id, error_code="LATE", retryable=True, message="", claim_attempt=2
    ) == terminal
    assert _terminal_fence_rows(pg_clean, "retry") == before
    assert repo.assessment_admission_snapshot()["outstanding"] == (terminal_status == "READY")


def _terminal_fence_rows(engine, run_id):
    """Exact durable rows, including credits/counters, must survive stale shortcuts."""
    with engine.connect() as conn:
        result = {}
        for table in (schema.generation_jobs, schema.generation_events,
                      schema.assessment_admission_credits, schema.dialogue_turns,
                      schema.assessment_jobs):
            query = sa.select(table).where(table.c.run_id == run_id).order_by(*table.primary_key.columns)
            result[table.name] = [dict(row) for row in conn.execute(query).mappings()]
        result["counters"] = [dict(row) for row in conn.execute(
            sa.select(schema.capacity_counters).order_by(schema.capacity_counters.c.scope)
        ).mappings()]
        result["run"] = dict(conn.execute(sa.select(schema.chapter_runs).where(
            schema.chapter_runs.c.id == run_id)).mappings().one())
        return result


def test_shadow_preserves_run3_then_cohort_replaces_it_and_noncohort_keeps_it(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    _enqueue_turns(repo, "cohort", 3, user_id="member")
    _enqueue_turns(repo, "outside", 3, user_id="other")
    with pytest.raises(AssessmentBacklog):
        start(repo, "cohort")
    configure(repo, global_limit=10, member_limit=5)
    start(repo, "cohort")
    with pytest.raises(AssessmentBacklog):
        start(repo, "outside")
    assert repo.assessment_admission_snapshot()["outstanding"] == 7


def test_abandoned_run_releases_reserved_and_unprojected_work(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    _enqueue_turns(repo, "close", 2, user_id="member")
    before = repo.load_run("close")
    repo.abandon_run(
        "close",
        expected_state_version=before.state_version,
        before=before.snapshot,
        after=replace(before.snapshot, status=ChapterStatus.ABANDONED),
    )
    assert repo.assessment_admission_snapshot()["outstanding"] == 0
    assert repo.claim_assessment_jobs(batch=3, lease_seconds=60) == ()


def test_existing_assessment_jobs_are_accounted_without_generation_rows(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    _enqueue_turns(repo, "legacy", 2, user_id="member")
    assert repo.assessment_admission_snapshot()["byState"] == {"ASSESSMENT": 2}
    configure(repo, global_limit=2, member_limit=2)
    with pytest.raises(AssessmentCapacityExceeded):
        start(repo, "legacy")


def test_free_chat_has_no_assessment_reservation(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    from tests.support.free_chat_storage import free_chat_content, new_run

    new_run(repo, "free", free_chat_content(repo), background="CLUB", user_id="member")
    configure(repo, global_limit=1, member_limit=1)
    start(repo, "free")
    assert repo.assessment_admission_snapshot()["outstanding"] == 0


def test_policy_audit_and_compare_swap_are_atomic(pg_clean):
    repo = PostgresChapterRunRepository(pg_clean)
    assert configure(repo) == 1
    with pytest.raises(ValueError, match="version"):
        configure(repo)
    with pg_clean.connect() as conn:
        row = conn.execute(sa.select(schema.assessment_admission_policy_audit)).mappings().one()
        assert row["actor"] == "test" and row["version"] == 1


def test_new_admission_rejects_within_a_second_if_policy_is_locked(pg_clean):
    import time

    repo = postgres_contract_repository(pg_clean)
    _created(repo, "locked", user_id="member")
    configure(repo)
    with pg_clean.connect() as holder:
        tx = holder.begin()
        holder.execute(sa.select(schema.assessment_admission_policy).with_for_update()).all()
        pool = ThreadPoolExecutor(max_workers=1)
        started = time.monotonic()
        future = pool.submit(start, repo, "locked")
        try:
            with pytest.raises(AssessmentCapacityExceeded):
                future.result(timeout=1)
            assert time.monotonic() - started < 1
        finally:
            tx.rollback()
            pool.shutdown(wait=True)


def test_member_budget_is_independent_of_global_budget(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    _created(repo, "limited-member", user_id="member")
    configure(repo, global_limit=20, member_limit=1)
    job = start(repo, "limited-member").job
    _commit_ready(repo, "limited-member", job.job_id, job, text="stored")
    with pytest.raises(AssessmentCapacityExceeded):
        start(repo, "limited-member", "next")
    assert repo.assessment_admission_snapshot()["outstanding"] == 1
    # An idempotent replay does not need another credit, even at capacity.
    assert start(repo, "limited-member").disposition.value == "READY_REPLAY"


def test_shadow_observes_overload_without_rejecting_new_work(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    for name in ("one", "two"):
        _created(repo, name, user_id=name)
    configure(repo, mode="shadow", global_limit=1, member_limit=1, members=())
    start(repo, "one")
    start(repo, "two")
    observed = repo.assessment_admission_snapshot()
    assert observed["outstanding"] == 2
    assert observed["shadowRejected"] == 1


def test_migration_backfills_active_generation_and_failed_assessment(pg_clean):
    from alembic import command
    from alembic.config import Config

    cfg = Config("alembic.ini")
    command.downgrade(cfg, "0010_generation_terminal_index")
    try:
        repo = postgres_contract_repository(pg_clean)
        _created(repo, "pre-migration", user_id="member")
        from tests.support.free_chat_storage import free_chat_content, new_run

        new_run(repo, "pre-free", free_chat_content(repo), background="CLUB", user_id="free")
        with pg_clean.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status) "
                    "VALUES ('pre-free',1,'FAILED')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO runtime.assessment_jobs(run_id,turn_no,status) "
                    "VALUES ('pre-migration',1,'FAILED')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO runtime.generation_jobs("
                    "job_id,run_id,turn_no,client_message_id,user_text,status,attempts) "
                    "VALUES ('pre-job','pre-migration',2,'m','hello','GENERATING_TEXT',1)"
                )
            )
        command.upgrade(cfg, "head")
        from relationship_quest_chat.adapters.storage.postgres.admission import backfill
        _created(repo, "post-cutover", user_id="post-owner")
        with pytest.raises(AssessmentCapacityExceeded):
            start(repo, "post-cutover")
        assert backfill(pg_clean, batch=1) == 1
        assert backfill(pg_clean, batch=1) == 1
        assert backfill(pg_clean, batch=1) == 0
        assert repo.assessment_admission_snapshot()["outstanding"] == 2
        assert repo.assessment_admission_snapshot()["byState"] == {"RESERVED": 1, "ASSESSMENT": 1}
        with pytest.raises(RuntimeError, match="accepted credits"):
            command.downgrade(cfg, "0010_generation_terminal_index")
    finally:
        command.upgrade(cfg, "head")


@pytest.mark.parametrize("mode", ["shadow", "off", "enforce"])
def test_policy_transition_cannot_skip_both_legacy_and_global_guards(pg_clean, monkeypatch, mode):
    from relationship_quest_chat.ports.chapter_run_repository import AdmissionPolicy

    repo = postgres_contract_repository(pg_clean)
    _enqueue_turns(repo, "policy-race", 3, user_id="member")
    configure(repo, global_limit=3, member_limit=3)
    # Either serial order must reject: old policy is globally full; new policy
    # removes this member from enforcement, restoring the legacy per-run cap.
    barrier = Barrier(2)

    def attempt():
        barrier.wait(timeout=5)
        with pytest.raises((AssessmentBacklog, AssessmentCapacityExceeded)):
            start(repo, "policy-race")

    def transition():
        barrier.wait(timeout=5)
        return repo.configure_assessment_admission(
            AdmissionPolicy(
                mode=mode, global_limit=10, member_limit=10,
                enforce_members=("other",) if mode == "enforce" else (),
            ), actor="operator", reason="change cohort", expected_version=1,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending_attempt = pool.submit(attempt)
        pending_transition = pool.submit(transition)
        pending_attempt.result(timeout=5)
        assert pending_transition.result(timeout=5) == 2
    assert repo.assessment_admission_snapshot()["outstanding"] == 3


def test_generation_failure_does_not_lock_policy_before_run(pg_clean):
    import time
    from threading import Event

    repo = postgres_contract_repository(pg_clean)
    _created(repo, "failure-race", user_id="member")
    configure(repo)
    job = start(repo, "failure-race").job
    with pg_clean.connect() as holder, ThreadPoolExecutor(max_workers=1) as pool:
        tx = holder.begin()
        holder.execute(
            sa.text("SELECT id FROM runtime.chapter_runs WHERE id='failure-race' FOR UPDATE")
        )
        holder_pid = holder.scalar(sa.text("SELECT pg_backend_pid()"))
        entered = Event()

        def fail():
            entered.set()
            return repo.fail_generation(
                job.job_id,
                error_code="TIMEOUT",
                retryable=True,
                message="",
                claim_attempt=job.attempts,
            )

        future = pool.submit(fail)
        assert entered.wait(5)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with pg_clean.connect() as observer:
                blocked = observer.scalar(
                    sa.text(
                        "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                        "WHERE :pid = ANY(pg_blocking_pids(pid)))"
                    ),
                    {"pid": holder_pid},
                )
            if blocked:
                break
            time.sleep(0.01)
        else:
            pytest.fail("failure transaction never reached the held run lock")
        try:
            holder.execute(
                sa.text(
                    "UPDATE runtime.chapter_runs SET status='ABANDONED' WHERE id='failure-race'"
                )
            )
            tx.commit()
        finally:
            if tx.is_active:
                tx.rollback()
        assert future.result(timeout=5).event_type == "failed"
    assert repo.assessment_admission_snapshot()["outstanding"] == 0


def _wait_for_blocked_connection(engine, blocker_pid):
    import time

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            if conn.scalar(
                sa.text(
                    "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                    "WHERE :pid = ANY(pg_blocking_pids(pid)))"
                ),
                {"pid": blocker_pid},
            ):
                return
        time.sleep(0.01)
    pytest.fail("expected independent transaction did not block")


def test_assessment_transfer_waiting_on_abandon_cannot_resurrect_credit(pg_clean):
    repo = postgres_contract_repository(pg_clean)
    _created(repo, "transfer-race", user_id="member")
    with pg_clean.connect() as holder, ThreadPoolExecutor(max_workers=1) as pool:
        tx = holder.begin()
        holder.execute(
            sa.text("SELECT id FROM runtime.chapter_runs WHERE id='transfer-race' FOR UPDATE")
        )
        pid = holder.scalar(sa.text("SELECT pg_backend_pid()"))

        def old_insert():
            with pg_clean.begin() as conn:
                conn.execute(
                    sa.text(
                        "INSERT INTO runtime.assessment_jobs(run_id,turn_no) "
                        "VALUES ('transfer-race',1)"
                    )
                )

        future = pool.submit(old_insert)
        try:
            _wait_for_blocked_connection(pg_clean, pid)
            holder.execute(
                sa.text(
                    "UPDATE runtime.chapter_runs SET status='ABANDONED' WHERE id='transfer-race'"
                )
            )
            tx.commit()
        finally:
            if tx.is_active:
                tx.rollback()
        future.result(timeout=5)
    assert repo.assessment_admission_snapshot()["outstanding"] == 0


def test_free_chat_direct_assessment_insert_is_not_accounted(pg_clean):
    from tests.support.free_chat_storage import free_chat_content, new_run

    repo = postgres_contract_repository(pg_clean)
    new_run(repo, "free-direct", free_chat_content(repo), background="CLUB", user_id="member")
    with pg_clean.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO runtime.assessment_jobs(run_id,turn_no) VALUES ('free-direct',1)")
        )
    assert repo.assessment_admission_snapshot()["outstanding"] == 0


def test_upgrade_fences_old_writer_between_backfill_and_trigger_install(pg_clean, monkeypatch):
    from concurrent.futures import TimeoutError as FutureTimeout
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    cfg = Config("alembic.ini")
    command.downgrade(cfg, "0010_generation_terminal_index")
    repo = postgres_contract_repository(pg_clean)
    _created(repo, "migration-race", user_id="member")
    original_read = Path.read_text

    def pause_at_trigger_install(path, *args, **kwargs):
        sql = original_read(path, *args, **kwargs)
        if path.name == "0011_assessment_admission.sql":
            sql = sql.replace(
                "CREATE TRIGGER generation_assessment_admission",
                "SELECT pg_advisory_xact_lock(110019);\n"
                "CREATE TRIGGER generation_assessment_admission",
            )
        return sql

    monkeypatch.setattr(Path, "read_text", pause_at_trigger_install)
    with pg_clean.connect() as blocker, ThreadPoolExecutor(max_workers=2) as pool:
        blocker.execute(sa.text("SELECT pg_advisory_lock(110019)"))
        blocker_pid = blocker.scalar(sa.text("SELECT pg_backend_pid()"))
        upgrading = pool.submit(command.upgrade, cfg, "head")
        _wait_for_blocked_connection(pg_clean, blocker_pid)

        def old_insert():
            with pg_clean.begin() as conn:
                conn.execute(
                    sa.text(
                        "INSERT INTO runtime.assessment_jobs(run_id,turn_no) "
                        "VALUES ('migration-race',1)"
                    )
                )

        writing = pool.submit(old_insert)
        try:
            with pytest.raises(FutureTimeout):
                writing.result(timeout=0.2)
        finally:
            blocker.execute(sa.text("SELECT pg_advisory_unlock(110019)"))
        upgrading.result(timeout=10)
        writing.result(timeout=5)
    assert repo.assessment_admission_snapshot()["outstanding"] == 1


def test_downgrade_fences_writers_before_zero_credit_guard(pg_clean):
    from concurrent.futures import TimeoutError as FutureTimeout
    from threading import Event

    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import Engine

    repo = postgres_contract_repository(pg_clean)
    _created(repo, "downgrade-race", user_id="member")
    checked, resume = Event(), Event()
    cfg = Config("alembic.ini")

    def after_guard(conn, cursor, statement, parameters, context, executemany):
        if (
            statement.strip()
            == "SELECT count(*) FROM runtime.assessment_admission_credits WHERE state<>'RELEASED'"
        ):
            checked.set()
            assert resume.wait(5)

    sa.event.listen(Engine, "after_cursor_execute", after_guard)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            downgrading = pool.submit(command.downgrade, cfg, "0010_generation_terminal_index")
            assert checked.wait(5)

            def old_insert():
                with pg_clean.begin() as conn:
                    conn.execute(
                        sa.text(
                            "INSERT INTO runtime.assessment_jobs(run_id,turn_no) "
                            "VALUES ('downgrade-race',1)"
                        )
                    )

            writing = pool.submit(old_insert)
            try:
                with pytest.raises(FutureTimeout):
                    writing.result(timeout=0.2)
            finally:
                resume.set()
            downgrading.result(timeout=10)
            writing.result(timeout=5)
    finally:
        resume.set()
        sa.event.remove(Engine, "after_cursor_execute", after_guard)
        command.upgrade(cfg, "head")
    from relationship_quest_chat.adapters.storage.postgres.admission import backfill
    backfill(pg_clean)
    assert repo.assessment_admission_snapshot()["outstanding"] == 1


def test_free_chat_does_not_wait_for_the_assessment_policy_lock(pg_clean):
    from tests.support.free_chat_storage import free_chat_content, new_run

    repo = postgres_contract_repository(pg_clean)
    new_run(repo, "free-locked", free_chat_content(repo), background="CLUB", user_id="member")
    configure(repo)
    with pg_clean.connect() as holder, ThreadPoolExecutor(max_workers=1) as pool:
        tx = holder.begin()
        holder.execute(sa.select(schema.assessment_admission_policy).with_for_update()).all()
        try:
            result = pool.submit(start, repo, "free-locked").result(timeout=1)
            assert result.disposition.value == "STARTED"
        finally:
            tx.rollback()
    assert repo.assessment_admission_snapshot()["outstanding"] == 0
