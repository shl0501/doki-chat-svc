import pytest

from relationship_quest_chat.domain.turn_output import GenerationExecutionMode
from tests.test_split_run_repository_contract import _created, postgres_contract_repository

pytestmark = pytest.mark.pg


def test_manifest_resolves_historical_attempt_using_immutable_execution_mode(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.run_event_manifest import (
        resolve_manifests,
    )

    repo = postgres_contract_repository(pg_clean)
    _created(repo, "manifest-run", user_id="owner")
    first = repo.start_generation_attempt(
        "manifest-run",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        lease_seconds=120,
        tts_client_id=None,
    )
    failed = repo.fail_generation(
        first.job.job_id,
        claim_attempt=first.job.attempts,
        error_code="TEST_FAILURE",
        message="synthetic failure",
        retryable=True,
    )
    repo.start_generation_attempt(
        "manifest-run",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.WORKER,
        lease_seconds=120,
        tts_client_id=None,
    )
    ref = dict(
        ownerId="owner",
        runId="manifest-run",
        jobId=first.job.job_id,
        attempt=first.job.attempts,
        terminalEventId=str(failed.event_id),
    )
    manifest = resolve_manifests(pg_clean, [ref])
    assert manifest == [
        ref | dict(clientMessageId="message", turnNo=1, executionMode="inline", kind="MESSAGE")
    ]


def test_manifest_unknown_owner_fails_whole_batch_without_partial_identity(pg_clean):
    from relationship_quest_chat.adapters.storage.postgres.run_event_manifest import (
        ManifestUnavailable,
        resolve_manifests,
    )
    from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
    from tests.content_contracts import start_kwargs
    from tests.test_split_run_repository_contract import _new_run

    repo = postgres_contract_repository(pg_clean)
    snapshot = ChapterRuntime().start("manifest-run", opening_dialogue="pinned", **start_kwargs())
    repo.create_run(_new_run("manifest-run", user_id="owner"), initial_snapshot=snapshot)
    first = repo.start_opening_attempt(
        "manifest-run",
        "opening",
        execution_mode=GenerationExecutionMode.INLINE,
        lease_seconds=120,
        tts_client_id=None,
    )
    ref = dict(
        ownerId="owner",
        runId="manifest-run",
        jobId=first.job.job_id,
        attempt=first.job.attempts,
        terminalEventId=str(first.terminal.event_id),
    )
    assert resolve_manifests(pg_clean, [ref])[0]["kind"] == "OPENING"
    with pytest.raises(ManifestUnavailable):
        resolve_manifests(pg_clean, [ref, ref | {"ownerId": "another"}])
