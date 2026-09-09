"""A real SIGKILL must leave recovery to the durable lease and normal worker loop."""

from __future__ import annotations

import signal
import time
from dataclasses import dataclass
from datetime import timedelta
from multiprocessing import get_context

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.domain.assessment.models import TurnAssessment
from tests.test_split_run_repository_contract import (
    _enqueue_turns,
    postgres_contract_repository,
)

pytestmark = pytest.mark.pg

LEASE_SECONDS = 3.0
POLL_SECONDS = 0.05
DB_BUDGET_SECONDS = 2.0


@dataclass(frozen=True)
class _Assessment:
    assessment: TurnAssessment


class _LocalPipeline:
    def __init__(self, calls, entered, block):
        self.calls, self.entered, self.block = calls, entered, block

    def assess_turn(self, **kwargs):
        with self.calls.get_lock():
            self.calls.value += 1
        self.entered.set()
        if self.block is not None:
            # This is a local stand-in for an SDK call; the parent kills its process.
            assert self.block.wait(20), "the first worker was not killed during inference"
        return _Assessment(TurnAssessment())


class _LocalFactory:
    user_display_name = None

    def __init__(self, calls, entered, block):
        self.calls, self.entered, self.block = calls, entered, block

    def make(self, **kwargs):
        return _LocalPipeline(self.calls, self.entered, self.block)


class _ObservedClaims(PostgresChapterRunRepository):
    """Observe real claims without replacing recovery, locking, or the DB clock."""

    def __init__(self, engine, observations):
        super().__init__(engine)
        self._observations = observations
        self._reported_empty = False

    def claim_assessment_jobs(self, **kwargs):
        jobs = super().claim_assessment_jobs(**kwargs)
        with self._engine.connect() as connection:
            after = connection.scalar(sa.select(sa.func.clock_timestamp()))
            if jobs:
                job = jobs[0]
                lease_expiry = connection.scalar(sa.select(
                    schema.assessment_jobs.c.lease_expires_at,
                ).where(
                    schema.assessment_jobs.c.run_id == job.run_id,
                    schema.assessment_jobs.c.turn_no == job.turn_no,
                    schema.assessment_jobs.c.claim_version == job.claim_version,
                ))
        if jobs:
            # _CLAIM_SQL stores now() + lease_seconds. The scheduler cannot start
            # renewal until this method returns, so this is the durable claim time.
            claimed_at = lease_expiry - timedelta(seconds=kwargs["lease_seconds"])
            self._observations.put(("claimed", claimed_at, after, job.claim_version))
        elif not self._reported_empty:
            self._reported_empty = True
            self._observations.put(("empty", None, after, None))
        return jobs


def _worker_process(database_url, calls, entered, block, ready, begin, stop, observations):
    engine = sa.create_engine(
        database_url,
        pool_size=3,
        max_overflow=0,
        pool_timeout=1,
        connect_args={"connect_timeout": 1, "options": "-c statement_timeout=1000"},
    )
    try:
        # Warm both children before claiming so process startup cannot consume the
        # short lease or prevent the successor's explicit pre-expiry observation.
        with engine.connect() as connection:
            connection.execute(sa.select(1))
        ready.set()
        assert begin.wait(15), "worker startup was not released"
        repository = (
            _ObservedClaims(engine, observations)
            if observations is not None else PostgresChapterRunRepository(engine)
        )
        AssessmentWorker(
            repository=repository,
            pipeline_factory=_LocalFactory(calls, entered, block),
            config=WorkerConfig(
                batch_size=1,
                max_in_flight=1,
                lease_seconds=LEASE_SECONDS,
                poll_interval_seconds=POLL_SECONDS,
            ),
        ).run_forever(stop=stop)
    finally:
        engine.dispose()


def _job_and_clock(engine, run_id):
    with engine.connect() as connection:
        return connection.execute(sa.select(
            schema.assessment_jobs,
            sa.func.clock_timestamp().label("observed_at"),
        ).where(schema.assessment_jobs.c.run_id == run_id)).mappings().one()


def _result_counts(engine, run_id):
    with engine.connect() as connection:
        return connection.execute(sa.select(
            sa.select(sa.func.count()).select_from(schema.assessment_results).where(
                schema.assessment_results.c.run_id == run_id,
            ).scalar_subquery().label("raw"),
            sa.select(sa.func.count()).select_from(schema.turn_assessments).where(
                schema.turn_assessments.c.run_id == run_id,
            ).scalar_subquery().label("canonical"),
            sa.func.clock_timestamp().label("observed_at"),
        )).mappings().one()


def test_sigkill_recovers_after_real_lease_expiry_with_one_raw_and_projection(
    pg_clean, record_testsuite_property,
):
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_assessment_sigkill_real_expiry"
    _enqueue_turns(repository, run_id, 1, meeting_context="ARRANGED_INTRODUCTION")
    context = get_context("spawn")
    calls = context.Value("i", 0)
    blocked = context.Event()
    observations = context.Queue()
    ready = [context.Event(), context.Event()]
    begin = [context.Event(), context.Event()]
    entered = [context.Event(), context.Event()]
    stop = [context.Event(), context.Event()]
    database_url = pg_clean.url.render_as_string(hide_password=False)
    children = [context.Process(
        target=_worker_process,
        args=(
            database_url, calls, entered[index], blocked if index == 0 else None,
            ready[index], begin[index], stop[index], observations if index == 1 else None,
        ),
    ) for index in range(2)]
    for child in children:
        child.start()
    try:
        assert all(event.wait(10) for event in ready), "workers did not initialize"
        begin[0].set()
        assert entered[0].wait(5), "first worker did not enter its local provider"
        original = _job_and_clock(pg_clean, run_id)
        assert original["status"] == "RUNNING"
        assert _result_counts(pg_clean, run_id)["raw"] == 0

        children[0].kill()
        children[0].join(2)
        assert children[0].exitcode == -signal.SIGKILL
        # Read after SIGKILL/join: the original worker can no longer renew this
        # recorded expiry. The test never writes the lease or invokes recovery.
        observed_monotonic = time.monotonic()
        abandoned = _job_and_clock(pg_clean, run_id)
        expiry = abandoned["lease_expires_at"]
        remaining = (expiry - abandoned["observed_at"]).total_seconds()
        assert remaining > 1.0, "SIGKILL did not leave a useful pre-expiry interval"
        assert abandoned["claim_version"] == original["claim_version"]
        deadline = observed_monotonic + remaining + 2 * POLL_SECONDS + DB_BUDGET_SECONDS

        begin[1].set()
        kind, _, empty_at, _ = observations.get(timeout=remaining)
        assert kind == "empty", "successor claimed a still-live lease"
        assert empty_at < expiry, "no real pre-expiry claim was observed"
        assert not entered[1].is_set()
        assert calls.value == 1

        kind, claimed_at, _, claim_version = observations.get(
            timeout=max(0.01, deadline - time.monotonic()),
        )
        assert kind == "claimed"
        assert claimed_at >= expiry, "successor reclaimed before the durable lease expired"
        assert claim_version == original["claim_version"] + 1
        while True:
            counts = _result_counts(pg_clean, run_id)
            if counts["raw"] == counts["canonical"] == 1:
                break
            assert time.monotonic() < deadline, "recovery exceeded lease + 2 polls + DB budget"
            time.sleep(POLL_SECONDS)
        assert time.monotonic() <= deadline
        assert calls.value == 2, "inference must run once in each owner, with no extra replay"

        stop[1].set()
        children[1].join(5)
        assert children[1].exitcode == 0
        final = _job_and_clock(pg_clean, run_id)
        assert (final["status"], final["claim_version"]) == ("DONE", claim_version)
        with pg_clean.connect() as connection:
            assert connection.scalar(sa.select(
                schema.assessment_results.c.accepted_claim_version,
            ).where(schema.assessment_results.c.run_id == run_id)) == claim_version
        snapshot = repository.load_run(run_id).snapshot
        assert snapshot.assessed_through_turn == 1
        assert len(snapshot.assessment_submissions) == 1
        assert repository.pending_assessment_count(run_id) == 0
        assert repository.pending_assessment_projection_runs(batch=1) == ()
        for name, value in {
            "lease_seconds": LEASE_SECONDS,
            "recovery_poll_seconds": POLL_SECONDS,
            "database_budget_seconds": DB_BUDGET_SECONDS,
            "durable_lease_expiry": expiry.isoformat(),
            "claim_after_expiry_seconds": (claimed_at - expiry).total_seconds(),
            "projection_after_expiry_seconds": (counts["observed_at"] - expiry).total_seconds(),
            "original_claim_version": original["claim_version"],
            "successor_claim_version": claim_version,
            "killed_exit_code": children[0].exitcode,
        }.items():
            record_testsuite_property(f"assessment_sigkill_{name}", value)
    finally:
        for event in stop:
            event.set()
        for child in children:
            if child.is_alive():
                child.kill()
            child.join(5)
        observations.close()
        observations.join_thread()
