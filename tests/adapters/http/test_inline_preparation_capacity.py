"""Inline preparation has finite queues and retains executing work through cancellation."""

import asyncio
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.http.bounded_calls import (
    BoundedCallCapacityExceeded,
    BoundedCallRunner,
)
from relationship_quest_chat.adapters.http.http_errors import register_exception_handlers
from relationship_quest_chat.config import RuntimeSettings, SettingsError


def test_inline_preparation_wait_settings_default_to_unbounded_and_accept_overrides():
    defaults = RuntimeSettings.from_env({})
    assert defaults.inline_db_max_waiters is None
    assert defaults.inline_db_wait_timeout_seconds is None
    configured = RuntimeSettings.from_env({
        "RQC_INLINE_DB_MAX_WAITERS": "0",
        "RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS": "0.05",
    })
    assert configured.inline_db_max_waiters == 0
    assert configured.inline_db_wait_timeout_seconds == 0.05


@pytest.mark.parametrize("setting,value", [
    ("RQC_INLINE_DB_MAX_WAITERS", "-1"),
    ("RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS", "0"),
    ("RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS", "inf"),
    ("RQC_INLINE_DB_WAIT_TIMEOUT_SECONDS", "nan"),
])
def test_inline_preparation_rejects_invalid_limits(setting, value):
    with pytest.raises(SettingsError):
        RuntimeSettings.from_env({setting: value})


def test_inline_preparation_capacity_uses_existing_retryable_envelope():
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/prepare")
    async def prepare():
        raise BoundedCallCapacityExceeded("bounded call queue is full")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/prepare")
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "1"
    assert response.json()["detail"]["error"]["code"] == "GENERATION_CAPACITY_EXCEEDED"
    assert response.json()["detail"]["error"]["retryable"] is True


def test_inline_preparation_queue_timeout_cancel_and_running_retention():
    async def scenario():
        runner = BoundedCallRunner(1, max_waiters=2, wait_timeout=0.05)
        release = threading.Event()
        invoked = []

        def operation():
            invoked.append(True)
            assert release.wait(2)

        running = asyncio.create_task(runner.run(operation))
        waiters = []
        try:
            while runner.running != 1:
                await asyncio.sleep(0)
            waiters = [asyncio.create_task(runner.run(operation)) for _ in range(2)]
            while runner.waiting != 2:
                await asyncio.sleep(0)
            with pytest.raises(BoundedCallCapacityExceeded, match="queue is full"):
                await runner.run(operation)
            waiters[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiters[0]
            assert runner.waiting == 1
            with pytest.raises(BoundedCallCapacityExceeded, match="wait expired"):
                await waiters[1]
            assert runner.waiting == 0
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running
            assert runner.running == runner.retained_futures == 1
            assert len(invoked) == 1
        finally:
            release.set()
            await asyncio.gather(running, *waiters, return_exceptions=True)
            await runner.close()
        assert runner.running == runner.retained_futures == runner.waiting == 0

    asyncio.run(asyncio.wait_for(scenario(), timeout=3))
