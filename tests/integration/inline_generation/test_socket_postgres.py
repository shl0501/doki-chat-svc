"""Loopback HTTP -> inline service -> real Gemini SDK, backed by PostgreSQL."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from contextlib import aclosing, asynccontextmanager, nullcontext

import httpx
import pytest
import uvicorn
from google import genai
from google.genai import types
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route

from relationship_quest_chat.adapters.http.generation_sse import (
    InlineStreamingResponse,
    inline_generation_stream,
)
from relationship_quest_chat.adapters.llm import provider_budget as budgets
from relationship_quest_chat.adapters.llm.gemini_native import GeminiNativeTextAuthorClient
from relationship_quest_chat.domain.turn_output import GenerationStatus
from relationship_quest_chat.ports.author import TextAuthorDelta
from tests.support.inline_fakes import inline_service_for
from tests.support.llm_fakes import gemini_native_config, gemini_text_request
from tests.support.run_scenarios import created_run, postgres_contract_repository

pytestmark = pytest.mark.pg


@asynccontextmanager
async def serve(app):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(app, log_level="error", access_log=False, lifespan="off")
    server = uvicorn.Server(config)
    server.capture_signals = nullcontext
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 5)
        sock.close()


@pytest.mark.parametrize("opening", [False, True])
def test_socket_disconnect_closes_real_sdk_and_pg_attempt_in_five_seconds(
    pg_clean, monkeypatch, caplog, opening
):
    async def scenario():
        budget = budgets.ProviderBudget(budgets.ProviderBudgetSettings(max_concurrency=1))
        monkeypatch.setattr(budgets, "_PROCESS_BUDGET", budget)
        wire_closed = asyncio.Event()
        calls_on_wire = 0

        async def provider(request):
            nonlocal calls_on_wire
            calls_on_wire += 1
            await request.body()

            async def chunks():
                try:
                    data = {
                        "candidates": [{"content": {"parts": [{"text": "draft"}], "role": "model"}}]
                    }
                    yield "data: " + json.dumps(data) + "\n\n"
                    await asyncio.Future()
                finally:
                    wire_closed.set()

            return StreamingResponse(chunks(), media_type="text/event-stream")

        repository = postgres_contract_repository(pg_clean)
        created_run(repository, "socket-disconnect-run")
        async with serve(
            Starlette(routes=[Route("/{path:path}", provider, methods=["POST"])])
        ) as provider_url:
            sdk = genai.Client(
                api_key="loopback-only",
                http_options=types.HttpOptions(
                    base_url=provider_url,
                    api_version="v1beta",
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
            adapter = GeminiNativeTextAuthorClient(config=gemini_native_config(), client=sdk)

            class Text:
                async def stream(self, job):
                    async with aclosing(adapter.stream_text(gemini_text_request())) as stream:
                        async for event in stream:
                            if isinstance(event, TextAuthorDelta):
                                yield event.text

                stream_opening = stream

            service, calls, capacity = inline_service_for(repository, Text())

            async def chat(request: Request):
                session = (
                    await service.open_opening("socket-disconnect-run", "m")
                    if opening
                    else await service.open("socket-disconnect-run", "m", "hello")
                )
                return InlineStreamingResponse(
                    session,
                    inline_generation_stream(request=request, session=session),
                    media_type="text/event-stream",
                )

            try:
                async with serve(
                    Starlette(routes=[Route("/stream", chat, methods=["POST"])])
                ) as chat_url:
                    async with httpx.AsyncClient(timeout=6) as client:
                        async with client.stream("POST", chat_url + "/stream") as response:
                            assert response.status_code == 200
                            async for line in response.aiter_lines():
                                if line == "event: draft_delta":
                                    break
                        disconnected_at = time.monotonic()
                    async with asyncio.timeout(5):
                        await wire_closed.wait()
                        while capacity.active:
                            await asyncio.sleep(0.01)
                    assert time.monotonic() - disconnected_at <= 5
                    assert calls_on_wire == 1
                    assert budget.snapshot()["inFlight"] == 0
                    job = repository.generation_job_for_message("socket-disconnect-run", "m")
                    assert job.status is GenerationStatus.FAILED
                    assert job.last_error_code == "CLIENT_DISCONNECTED"
                    assert (
                        repository.generation_terminal_event(job.job_id, claim_attempt=1).event_type
                        == "failed"
                    )
                    records = [
                        json.loads(r.message) for r in caplog.records if r.message.startswith("{")
                    ]
                    started = [r for r in records if r.get("event") == "provider.call_started"]
                    finished = [r for r in records if r.get("event") == "provider.call_finished"]
                    assert len(started) == len(finished) == 1
                    for record in [*started, *finished]:
                        assert record["runId"] == job.run_id
                        assert record["jobId"] == job.job_id
                        assert record["attempt"] == 1
                    assert (
                        finished[0]["providerStartedAtMonotonicMs"]
                        == started[0]["providerStartedAtMonotonicMs"]
                    )
                    assert (
                        started[0]["providerStartedAtMonotonicMs"]
                        <= finished[0]["providerCompletedAtMonotonicMs"]
                    )
            finally:
                await service.aclose()
                await calls.close()
                await sdk.aio.aclose()
                sdk.close()

    caplog.set_level(logging.INFO)
    asyncio.run(scenario())
