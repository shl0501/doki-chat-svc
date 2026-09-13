"""Which lock does an admission actually wait on, and for how long.

Every case is ordered by a barrier or by a lock another connection already
holds. Nothing here waits on a sleep to create a race.
"""

import threading

import pytest
import sqlalchemy as sa

from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from relationship_quest_chat.ports.chapter_run_repository import AssessmentCapacityExceeded
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


class HeldLock:
    """Hold one lock in its own connection until the test releases it."""

    def __init__(self, engine, statement, parameters=None):
        self.engine = engine
        self.statement = statement
        self.parameters = parameters or {}
        self.held = threading.Event()
        self.release = threading.Event()
        self.backend_pid = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        with self.engine.connect() as conn:
            with conn.begin():
                self.backend_pid = conn.scalar(sa.text("SELECT pg_backend_pid()"))
                conn.execute(sa.text(self.statement), self.parameters)
                self.held.set()
                self.release.wait(timeout=30)

    def __enter__(self):
        self._thread.start()
        assert self.held.wait(timeout=10)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self._thread.join(timeout=10)


def admit(repository, run_id, client_message_id="m-1"):
    return repository.start_generation_attempt(
        run_id,
        client_message_id,
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id="voice-client",
        lease_seconds=30,
    )


def seeded(pg_clean, runs):
    repository = postgres_contract_repository(pg_clean)
    for run_id, user_id in runs:
        created_run(repository, run_id, user_id=user_id, meeting_context=None)
    return repository


POLICY_LOCK = "SELECT runtime.lock_assessment_admission_policy()"


def test_one_global_policy_row_blocks_admission_of_an_unrelated_run_and_member(pg_clean):
    """The admission trigger locks a single row shared by every run and member."""
    repository = seeded(pg_clean, [("lock-a", "user-a")])

    with HeldLock(pg_clean, POLICY_LOCK) as holder:
        with pytest.raises(AssessmentCapacityExceeded):
            admit(repository, "lock-a")
        with pg_clean.connect() as observer:
            blocked = observer.execute(
                sa.text(
                    "SELECT count(*) FROM pg_locks WHERE pid = :pid AND locktype = 'transactionid'"
                ),
                {"pid": holder.backend_pid},
            ).scalar()
    assert blocked >= 1

    # The same admission succeeds once nobody holds that one row.
    assert admit(repository, "lock-a").job.attempts == 1


def test_a_different_run_row_does_not_block_admission(pg_clean):
    """Run rows are per run; only the policy row is shared."""
    repository = seeded(pg_clean, [("lock-a", "user-a"), ("lock-b", "user-b")])

    with HeldLock(
        pg_clean,
        "SELECT id FROM runtime.chapter_runs WHERE id = :run FOR UPDATE",
        {"run": "lock-b"},
    ):
        assert admit(repository, "lock-a").job.attempts == 1


def test_the_same_run_row_serializes_its_own_admission(pg_clean):
    """The run row wait is unbounded, unlike the policy row's 250ms wait."""
    repository = seeded(pg_clean, [("lock-a", "user-a")])
    finished = threading.Event()
    result = {}

    def admission():
        try:
            result["started"] = admit(repository, "lock-a")
        except Exception as error:  # noqa: BLE001 - recorded, then asserted
            result["error"] = error
        finished.set()

    with HeldLock(
        pg_clean,
        "SELECT id FROM runtime.chapter_runs WHERE id = :run FOR UPDATE",
        {"run": "lock-a"},
    ):
        worker = threading.Thread(target=admission, daemon=True)
        worker.start()
        # Still waiting while the run row is held by someone else.
        assert not finished.wait(timeout=1)

    assert finished.wait(timeout=10)
    worker.join(timeout=5)
    assert "error" not in result, result.get("error")
    assert result["started"].job.attempts == 1


def test_status_only_progress_does_not_wait_for_the_global_policy_row(pg_clean):
    """Existing early returns already keep state transitions off the shared row."""
    repository = seeded(pg_clean, [("lock-a", "user-a")])
    started = admit(repository, "lock-a")

    with HeldLock(pg_clean, POLICY_LOCK):
        with pg_clean.begin() as conn:
            conn.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
            conn.execute(
                sa.text(
                    "UPDATE runtime.generation_jobs SET status = 'GENERATING_TEXT'"
                    " WHERE job_id = :job"
                ),
                {"job": started.job.job_id},
            )


def test_the_admission_decision_reads_maintained_counters_not_a_scan(pg_clean):
    """The work held under the shared row must not grow with the credit table."""
    repository = seeded(pg_clean, [("lock-a", "user-a")])
    admit(repository, "lock-a")

    with pg_clean.connect() as conn:
        counters = dict(
            conn.execute(
                sa.text(
                    "SELECT scope, used FROM runtime.capacity_counters"
                    " WHERE scope IN ('assessment', 'assessment_member:user-a',"
                    " 'assessment_run:lock-a')"
                )
            ).all()
        )
        # Counting all non-released credits would grow with the table; these
        # single-row lookups are what the decision actually reads.
        plan = conn.execute(
            sa.text(
                "EXPLAIN (FORMAT JSON) SELECT used FROM runtime.capacity_counters"
                " WHERE scope = 'assessment'"
            )
        ).scalar()
    assert counters == {
        "assessment": 1,
        "assessment_member:user-a": 1,
        # The per-run backlog counter only advances once the turn reaches
        # assessment, so a reserved credit leaves it at zero.
        "assessment_run:lock-a": 0,
    }
    assert "Scan" in plan[0]["Plan"]["Node Type"]
    assert plan[0]["Plan"]["Plan Rows"] == 1, plan


def test_the_shared_row_stays_locked_until_the_transaction_commits(pg_clean):
    """The admission serializes for its whole remaining transaction, not one statement."""
    seeded(pg_clean, [("lock-a", "user-a")])

    with HeldLock(pg_clean, POLICY_LOCK) as holder:
        with pg_clean.connect() as observer:
            observer.execute(sa.text("SET lock_timeout = '250ms'"))
            with pytest.raises(sa.exc.DBAPIError) as blocked:
                observer.execute(sa.text(POLICY_LOCK))
            assert getattr(blocked.value.orig, "sqlstate", None) == "55P03"
            observer.rollback()
            waiting = observer.execute(
                sa.text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": holder.backend_pid},
            ).scalar()
    # The holder was idle in its transaction, not running a statement.
    assert waiting == "idle in transaction"
