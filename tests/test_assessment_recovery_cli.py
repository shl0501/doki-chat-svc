from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from tests.support.run_scenarios import enqueue_turns, postgres_contract_repository


def test_recovery_cli_requires_attribution_before_opening_database():
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "relationship_quest_chat.operations.assessment_recovery",
            "--recover",
            "--run-id",
            "run-id",
            "--turn-no",
            "1",
        ],
        capture_output=True,
        text=True,
        env={key: value for key, value in os.environ.items() if not key.startswith("RQC_")},
    )
    assert completed.returncode == 2
    assert "--actor" in completed.stderr


@pytest.mark.pg
def test_cli_inspect_is_read_only_and_recover_persists_receipt(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    enqueue_turns(repository, "cli-run", 1, meeting_context="ARRANGED_INTRODUCTION")
    (job,) = repository.claim_assessment_jobs(batch=1, lease_seconds=300)
    repository.fail_assessment_job(
        job.run_id,
        1,
        claim_version=job.claim_version,
        retry_delay_seconds=None,
        failure_kind="authentication",
    )
    base = [
        sys.executable,
        "-m",
        "relationship_quest_chat.operations.assessment_recovery",
        "--run-id",
        job.run_id,
        "--turn-no",
        "1",
    ]
    env = {**os.environ, "GEMINI_API_KEY": "", "OPENAI_API_KEY": ""}
    inspection = subprocess.run(base, capture_output=True, text=True, env=env, check=True)
    state = json.loads(inspection.stdout)
    assert state["status"] == "FAILED"
    assert state["last_failure_kind"] == "authentication"
    with pg_clean.connect() as conn:
        assert (
            conn.scalar(sa.select(sa.func.count()).select_from(schema.assessment_recovery_audit))
            == 0
        )
    command = [
        *base,
        "--recover",
        "--user-id",
        repository.load_run(job.run_id).user_id,
        "--expected-claim-version",
        str(job.claim_version),
        "--actor",
        "oncall",
        "--reason",
        "Repaired provider credentials",
        "--recovery-id",
        "cli-recover-1",
    ]
    first = subprocess.run(command, capture_output=True, text=True, env=env, check=True)
    second = subprocess.run(command, capture_output=True, text=True, env=env, check=True)
    assert json.loads(first.stdout) == json.loads(second.stdout)
    assert json.loads(first.stdout)["action"] == "REQUEUE_INFERENCE"
    assert len(repository.assessment_recovery_history(job.run_id, 1)) == 1


@pytest.mark.pg
def test_cli_reports_actual_blocked_gap_age_and_excludes_abandoned(pg_clean):
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from tests.support.assessment_results import stored_result_for_turn

    repository = postgres_contract_repository(pg_clean)
    enqueue_turns(repository, "gap-age-run", 2, meeting_context="ARRANGED_INTRODUCTION")
    jobs = {
        job.turn_no: job for job in repository.claim_assessment_jobs(batch=2, lease_seconds=300)
    }
    repository.store_claimed_assessment_result(
        "gap-age-run",
        result=stored_result_for_turn(repository, "gap-age-run", 2),
        claim_version=jobs[2].claim_version,
    )
    with pg_clean.begin() as conn:
        conn.execute(
            sa.update(schema.assessment_jobs)
            .where(
                schema.assessment_jobs.c.run_id == "gap-age-run",
                schema.assessment_jobs.c.turn_no == 1,
            )
            .values(created_at=sa.func.clock_timestamp() - sa.text("interval '30 seconds'"))
        )
    command = [
        sys.executable,
        "-m",
        "relationship_quest_chat.operations.assessment_recovery",
        "--run-id",
        "gap-age-run",
        "--turn-no",
        "1",
    ]
    state = json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)
    assert 30 <= state["oldest_blocked_lane_seconds"] < 60
    persisted = repository.load_run("gap-age-run")
    repository.abandon_run(
        "gap-age-run",
        expected_state_version=persisted.state_version,
        before=persisted.snapshot,
        after=ChapterRuntime().abandon_without_settlement(persisted.snapshot),
    )
    state = json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)
    assert state["oldest_blocked_lane_seconds"] is None
    assert repository.claim_assessment_jobs(batch=5, lease_seconds=300) == ()
