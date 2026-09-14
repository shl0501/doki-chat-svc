"""Real failed/retried opening transitions fence old terminal writers."""
import pytest

from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    OpeningSource,
    TextSegment,
)
from relationship_quest_chat.ports.chapter_run_repository import StaleGenerationClaim
from tests.support.generation_jobs import terminal_fence_rows
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


@pytest.mark.parametrize("terminal_status", ["READY", "FAILED"])
def test_opening_retry_terminal_rejects_old_attempt_without_mutation(pg_clean, terminal_status):
    repo = postgres_contract_repository(pg_clean)
    run_id = "opening-terminal-fence"
    created_run(repo, run_id)
    options = dict(execution_mode=GenerationExecutionMode.INLINE, tts_client_id=None,
                   lease_seconds=60)
    first = repo.start_opening_attempt(run_id, "opening", **options)
    repo.fail_generation(first.job.job_id, error_code="FIRST_FAILED", retryable=True,
                         message="", claim_attempt=1)
    second = repo.start_opening_attempt(run_id, "opening", **options)
    assert second.job.job_id == first.job.job_id and second.job.attempts == 2
    before = repo.load_run(run_id)
    after = ChapterRuntime().pin_opening(before.snapshot, "replacement opening")
    arguments = dict(before=before.snapshot, after=after,
                     expected_state_version=before.state_version,
                     segments=(TextSegment("opening-segment", "replacement opening"),),
                     source=OpeningSource.GENERATED)
    if terminal_status == "READY":
        committed = repo.commit_opening_text(second.job.job_id, claim_attempt=2, **arguments)
        terminal = committed.output_ready
    else:
        terminal = repo.fail_generation(second.job.job_id, error_code="SECOND_FAILED",
                                        retryable=True, message="", claim_attempt=2)
    durable = terminal_fence_rows(pg_clean, run_id)
    with pytest.raises(StaleGenerationClaim):
        repo.commit_opening_text(second.job.job_id, claim_attempt=1, **arguments)
    assert terminal_fence_rows(pg_clean, run_id) == durable
    with pytest.raises(StaleGenerationClaim):
        repo.fail_generation(second.job.job_id, error_code="STALE", retryable=True,
                             message="", claim_attempt=1)
    assert terminal_fence_rows(pg_clean, run_id) == durable
    assert repo.fail_generation(second.job.job_id, error_code="LATE", retryable=True,
                                message="", claim_attempt=2) == terminal
    if terminal_status == "READY":
        committed = repo.commit_opening_text(second.job.job_id, claim_attempt=2, **arguments)
        assert committed.output_ready == terminal
        assert repo.load_run(run_id).snapshot.opening_dialogue == "replacement opening"
    else:
        assert repo.load_run(run_id).snapshot.opening_dialogue is None
    assert terminal_fence_rows(pg_clean, run_id) == durable
    assert durable["assessment_admission_credits"] == []
