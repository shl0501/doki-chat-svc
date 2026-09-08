"""Terminate only the inline cleanup connection and reconcile through a fresh one."""

from __future__ import annotations

import asyncio
import threading
import time
from uuid import uuid4

import psycopg
import pytest
import sqlalchemy as sa
from starlette.requests import Request

from relationship_quest_chat.adapters.http.generation_sse import (
    InlineStreamingResponse,
    inline_generation_stream,
)
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.domain.turn_output import GenerationStatus, TextSegment
from tests.test_inline_generation_asgi_disconnect import BlockingText, service_for
from tests.test_split_run_repository_contract import _created, postgres_contract_repository

pytestmark = pytest.mark.pg


class _TerminalProbe:
    def __init__(self, repository):
        self.repository = repository
        self.local = threading.local()
        self.entered = [threading.Event(), threading.Event()]
        self.release = [threading.Event(), threading.Event()]
        self.failed = threading.Event()
        self.backend_pids = []
        self.reads = []
        self.errors = []

    def __getattr__(self, name):
        return getattr(self.repository, name)

    def generation_terminal_event(self, job_id, *, claim_attempt):
        self.reads.append((job_id, claim_attempt))
        self.local.terminal_read = True
        try:
            return self.repository.generation_terminal_event(job_id, claim_attempt=claim_attempt)
        except sa.exc.OperationalError as error:
            # This is observed from the actual driver, never injected by the test.
            self.errors.append(error)
            self.failed.set()
            raise
        finally:
            self.local.terminal_read = False

    def after_cursor_execute(self, connection, cursor, statement, parameters, context, many):
        if not getattr(self.local, "terminal_read", False) or "generation_events" not in statement:
            return
        index = len(self.backend_pids)
        if index >= 2:
            return
        self.backend_pids.append(connection.connection.driver_connection.info.backend_pid)
        self.entered[index].set()
        # The real terminal SELECT has executed, but its transaction has not
        # completed or returned to cleanup. The parent kills only the first PID.
        assert self.release[index].wait(5), "terminal confirmation barrier was not released"


def _terminate_exact_backend(engine, *, pid, application_name):
    with engine.begin() as connection:
        selected = connection.execute(sa.text(
            "SELECT pid, pg_terminate_backend(pid) AS terminated FROM pg_stat_activity "
            "WHERE pid=:pid AND pid<>pg_backend_pid() AND datname=current_database() "
            "AND usename=current_user AND application_name=:application_name"
        ), {"pid": pid, "application_name": application_name}).mappings().one()
    assert selected["pid"] == pid
    assert selected["terminated"] is True


@pytest.mark.parametrize("committed_winner", [False, True])
def test_real_connection_loss_retains_inline_cleanup_until_exact_attempt_is_confirmed(
    pg_clean, committed_winner, record_testsuite_property,
):
    application_name = f"rqc-inline-loss-{uuid4().hex}"
    cleanup_engine = sa.create_engine(
        pg_clean.url,
        pool_size=1,
        max_overflow=0,
        pool_timeout=1,
        connect_args={
            "application_name": application_name,
            "connect_timeout": 1,
            "options": "-c statement_timeout=2000",
        },
    )
    repository = postgres_contract_repository(cleanup_engine)
    run_id = "inline-connection-loss"
    _created(repository, run_id)
    probe = _TerminalProbe(repository)
    inspector = PostgresChapterRunRepository(pg_clean)

    async def scenario():
        text = BlockingText()
        service, calls, capacity = service_for(probe, text)
        session = await service.open(run_id, "message", "hello")
        job_id, attempt = session.job.job_id, session.job.attempts
        winner = None
        if committed_winner:
            before = inspector.load_run(run_id)
            after = ChapterRuntime().commit_dialogue(
                before.snapshot, user_message="hello", character_dialogue="committed winner",
            )
            winner = inspector.commit_generation_text(
                job_id,
                before=before.snapshot,
                after=after,
                expected_state_version=before.state_version,
                claim_attempt=attempt,
                segments=(TextSegment("winner-segment", "committed winner"),),
            )
        snapshot_before_cleanup = inspector.load_run(run_id).snapshot
        disconnected = asyncio.Event()
        disconnected_at = None
        scope = {
            "type": "http", "method": "POST", "path": "/stream", "headers": [],
            "asgi": {"version": "3.0", "spec_version": "2.3"},
        }

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal disconnected_at
            if message["type"] == "http.response.body" and b"event: accepted" in message["body"]:
                disconnected_at = time.monotonic()
                disconnected.set()

        response = InlineStreamingResponse(
            session, inline_generation_stream(request=Request(scope, receive), session=session),
        )
        consumer = asyncio.create_task(response(scope, receive, send))
        try:
            assert await asyncio.to_thread(probe.entered[0].wait, 3)
            provider_calls = text.calls
            assert provider_calls <= 1
            if provider_calls:
                assert text.closed_at is not None
            killed_pid = probe.backend_pids[0]
            await asyncio.to_thread(
                _terminate_exact_backend, pg_clean,
                pid=killed_pid, application_name=application_name,
            )
            probe.release[0].set()
            assert await asyncio.to_thread(probe.failed.wait, 2)
            assert len(probe.errors) == 1
            assert isinstance(probe.errors[0].orig, psycopg.OperationalError)
            assert probe.errors[0].connection_invalidated is True
            assert capacity.active == 1
            assert session in service._sessions
            assert run_id in service._live_runs
            assert not consumer.done()

            # The retained cleanup task retries on a newly connected backend. It
            # must still own capacity until that exact attempt's read completes.
            assert await asyncio.to_thread(probe.entered[1].wait, 3)
            replacement_pid = probe.backend_pids[1]
            assert replacement_pid != killed_pid
            assert probe.reads == [(job_id, attempt), (job_id, attempt)]
            assert capacity.active == 1
            assert session in service._sessions
            assert session._cleanup_task is not None and not session._cleanup_task.done()
            with pg_clean.connect() as connection:
                credit_before = connection.execute(sa.select(
                    schema.assessment_admission_credits,
                ).where(schema.assessment_admission_credits.c.run_id == run_id)).mappings().one()
            assert credit_before["state"] == ("ASSESSMENT" if committed_winner else "RESERVED")
            assert inspector.load_run(run_id).snapshot == snapshot_before_cleanup

            probe.release[1].set()
            await asyncio.wait_for(consumer, 3)
            assert disconnected_at is not None
            recovered_seconds = time.monotonic() - disconnected_at
            assert recovered_seconds < 5
            assert capacity.active == 0
            assert session not in service._sessions
            assert run_id not in service._live_runs
            assert cleanup_engine.pool.checkedout() == 0
            assert text.calls == provider_calls, "database recovery replayed the local provider"
            terminal = inspector.generation_terminal_event(job_id, claim_attempt=attempt)
            events = inspector.generation_events_after(run_id, after_event_id=0)
            final_job = inspector.generation_job_for_message(run_id, "message")
            with pg_clean.connect() as connection:
                credit = connection.execute(sa.select(
                    schema.assessment_admission_credits,
                ).where(schema.assessment_admission_credits.c.run_id == run_id)).mappings().one()
                dialogue_count = connection.scalar(sa.select(sa.func.count()).select_from(
                    schema.dialogue_turns,
                ).where(schema.dialogue_turns.c.run_id == run_id))
                assessment_count = connection.scalar(sa.select(sa.func.count()).select_from(
                    schema.assessment_jobs,
                ).where(schema.assessment_jobs.c.run_id == run_id))
            assert credit["generation_job_id"] == job_id
            assert credit["generation_attempt"] == attempt
            assert dialogue_count == assessment_count == int(committed_winner)
            assert inspector.load_run(run_id).snapshot == snapshot_before_cleanup
            if committed_winner:
                assert terminal == winner.output_ready
                assert final_job.status is GenerationStatus.READY
                assert credit["state"] == "ASSESSMENT"
                assert [event.event_type for event in events] == [
                    "accepted", "sentence", "output_ready",
                ]
            else:
                assert terminal.event_type == "failed"
                assert terminal.payload["errorCode"] == "CLIENT_DISCONNECTED"
                assert final_job.status is GenerationStatus.FAILED
                assert credit["state"] == "RELEASED"
                assert [event.event_type for event in events] == ["accepted", "failed"]
            prefix = f"inline_connection_loss_{'winner' if committed_winner else 'unfinished'}"
            for name, value in {
                "terminated_pid": killed_pid,
                "replacement_pid": replacement_pid,
                "driver_error": type(probe.errors[0].orig).__name__,
                "recovery_seconds": recovered_seconds,
                "attempt": attempt,
                "terminal": terminal.event_type,
                "credit_state": credit["state"],
            }.items():
                record_testsuite_property(f"{prefix}_{name}", value)
        finally:
            for release in probe.release:
                release.set()
            await asyncio.gather(consumer, return_exceptions=True)
            await service.aclose()
            await calls.close()
            await capacity.close()

    sa.event.listen(cleanup_engine, "after_cursor_execute", probe.after_cursor_execute)
    try:
        asyncio.run(scenario())
    finally:
        sa.event.remove(cleanup_engine, "after_cursor_execute", probe.after_cursor_execute)
        cleanup_engine.dispose()
