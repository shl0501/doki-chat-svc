"""Capture real API producer rows; run from the API repo with its .venv Python.

.venv/bin/python /absolute/chat/tests/capacity/fixtures/generate_binding_rows.py
No load, listeners or databases. stdout is binding_producer_rows.json.
"""
import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from app.services.chat_stream.capacity import StreamCapacity
from app.services.common import command_stages as stages


async def capture():
    cases = {}
    for name, reasons in (
        ("partial", {"session_due": 40, "session_http": 20}),
        ("excess", {"session_due": 80, "session_http": 60}),
        ("empty", {}),
    ):
        stages.reset()
        stages.bind(request_id=name, call_id=41)
        capacity = StreamCapacity(1)
        with patch("time.monotonic_ns", return_value=0):
            lease = await capacity.acquire_request()
        with patch("time.monotonic_ns", return_value=10_000_000):
            await lease.enter_binding_wait()
        for reason, ms in reasons.items():
            stages.add_binding_wait(reason, ms * 1_000_000)
        with patch("time.monotonic_ns", return_value=110_000_000):
            await lease.aclose()
        cases[name] = stages.drain()
    stages.reset()
    return cases


if __name__ == "__main__":
    print(json.dumps(asyncio.run(capture()), indent=2))

