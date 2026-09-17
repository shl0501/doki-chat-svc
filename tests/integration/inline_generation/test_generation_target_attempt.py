"""A pinned retry command can start its attempt at most once across HTTP owners."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, get_ident

import httpx
import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from relationship_quest_chat.adapters.http import app as app_module
from relationship_quest_chat.adapters.http.app import OpenOpeningBody, SendMessageBody
from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from relationship_quest_chat.domain.turn_output import (
    GenerationAttemptDisposition,
    GenerationExecutionMode,
    GenerationStatus,
    OpeningSource,
    TextSegment,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    GenerationInProgress,
    OpeningWindowClosed,
    TurnSuperseded,
)
from tests.support.content import start_kwargs
from tests.support.generation_jobs import begin_close, commit_ready_text
from tests.support.inline_fakes import BlockingText, Calls
from tests.support.run_scenarios import created_run, new_contract_run, postgres_contract_repository
from tests.support.scripted_pipeline import ScriptedPipeline, ScriptedPipelineFactory


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def target_repository(request):
    if request.param == "memory":
        return InMemoryChapterRunRepository()
    return postgres_contract_repository(request.getfixturevalue("pg_clean"))


def _start(repository, *, opening=False, target=1, lease=30):
    kwargs = dict(
        execution_mode=GenerationExecutionMode.INLINE,
        tts_client_id=None,
        lease_seconds=lease,
    )
    if target is not None:
        kwargs["target_attempt"] = target
    if opening:
        return repository.start_opening_attempt("target-run", "command", **kwargs)
    return repository.start_generation_attempt("target-run", "command", "hello", **kwargs)


def _fail(repository, started, *, retryable=True):
    return repository.fail_generation(
        started.job.job_id,
        error_code="CLIENT_DISCONNECTED",
        retryable=retryable,
        message="",
        claim_attempt=started.job.attempts,
    )


@pytest.mark.parametrize("opening", [False, True])
def test_duplicate_failed_target_replays_exact_attempt_without_starting_next(
    target_repository,
    opening,
):
    repository = target_repository
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    _fail(repository, first)
    second = _start(repository, opening=opening, target=2)
    terminal = _fail(repository, second)
    replay = _start(repository, opening=opening, target=2)
    assert replay.disposition is GenerationAttemptDisposition.FAILED_REPLAY
    assert replay.job.attempts == 2
    assert replay.job.job_id == first.job.job_id
    assert replay.accepted == second.accepted
    assert replay.terminal == terminal
    assert replay.job.last_error_retryable is True


@pytest.mark.parametrize("opening", [False, True])
def test_target_validation_cannot_create_skip_or_rewind_attempt(target_repository, opening):
    repository = target_repository
    created_run(repository, "target-run")
    with pytest.raises(GenerationInProgress):
        _start(repository, opening=opening, target=2)
    first = _start(repository, opening=opening)
    with pytest.raises(GenerationInProgress):
        _start(repository, opening=opening, target=1)
    _fail(repository, first)
    with pytest.raises(GenerationInProgress):
        _start(repository, opening=opening, target=3)
    second = _start(repository, opening=opening, target=2)
    _fail(repository, second)
    with pytest.raises(GenerationInProgress):
        _start(repository, opening=opening, target=1)
    assert _start(repository, opening=opening, target=2).job.attempts == 2


@pytest.mark.parametrize("opening", [False, True])
def test_expired_same_target_is_failed_without_implicit_next_attempt(target_repository, opening):
    repository = target_repository
    created_run(repository, "target-run")
    first = _start(repository, opening=opening, lease=0)
    replay = _start(repository, opening=opening, target=1)
    assert replay.disposition is GenerationAttemptDisposition.FAILED_REPLAY
    assert replay.job.attempts == 1
    assert replay.job.status is GenerationStatus.FAILED
    assert replay.job.last_error_code == "INLINE_LEASE_EXPIRED"
    assert replay.accepted == first.accepted
    assert replay.terminal.payload["attempt"] == 1
    assert _start(repository, opening=opening, target=2).job.attempts == 2


@pytest.mark.parametrize("opening", [False, True])
def test_target_terminal_replay_remains_readable_after_run_closes(target_repository, opening):
    repository = target_repository
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    terminal = _fail(repository, first)
    begin_close(repository, "target-run")
    replay = _start(repository, opening=opening, target=1)
    assert replay.accepted == first.accepted
    assert replay.terminal == terminal
    with pytest.raises((OpeningWindowClosed, TurnSuperseded)):
        _start(repository, opening=opening, target=2)


@pytest.mark.parametrize("opening", [False, True])
def test_omitted_target_preserves_legacy_automatic_retry(target_repository, opening):
    repository = target_repository
    created_run(repository, "target-run")
    first = _start(repository, opening=opening, target=None)
    _fail(repository, first)
    second = _start(repository, opening=opening, target=None)
    assert second.disposition is GenerationAttemptDisposition.STARTED
    assert second.job.attempts == 2


@pytest.mark.parametrize("opening", [False, True])
def test_nonretryable_failure_cannot_advance_target(target_repository, opening):
    repository = target_repository
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    terminal = _fail(repository, first, retryable=False)
    with pytest.raises(GenerationInProgress):
        _start(repository, opening=opening, target=2)
    assert _start(repository, opening=opening).terminal == terminal


def test_authored_opening_target_preserves_terminal_only_replay(target_repository):
    repository = target_repository
    snapshot = ChapterRuntime().start(
        "target-run",
        opening_dialogue="authored opening",
        **start_kwargs(),
    )
    repository.create_run(new_contract_run("target-run"), initial_snapshot=snapshot)
    first = _start(repository, opening=True)
    # 지금 커밋한 첫 마디는 READY_SPEAK(발화를 한 번 보낸다),
    # 같은 회선(여기선 회선 없음)의 그 뒤 요청은 READY_REPLAY(다시 보내지 않는다).
    assert first.disposition is GenerationAttemptDisposition.READY_SPEAK
    assert first.accepted is None
    assert first.terminal.payload["source"] == "pinned"
    begin_close(repository, "target-run")
    replay = _start(repository, opening=True)
    assert replay.disposition is GenerationAttemptDisposition.READY_REPLAY
    assert replay.accepted is None
    assert replay.terminal == first.terminal
    with pytest.raises(GenerationInProgress):
        _start(repository, opening=True, target=2)


@pytest.mark.parametrize("opening", [False, True])
def test_inline_admission_race_replays_exact_target_without_foreign_cleanup(opening):
    repository = InMemoryChapterRunRepository()
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    _fail(repository, first)
    other = []

    class FinishedBeforeAdmission:
        def __getattr__(self, name):
            operation = getattr(repository, name)
            if name not in {"start_generation_attempt", "start_opening_attempt"}:
                return operation

            def finish_then_replay(*args, **kwargs):
                started = _start(repository, opening=opening, target=2)
                terminal = _fail(repository, started)
                other.extend([started, terminal])
                return operation(*args, **kwargs)

            return finish_then_replay

    async def scenario():
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.01)
        service = InlineGenerationService(
            FinishedBeforeAdmission(),
            text=object(),
            calls=Calls(),
            capacity=capacity,
            lease_seconds=30,
            provider_timeout_seconds=1,
            heartbeat_seconds=1,
        )
        try:
            if opening:
                session = await service.open_opening("target-run", "command", target_attempt=2)
            else:
                session = await service.open("target-run", "command", "hello", target_attempt=2)
            events = [event async for event in session.events()]
            assert [event.event for event in events] == ["accepted", "failed"]
            assert events[0].durable == other[0].accepted
            assert events[1].durable == other[1]
            assert capacity.active == 0
            assert not service._sessions
            assert not service._live_runs
        finally:
            await service.aclose()
            await capacity.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("opening", [False, True])
def test_current_target_cannot_expire_a_locally_owned_provider(target_repository, opening):
    repository = target_repository
    created_run(repository, "target-run")

    async def scenario():
        provider = BlockingText()
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.01)
        service = InlineGenerationService(
            repository,
            text=provider,
            calls=Calls(),
            capacity=capacity,
            lease_seconds=0,
            provider_timeout_seconds=30,
            heartbeat_seconds=30,
        )

        async def open_target():
            if opening:
                return await service.open_opening("target-run", "command", target_attempt=1)
            return await service.open("target-run", "command", "hello", target_attempt=1)

        session = await open_target()
        events = session.events()
        assert (await anext(events)).event == "accepted"
        waiting = asyncio.create_task(anext(events))
        try:
            await asyncio.wait_for(provider.entered.wait(), timeout=2)
            with pytest.raises(GenerationInProgress):
                await open_target()
            current = repository.generation_job_for_message("target-run", "command")
            assert current.status is GenerationStatus.GENERATING_TEXT
            assert current.last_error_code is None
            assert provider.closed_at is None
            assert capacity.active == 1
            assert "target-run" in service._live_runs
            assert not any(
                event.event_type == "failed"
                for event in repository.generation_events_after("target-run", after_event_id=0)
            )
            engine = getattr(repository, "_engine", None)
            if engine is not None and not opening:
                with engine.connect() as connection:
                    assert (
                        connection.scalar(
                            sa.text(
                                "SELECT state FROM runtime.assessment_admission_credits "
                                "WHERE run_id='target-run' AND turn_no=1"
                            )
                        )
                        == "RESERVED"
                    )
        finally:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
            await events.aclose()
            await service.aclose()
            await capacity.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=10))


@pytest.mark.parametrize("opening", [False, True])
@pytest.mark.parametrize("ready", [False, True])
def test_terminal_target_respects_counted_cleanup_and_preserves_ready(opening, ready):
    repository = InMemoryChapterRunRepository()
    created_run(repository, "target-run")

    async def scenario():
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.01)
        releasing, release = asyncio.Event(), asyncio.Event()

        class HoldRelease:
            async def acquire(self):
                lease = await capacity.acquire()

                class HeldLease:
                    async def release(self):
                        releasing.set()
                        await release.wait()
                        await lease.release()

                return HeldLease()

        service = InlineGenerationService(
            repository,
            text=object(),
            calls=Calls(),
            capacity=HoldRelease(),
            lease_seconds=30,
            provider_timeout_seconds=30,
            heartbeat_seconds=30,
        )

        async def open_target():
            if opening:
                return await service.open_opening("target-run", "command", target_attempt=1)
            return await service.open("target-run", "command", "hello", target_attempt=1)

        session = await open_target()
        if ready:
            before = repository.load_run("target-run")
            if opening:
                repository.commit_opening_text(
                    session.job.job_id,
                    before=before.snapshot,
                    after=ChapterRuntime().pin_opening(before.snapshot, "saved opening"),
                    expected_state_version=before.state_version,
                    claim_attempt=1,
                    segments=(TextSegment("s1", "saved opening"),),
                    source=OpeningSource.GENERATED,
                )
            else:
                commit_ready_text(
                    repository, "target-run", session.job.job_id, session.job, text="saved answer"
                )
        closing = asyncio.create_task(session.aclose())
        try:
            await asyncio.wait_for(releasing.wait(), timeout=2)
            current = repository.generation_job_for_message("target-run", "command")
            assert current.status is (GenerationStatus.READY if ready else GenerationStatus.FAILED)
            if ready:
                replay = await open_target()
                assert [event.event async for event in replay.events()] == [
                    "accepted",
                    "output_ready",
                ]
            else:
                with pytest.raises(GenerationInProgress):
                    await open_target()
            assert capacity.active == 1
            assert "target-run" in service._live_runs
        finally:
            release.set()
            await closing
            await service.aclose()
            await capacity.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))


@pytest.mark.parametrize("opening", [False, True])
def test_inline_exact_failed_target_replays_without_provider_or_capacity(opening):
    repository = InMemoryChapterRunRepository()
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    terminal = _fail(repository, first)

    async def scenario():
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.01)
        occupied = await capacity.acquire()
        service = InlineGenerationService(
            repository,
            text=object(),
            calls=Calls(),
            capacity=capacity,
            lease_seconds=30,
            provider_timeout_seconds=1,
            heartbeat_seconds=1,
        )
        try:
            if opening:
                session = await service.open_opening("target-run", "command", target_attempt=1)
            else:
                session = await service.open("target-run", "command", "hello", target_attempt=1)
            events = [event async for event in session.events()]
            assert [event.event for event in events] == ["accepted", "failed"]
            assert events[0].durable == first.accepted
            assert events[1].durable == terminal
            assert capacity.active == 1
        finally:
            await service.aclose()
            await occupied.release()
            await capacity.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("opening", [False, True])
def test_ready_target_replays_after_closure_and_cannot_advance(target_repository, opening):
    repository = target_repository
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    if opening:
        before = repository.load_run("target-run")
        after = ChapterRuntime().pin_opening(before.snapshot, "saved opening")
        repository.commit_opening_text(
            first.job.job_id,
            before=before.snapshot,
            after=after,
            expected_state_version=before.state_version,
            claim_attempt=1,
            segments=(TextSegment("s1", "saved opening"),),
            source=OpeningSource.GENERATED,
        )
    else:
        commit_ready_text(repository, "target-run", first.job.job_id, first.job,
                          text="saved answer")
    with pytest.raises(GenerationInProgress):
        _start(repository, opening=opening, target=2)
    begin_close(repository, "target-run")
    replay = _start(repository, opening=opening, target=1)
    assert replay.job.attempts == 1
    assert replay.disposition is GenerationAttemptDisposition.READY_REPLAY
    assert replay.accepted == first.accepted
    assert replay.terminal.event_type == "output_ready"


@pytest.mark.parametrize("mode", ["inline", "worker"])
@pytest.mark.parametrize("opening", [False, True])
def test_actual_http_target_replays_retryable_failure_without_starting_next(
    monkeypatch, opening, mode
):
    repository = InMemoryChapterRunRepository()
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    _fail(repository, first)
    store = RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=repository,
    )
    monkeypatch.setenv("RQC_ENV", "development")
    monkeypatch.setenv("RQC_AUTH_MODE", "local")
    monkeypatch.setenv("GENERATION_EXECUTION_MODE", mode)
    monkeypatch.setattr(app_module, "_store", store)
    monkeypatch.setattr(app_module, "_inline_calls", Calls())

    async def scenario():
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=0.01)
        service = InlineGenerationService(
            repository,
            text=object(),
            calls=Calls(),
            capacity=capacity,
            lease_seconds=30,
            provider_timeout_seconds=1,
            heartbeat_seconds=1,
        )
        monkeypatch.setattr(app_module, "_inline_generation", service)
        body = {"clientMessageId": "command", "targetAttempt": 1}
        if not opening:
            body["userMessage"] = "hello"
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_module.app),
                base_url="http://test",
            ) as client:
                response = await client.post(
                    "/v1/runs/target-run/" + ("opening:stream" if opening else "messages:stream"),
                    json=body,
                    headers={"X-User-Id": "user_alice"},
                )
            if mode == "worker":
                assert response.status_code == 409, response.text
                assert response.json()["detail"]["error"]["code"] == "GENERATION_IN_PROGRESS"
                return
            assert response.status_code == 200, response.text
            assert response.text.count("event: accepted") == 1
            assert response.text.count("event: failed") == 1
            assert '"attempt":1' in response.text
            assert '"attempt":2' not in response.text
            assert capacity.active == 0
        finally:
            await service.aclose()
            await capacity.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("body", [SendMessageBody, OpenOpeningBody])
@pytest.mark.parametrize("target", [True, False, 0, -1, 1.0, "1"])
def test_http_target_is_a_strict_positive_integer(body, target):
    values = {"clientMessageId": "command", "targetAttempt": target}
    if body is SendMessageBody:
        values["userMessage"] = "hello"
    with pytest.raises(ValidationError):
        body.model_validate(values)


@pytest.mark.pg
@pytest.mark.parametrize("opening", [False, True])
def test_pg_concurrent_duplicate_target_two_has_one_acceptance(pg_clean, opening):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "target-run")
    first = _start(repository, opening=opening)
    _fail(repository, first)
    barrier = Barrier(2)

    def dispatch():
        barrier.wait(timeout=5)
        try:
            return _start(repository, opening=opening, target=2)
        except GenerationInProgress:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(dispatch) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    started = [value for value in results if value is not None]
    assert len(started) == 1
    assert started[0].job.attempts == 2
    terminal = _fail(repository, started[0])
    delayed = _start(repository, opening=opening, target=2)
    assert delayed.job.attempts == 2
    assert delayed.accepted == started[0].accepted
    assert delayed.terminal == terminal
    with pg_clean.connect() as connection:
        accepted_counts = connection.execute(
            sa.text(
                "SELECT payload->>'attempt', count(*) FROM runtime.generation_events "
                "WHERE job_id=:job AND event_type='accepted' GROUP BY payload->>'attempt'"
            ),
            {"job": first.job.job_id},
        ).all()
        assert dict(accepted_counts) == {"1": 1, "2": 1}
        assert (
            connection.scalar(
                sa.text(
                    "SELECT count(*) FROM runtime.assessment_admission_credits "
                    "WHERE run_id='target-run' AND state <> 'RELEASED'"
                )
            )
            == 0
        )
        assert (
            connection.scalar(
                sa.text("SELECT count(*) FROM runtime.dialogue_turns WHERE run_id='target-run'")
            )
            == 0
        )
    assert pg_clean.pool.checkedout() == 0


@pytest.mark.pg
def test_pg_targeted_opening_does_not_lock_run_while_waiting_for_commit_job(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "target-run")
    first = _start(repository, opening=True)
    before = repository.load_run("target-run")
    entering_job, entering_run, release = Event(), Event(), Event()
    dispatch_thread, commit_thread = [], []

    def observe(connection, cursor, statement, parameters, context, executemany):
        if (
            dispatch_thread
            and get_ident() == dispatch_thread[0]
            and "runtime.generation_jobs" in statement
            and "FOR UPDATE" in statement
        ):
            entering_job.set()
        if (
            commit_thread
            and get_ident() == commit_thread[0]
            and "runtime.chapter_runs" in statement
            and "FOR UPDATE" in statement
        ):
            connection.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
            entering_run.set()
            assert release.wait(timeout=5)

    def dispatch():
        dispatch_thread.append(get_ident())
        return _start(repository, opening=True, target=1)

    def commit():
        commit_thread.append(get_ident())
        return repository.commit_opening_text(
            first.job.job_id,
            before=before.snapshot,
            after=ChapterRuntime().pin_opening(before.snapshot, "committed opening"),
            expected_state_version=before.state_version,
            claim_attempt=1,
            segments=(TextSegment("s1", "committed opening"),),
            source=OpeningSource.GENERATED,
        )

    sa.event.listen(pg_clean, "before_cursor_execute", observe)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                completed = pool.submit(commit)
                assert entering_run.wait(timeout=3)
                response = pool.submit(dispatch)
                assert entering_job.wait(timeout=3)
                # Opening commit owns job then run. The retry must not hold the
                # inverse run lock while waiting for this transaction's job.
                release.set()
                committed = completed.result(timeout=5)
                replay = response.result(timeout=5)
            finally:
                release.set()
        assert replay.job.job_id == first.job.job_id
        assert replay.job.attempts == 1
        assert replay.accepted == first.accepted
        assert replay.terminal == committed.output_ready
        assert [dict(segment) for segment in replay.terminal.payload["segments"]] == [
            {"segmentId": "s1", "text": "committed opening"}
        ]
    finally:
        sa.event.remove(pg_clean, "before_cursor_execute", observe)


@pytest.mark.pg
def test_pg_new_opening_that_appears_during_dispatch_uses_nonblocking_job_lock(pg_clean):
    repository = postgres_contract_repository(pg_clean)
    created_run(repository, "target-run")
    looked_up, release = Event(), Event()
    dispatch_thread = []

    def pause_after_first_lookup(connection, cursor, statement, parameters, context, executemany):
        if (
            dispatch_thread
            and get_ident() == dispatch_thread[0]
            and not looked_up.is_set()
            and "runtime.generation_jobs" in statement
            and "FOR UPDATE" in statement
        ):
            looked_up.set()
            assert release.wait(timeout=5)

    def dispatch():
        dispatch_thread.append(get_ident())
        with pytest.raises(GenerationInProgress):
            _start(repository, opening=True, target=1)

    sa.event.listen(pg_clean, "after_cursor_execute", pause_after_first_lookup)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                response = pool.submit(dispatch)
                assert looked_up.wait(timeout=3)
                first = _start(repository, opening=True, target=1)
                with pg_clean.begin() as committing:
                    committing.execute(
                        sa.text(
                            "SELECT job_id FROM runtime.generation_jobs "
                            "WHERE job_id=:job FOR UPDATE"
                        ),
                        {"job": first.job.job_id},
                    )
                    release.set()
                    response.result(timeout=2)
            finally:
                release.set()
    finally:
        sa.event.remove(pg_clean, "after_cursor_execute", pause_after_first_lookup)
    current = repository.opening_generation_job("target-run")
    assert current.attempts == 1
    assert current.status is GenerationStatus.GENERATING_TEXT
