"""Generation-job persistence helpers shared by storage and inline tests."""

from __future__ import annotations

import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import (
    GenerationExecutionMode,
    TextSegment,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    AdmissionPolicy,
    GenerationReference,
)
from tests.support.run_scenarios import created_run, postgres_contract_repository


def start_inline_attempt(repository, run_id: str, message_id: str, *, lease_seconds: float = 30):
    return repository.start_generation_attempt(
        run_id, message_id, "hello", execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None, lease_seconds=lease_seconds,
    )


def begin_close(repository, run_id: str):
    stored = repository.load_run(run_id)
    return repository.begin_final(
        run_id, expected_state_version=stored.state_version, before=stored.snapshot,
        after=ChapterRuntime().begin_finalization(stored.snapshot),
    )


def commit_ready_text(repository, run_id: str, job_id: str, claimed, *, text: str) -> None:
    before = repository.load_run(run_id)
    after = ChapterRuntime().commit_dialogue(
        before.snapshot, user_message=claimed.user_text, character_dialogue=text
    )
    repository.commit_generation_text(
        job_id,
        before=before.snapshot,
        after=after,
        expected_state_version=before.state_version,
        claim_attempt=claimed.attempts,
        segments=(TextSegment("s1", text),),
    )


def start(repo, run, message="m"):
    return repo.start_generation_attempt(
        run,
        message,
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=60,
    )


def configure(repo, *, mode="enforce", global_limit=2, member_limit=2, members=("member",)):
    return repo.configure_assessment_admission(
        AdmissionPolicy(
            mode=mode, global_limit=global_limit, member_limit=member_limit, enforce_members=members
        ),
        actor="test",
        reason="capacity verification",
        expected_version=0,
    )


def failed_committed_reference(engine):
    from relationship_quest_chat.domain.turn_output import TextSegment

    repository = postgres_contract_repository(engine)
    runtime, before, version = created_run(repository, "failed-committed", user_id="owner-a")
    writer = PostgresChapterRunRepository(engine, run_events_enabled=True)
    started = writer.start_generation_attempt(
        "failed-committed",
        "message",
        "hello",
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=30,
    )
    after = runtime.commit_dialogue(
        before, user_message="hello", character_dialogue="committed words"
    )
    writer.project_generation_text(
        started.job.job_id,
        before=before,
        after=after,
        expected_state_version=version,
        claim_attempt=1,
        segments=(TextSegment("segment-1", "committed words"),),
    )
    failed = writer.fail_generation(
        started.job.job_id,
        error_code="OUTPUT_INTERRUPTED",
        retryable=True,
        message="",
        claim_attempt=1,
    )
    ref = GenerationReference(
        run_id="failed-committed",
        client_message_id="message",
        generation_job_id=started.job.job_id,
        attempt=1,
        terminal_event_id=failed.event_id,
        execution_mode=GenerationExecutionMode.INLINE,
    )
    return writer, ref, failed


def terminal_fence_rows(engine, run_id):
    """Exact durable rows, including credits/counters, must survive stale shortcuts."""
    with engine.connect() as conn:
        result = {}
        for table in (schema.generation_jobs, schema.generation_events,
                      schema.assessment_admission_credits, schema.dialogue_turns,
                      schema.assessment_jobs):
            query = sa.select(table).where(table.c.run_id == run_id).order_by(
                *table.primary_key.columns)
            result[table.name] = [dict(row) for row in conn.execute(query).mappings()]
        result["counters"] = [
            dict(row)
            for row in conn.execute(
                sa.select(schema.capacity_counters).order_by(schema.capacity_counters.c.scope)
            ).mappings()
        ]
        result["run"] = dict(
            conn.execute(sa.select(schema.chapter_runs).where(schema.chapter_runs.c.id == run_id))
            .mappings()
            .one()
        )
        return result
