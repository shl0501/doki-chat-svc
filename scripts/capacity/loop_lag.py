"""Test-only event loop delay observation for HTTP service lifespans."""

import asyncio
import time

from scripts.capacity.telemetry import MONOTONIC_FIELD, emit_telemetry


class RecordLoopLag:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "lifespan":
            return await self.app(scope, receive, send)
        task = None

        async def sample():
            while True:
                expected = time.monotonic() + 1
                await asyncio.sleep(1)
                observed = time.monotonic()
                emit_telemetry(
                    {
                        "event": "capacity.loop_lag",
                        "lagMs": max(0, observed - expected) * 1000,
                        MONOTONIC_FIELD: observed,
                    }
                )

        async def observe_lifespan(message):
            nonlocal task
            if message["type"] == "lifespan.startup.complete":
                task = asyncio.create_task(sample())
            await send(message)

        try:
            await self.app(scope, receive, observe_lifespan)
        finally:
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
