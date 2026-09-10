from __future__ import annotations

from multiprocessing import get_context
from queue import Empty

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.relationship.models import RelationshipAxis
from relationship_quest_chat.ports.chapter_run_repository import StaleAssessmentClaim
from tests.support.run_scenarios import (
    enqueue_turns,
    postgres_contract_repository,
    turn_assessment,
)

pytestmark = pytest.mark.pg

_PROCESS_TIMEOUT_SECONDS = 30.0


def _repository_in_child(database_url: str):
    engine = sa.create_engine(database_url, pool_pre_ping=True)
    return engine, PostgresChapterRunRepository(engine)


def _stale_call_outcome(call) -> str:
    try:
        call()
    except StaleAssessmentClaim:
        return "stale"
    except Exception as error:  # pragma: no cover - reported to the parent with no secrets
        return f"unexpected:{type(error).__name__}"
    return "returned"


def _stale_claim_process(
    database_url: str,
    run_id: str,
    turn_no: int,
    stale_claim_version: int,
    contend,
    expired_renew_done,
    current_claimed,
    stale_attempts_done,
    results,
) -> None:
    engine, repository = _repository_in_child(database_url)
    payload: dict[str, object] = {"role": "stale"}
    try:
        if not contend.wait(_PROCESS_TIMEOUT_SECONDS):
            raise TimeoutError("contention start was not released")
        payload["renew_while_expired"] = repository.renew_assessment_lease(
            run_id,
            turn_no,
            claim_version=stale_claim_version,
            lease_seconds=300.0,
        )
        expired_renew_done.set()
        if not current_claimed.wait(_PROCESS_TIMEOUT_SECONDS):
            raise TimeoutError("replacement claim was not created")

        payload["renew_after_reclaim"] = repository.renew_assessment_lease(
            run_id,
            turn_no,
            claim_version=stale_claim_version,
            lease_seconds=300.0,
        )
        payload["fail_after_reclaim"] = _stale_call_outcome(
            lambda: repository.fail_assessment_job(
                run_id,
                turn_no,
                retry_delay_seconds=None,
                claim_version=stale_claim_version,
            )
        )
        before = repository.load_run(run_id).snapshot
        after = ChapterRuntime().submit_assessment(
            before,
            turn_no=turn_no,
            assessment=turn_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
        )
        payload["result_after_reclaim"] = _stale_call_outcome(
            lambda: repository.record_claimed_assessment(
                run_id,
                turn_no=turn_no,
                before=before,
                after=after,
                claim_version=stale_claim_version,
            )
        )
    except Exception as error:  # pragma: no cover - surfaced as a deterministic assertion
        payload["error"] = type(error).__name__
    finally:
        expired_renew_done.set()
        stale_attempts_done.set()
        results.put(payload)
        engine.dispose()


def _recover_reclaim_and_complete_process(
    database_url: str,
    run_id: str,
    turn_no: int,
    contend,
    expired_renew_done,
    current_claimed,
    stale_attempts_done,
    results,
) -> None:
    engine, repository = _repository_in_child(database_url)
    payload: dict[str, object] = {"role": "current"}
    try:
        if not contend.wait(_PROCESS_TIMEOUT_SECONDS):
            raise TimeoutError("contention start was not released")
        payload["recovered"] = repository.recover_expired_leases()
        # Recovery and stale renewal still race. A renewal can briefly lock the
        # recovered PENDING row, so SKIP LOCKED may legitimately return no claim
        # until that transaction finishes.
        if not expired_renew_done.wait(_PROCESS_TIMEOUT_SECONDS):
            raise TimeoutError("expired renewal did not finish")
        claims = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)
        if len(claims) != 1:
            raise AssertionError(f"expected one replacement claim, got {len(claims)}")
        current = claims[0]
        payload["claim_version"] = current.claim_version
        current_claimed.set()

        if not stale_attempts_done.wait(_PROCESS_TIMEOUT_SECONDS):
            raise TimeoutError("stale attempts did not finish")
        before = repository.load_run(run_id).snapshot
        after = ChapterRuntime().submit_assessment(
            before,
            turn_no=turn_no,
            assessment=turn_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
        )
        repository.record_claimed_assessment(
            run_id,
            turn_no=turn_no,
            before=before,
            after=after,
            claim_version=current.claim_version,
        )
        payload["completed"] = True
    except Exception as error:  # pragma: no cover - surfaced as a deterministic assertion
        payload["error"] = type(error).__name__
    finally:
        current_claimed.set()
        results.put(payload)
        engine.dispose()


def _complete_claim_process(
    database_url: str,
    run_id: str,
    turn_no: int,
    claim_version: int,
    axis_value: str,
    reason: str,
    predecessor_done,
    completion_done,
    results,
) -> None:
    engine, repository = _repository_in_child(database_url)
    payload: dict[str, object] = {"role": f"turn_{turn_no}"}
    try:
        if predecessor_done is not None and not predecessor_done.wait(
            _PROCESS_TIMEOUT_SECONDS
        ):
            raise TimeoutError("predecessor completion was not observed")
        before = repository.load_run(run_id).snapshot
        after = ChapterRuntime().submit_assessment(
            before,
            turn_no=turn_no,
            assessment=turn_assessment(RelationshipAxis(axis_value), reason),
        )
        repository.record_claimed_assessment(
            run_id,
            turn_no=turn_no,
            before=before,
            after=after,
            claim_version=claim_version,
        )
        payload["assessed_through_turn"] = after.assessed_through_turn
    except Exception as error:  # pragma: no cover - surfaced as a deterministic assertion
        payload["error"] = type(error).__name__
    finally:
        if completion_done is not None:
            completion_done.set()
        results.put(payload)
        engine.dispose()


def _join_processes(processes) -> None:
    for process in processes:
        process.join(_PROCESS_TIMEOUT_SECONDS)
    alive = [process for process in processes if process.is_alive()]
    for process in alive:
        process.terminate()
        process.join(5.0)
    assert not alive, f"child processes did not exit: {[process.name for process in alive]}"
    assert [process.exitcode for process in processes] == [0] * len(processes)


def _receive_results(results, count: int) -> dict[str, dict[str, object]]:
    received: dict[str, dict[str, object]] = {}
    try:
        for _ in range(count):
            payload = results.get(timeout=5.0)
            received[str(payload["role"])] = payload
    except Empty:
        pytest.fail(f"received only {len(received)} of {count} child results")
    return received


def test_processes_fence_stale_renew_recovery_failure_and_result(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_process_lease_fence"
    enqueue_turns(repository, run_id, 1)
    (stale,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300.0)
    with pg_clean.begin() as connection:
        connection.execute(
            sa.update(schema.assessment_jobs)
            .where(
                schema.assessment_jobs.c.run_id == run_id,
                schema.assessment_jobs.c.turn_no == 1,
            )
            .values(lease_expires_at=sa.func.now() - sa.text("interval '1 second'"))
        )

    context = get_context("spawn")
    contend = context.Event()
    expired_renew_done = context.Event()
    current_claimed = context.Event()
    stale_attempts_done = context.Event()
    results = context.Queue()
    database_url = pg_clean.url.render_as_string(hide_password=False)
    processes = (
        context.Process(
            name="assessment-stale-claim",
            target=_stale_claim_process,
            args=(
                database_url,
                run_id,
                stale.turn_no,
                stale.claim_version,
                contend,
                expired_renew_done,
                current_claimed,
                stale_attempts_done,
                results,
            ),
        ),
        context.Process(
            name="assessment-recover-reclaim",
            target=_recover_reclaim_and_complete_process,
            args=(
                database_url,
                run_id,
                stale.turn_no,
                contend,
                expired_renew_done,
                current_claimed,
                stale_attempts_done,
                results,
            ),
        ),
    )
    for process in processes:
        process.start()
    contend.set()
    _join_processes(processes)
    by_role = _receive_results(results, 2)
    results.close()
    results.join_thread()

    assert by_role["stale"] == {
        "role": "stale",
        "renew_while_expired": False,
        "renew_after_reclaim": False,
        "fail_after_reclaim": "stale",
        "result_after_reclaim": "stale",
    }
    assert by_role["current"] == {
        "role": "current",
        "recovered": 1,
        "claim_version": stale.claim_version + 1,
        "completed": True,
    }
    persisted = repository.load_run(run_id).snapshot
    assert persisted.assessed_through_turn == 1
    assert {submission.turn_no for submission in persisted.assessment_submissions} == {1}
    with pg_clean.connect() as connection:
        status, claim_version, stored = connection.execute(
            sa.select(
                schema.assessment_jobs.c.status,
                schema.assessment_jobs.c.claim_version,
                sa.select(sa.func.count())
                .select_from(schema.turn_assessments)
                .where(schema.turn_assessments.c.run_id == run_id)
                .scalar_subquery(),
            ).where(
                schema.assessment_jobs.c.run_id == run_id,
                schema.assessment_jobs.c.turn_no == 1,
            )
        ).one()
    assert (status, claim_version, stored) == ("DONE", stale.claim_version + 1, 1)


def test_processes_complete_same_run_in_reverse_and_project_contiguously(pg_clean) -> None:
    repository = postgres_contract_repository(pg_clean)
    run_id = "run_process_reverse_projection"
    enqueue_turns(repository, run_id, 2)
    claims = {
        claim.turn_no: claim
        for claim in repository.claim_assessment_jobs(batch=2, lease_seconds=300.0)
    }
    assert set(claims) == {1, 2}
    initial = repository.load_run(run_id).snapshot
    runtime = ChapterRuntime()
    sequential_reference = runtime.submit_assessment(
        initial,
        turn_no=1,
        assessment=turn_assessment(RelationshipAxis.FAMILIARITY, "SHARED_INTEREST"),
    )
    sequential_reference = runtime.submit_assessment(
        sequential_reference,
        turn_no=2,
        assessment=turn_assessment(RelationshipAxis.TRUST, "RESPECTFUL_CURIOSITY"),
    )
    assert sequential_reference.assessed_through_turn == 2

    context = get_context("spawn")
    turn_two_done = context.Event()
    results = context.Queue()
    database_url = pg_clean.url.render_as_string(hide_password=False)
    processes = (
        context.Process(
            name="assessment-turn-one",
            target=_complete_claim_process,
            args=(
                database_url,
                run_id,
                1,
                claims[1].claim_version,
                RelationshipAxis.FAMILIARITY.value,
                "SHARED_INTEREST",
                turn_two_done,
                None,
                results,
            ),
        ),
        context.Process(
            name="assessment-turn-two",
            target=_complete_claim_process,
            args=(
                database_url,
                run_id,
                2,
                claims[2].claim_version,
                RelationshipAxis.TRUST.value,
                "RESPECTFUL_CURIOSITY",
                None,
                turn_two_done,
                results,
            ),
        ),
    )
    for process in processes:
        process.start()
    _join_processes(processes)
    by_role = _receive_results(results, 2)
    results.close()
    results.join_thread()

    assert by_role == {
        "turn_2": {"role": "turn_2", "assessed_through_turn": 0},
        "turn_1": {"role": "turn_1", "assessed_through_turn": 2},
    }
    snapshot = repository.load_run(run_id).snapshot
    assert snapshot.assessed_through_turn == 2
    assert snapshot == sequential_reference
    with pg_clean.connect() as connection:
        statuses = connection.execute(
            sa.select(schema.assessment_jobs.c.turn_no, schema.assessment_jobs.c.status)
            .where(schema.assessment_jobs.c.run_id == run_id)
            .order_by(schema.assessment_jobs.c.turn_no)
        ).all()
    assert statuses == [(1, "DONE"), (2, "DONE")]
