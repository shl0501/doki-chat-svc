from scripts.capacity.driver import classify_stream, decode_frame


def test_standalone_driver_rejects_nonlocal_runtime_before_http(tmp_path):
    import json
    from pathlib import Path

    import pytest

    from scripts.capacity.driver import load_driver_runtime

    path = tmp_path / "runtime.json"
    path.write_text(
        json.dumps(
            {
                "API_URL": "https://example.com:443",
                "CHAT_URL": "http://127.0.0.1:1001",
                "FAKE_URL": "http://127.0.0.1:1002",
                "RQC_DATABASE_URL": "postgresql://fixture@127.0.0.1:1003/chat",
                "API_DATABASE_URL": "postgresql+asyncpg://fixture@127.0.0.1:1003/api",
                "INTERNAL_TOKEN": "synthetic",
                "SOURCE_CHAT": str(Path(__file__).resolve().parents[2]),
            }
        )
    )
    path.chmod(0o600)
    with pytest.raises(ValueError, match="loopback"):
        load_driver_runtime(path)


def test_http_200_without_committed_terminal_is_failure():
    assert classify_stream(200, [{"event": "accepted", "data": {}}]) == (False, "MISSING_TERMINAL")


def test_http_200_failed_sse_is_failure_even_with_ready():
    assert classify_stream(
        200,
        [{"event": "output_ready", "data": {}}, {"event": "failed", "data": {"code": "BROKEN"}}],
    ) == (False, "BROKEN")


def test_duplicate_terminal_fails_and_unicode_multiline_decodes():
    assert classify_stream(200, [{"event": "output_ready", "data": {}}] * 2) == (
        False,
        "DUPLICATE_TERMINAL",
    )
    assert decode_frame(["event: output_ready", "id: 9", 'data: {"text":', 'data: "안녕"}']) == {
        "event": "output_ready",
        "id": "9",
        "data": {"text": "안녕"},
    }


def test_empty_or_wrong_identity_success_payload_is_not_a_committed_result():
    assert classify_stream(200, [{"event": "output_ready", "data": {}}]) == (
        False,
        "INVALID_TERMINAL_PAYLOAD",
    )
    good = {
        "generationJobId": "synthetic-job",
        "turnNo": 1,
        "attempt": 1,
        "segments": [{"text": "reply"}],
    }
    assert classify_stream(
        200,
        [
            {"event": "accepted", "data": {"generationJobId": "different-job", "attempt": 1}},
            {"event": "output_ready", "data": good},
        ],
    ) == (False, "TERMINAL_IDENTITY_MISMATCH")
    assert classify_stream(200, [{"event": "output_ready", "data": good}]) == (True, None)


def test_infinite_heartbeat_cannot_extend_total_stream_deadline(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import httpx

    from scripts.capacity.driver import Driver, User
    from scripts.capacity.measure import Measurements

    class Heartbeats(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b'event: accepted\ndata: {"generationJobId":"j","attempt":1}\n\n'
            while True:
                await asyncio.sleep(0.01)
                yield b": heartbeat\n\n"

        async def aclose(self):
            self.closed = True

    wire = Heartbeats()

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, stream=wire, headers={"X-Chat-Turn-Id": "t"})
            ),
            base_url="http://127.0.0.1:12345",
        ) as client:
            measurements = Measurements(tmp_path)
            driver = Driver(client, measurements, SimpleNamespace(stream_deadline=0.05))
            result = await driver.stream(User(1, "synthetic", 1), "/stream", {}, "message", "cmid")
            measurements.close()
            assert result[0] is False
            assert result[2]["code"] == "TimeoutError"
            assert measurements.expected[0]["status"] == "disconnected"
            assert measurements.expected[0]["accepted"] is True
            assert wire.closed

    asyncio.run(exercise())
