import asyncio

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.http_errors import register_exception_handlers
from relationship_quest_chat.adapters.http.inline_capacity import InlineGenerationCapacity
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import AssessmentBacklog, GenerationCapacityExceeded
from relationship_quest_chat.application.inline_generation import InlineGenerationService
from tests.test_inline_generation import _BlockingText, _Calls
from tests.test_split_run_repository_contract import _created
from tests.test_turn_output_repository_contract import _begin_close, _commit_ready, _start_inline


def test_retryable_inline_errors_include_retry_after() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/{kind}")
    def fail(kind: str) -> None:
        if kind == "capacity":
            raise GenerationCapacityExceeded()
        raise AssessmentBacklog()

    with TestClient(app, raise_server_exceptions=False) as client:
        capacity = client.get("/capacity")
        backlog = client.get("/backlog")
    assert (capacity.status_code, capacity.headers["Retry-After"]) == (429, "1")
    assert capacity.json()["detail"]["error"]["code"] == "GENERATION_CAPACITY_EXCEEDED"
    assert (backlog.status_code, backlog.headers["Retry-After"]) == (409, "1")


def _fill_assessment_backlog(repository, run_id: str) -> None:
    for turn in range(repository.pending_assessment_count(run_id), 3):
        before = repository.load_run(run_id)
        after = ChapterRuntime().commit_dialogue(
            before.snapshot, user_message=f"message {turn}", character_dialogue="saved turn"
        )
        repository.commit_turn(
            run_id, before=before.snapshot, after=after,
            expected_state_version=before.state_version,
            client_message_id=f"committed-{turn}", enqueue_assessment=True,
        )


def _complete_empty_run(repository, run_id: str) -> None:
    runtime = ChapterRuntime()
    before = repository.load_run(run_id)
    settled = runtime.settle(before.snapshot, terminal_action_present=True)
    version = repository.record_settlement(
        run_id, before=before.snapshot, after=settled,
        expected_state_version=before.state_version,
    )
    repository.record_completion(
        run_id, before=settled, after=runtime.complete_without_dialogue(settled),
        expected_state_version=version, client_message_id=None,
    )


@pytest.mark.parametrize("pressure", ["backlog", "capacity"])
@pytest.mark.parametrize("retry", [False, True])
def test_closed_run_generation_is_nonretryable_without_provider_work(
    pressure, retry, monkeypatch
) -> None:
    repository = InMemoryChapterRunRepository()
    run_id = "closed-inline-run"
    _created(repository, run_id)
    if retry:
        job = _start_inline(repository, run_id, "m_1").job
        repository.fail_generation(
            job.job_id, error_code="PROVIDER_TIMEOUT", retryable=True, message="",
            claim_attempt=job.attempts,
        )
    if pressure == "backlog":
        _fill_assessment_backlog(repository, run_id)
    _begin_close(repository, run_id)
    if pressure == "capacity":
        _complete_empty_run(repository, run_id)

    def forbidden_transcript_load(*_args, **_kwargs):
        raise AssertionError("closed-run admission loaded the full transcript")

    monkeypatch.setattr(repository, "load_run", forbidden_transcript_load)

    async def scenario():
        provider = _BlockingText()
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=5)
        service = InlineGenerationService(
            repository, text=provider, capacity=capacity, calls=_Calls(),
            lease_seconds=30, provider_timeout_seconds=1,
        )
        active = await capacity.acquire()
        waiter = asyncio.create_task(capacity.acquire())
        await asyncio.sleep(0)
        assert capacity.waiting == 1
        app = FastAPI()
        register_exception_handlers(app)

        @app.post("/message")
        async def admit():
            session = await service.open(run_id, "m_1", "hello")
            return {"events": [item.event async for item in session.events()]}

        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post("/message")
            assert response.status_code == 409
            assert response.json()["detail"]["error"]["code"] == "TURN_SUPERSEDED"
            assert response.json()["detail"]["error"]["retryable"] is False
            assert "Retry-After" not in response.headers
            assert provider.calls == 0
            assert (capacity.active, capacity.waiting, capacity.rejections) == (1, 1, 0)
        finally:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            await active.release()
            await capacity.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=2))


@pytest.mark.parametrize("ready", [False, True])
def test_closed_inline_run_replays_terminal_output_before_backlog_and_capacity(ready) -> None:
    repository = InMemoryChapterRunRepository()
    run_id = "closed-inline-replay"
    _created(repository, run_id)
    job = _start_inline(repository, run_id, "m_1").job
    if ready:
        _commit_ready(repository, run_id, job.job_id, job, text="saved response")
    else:
        repository.fail_generation(
            job.job_id, error_code="FILTERED", retryable=False, message="",
            claim_attempt=job.attempts,
        )
    _fill_assessment_backlog(repository, run_id)
    _begin_close(repository, run_id)

    async def scenario():
        provider = _BlockingText()
        capacity = InlineGenerationCapacity(max_in_flight=1, max_waiters=1, wait_timeout=5)
        service = InlineGenerationService(
            repository, text=provider, capacity=capacity, calls=_Calls(),
            lease_seconds=30, provider_timeout_seconds=1,
        )
        active = await capacity.acquire()
        waiter = asyncio.create_task(capacity.acquire())
        await asyncio.sleep(0)
        try:
            session = await service.open(run_id, "m_1", "hello")
            events = [item async for item in session.events()]
            assert [item.event for item in events] == [
                "accepted", "output_ready" if ready else "failed",
            ]
            assert events[-1].durable.job_id == job.job_id
            assert provider.calls == 0
            assert (capacity.active, capacity.waiting, capacity.rejections) == (1, 1, 0)
        finally:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            await active.release()
            await capacity.close()

    asyncio.run(asyncio.wait_for(scenario(), timeout=2))
