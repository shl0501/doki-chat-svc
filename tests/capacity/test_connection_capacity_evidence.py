import asyncio

from scripts.capacity.connection_capacity import assess_capacity, run_probe
from scripts.capacity.transport_probe import Target, validate_target


def test_logical_requests_are_not_sse_connections():
    report = assess_capacity(
        1000, {"opened": 0, "peak": 0, "sustained": 0, "errors": 1000, "early_eof": 0}, "none"
    )
    assert report["status"] == "FAIL"
    assert report["validated_capacity"] is None
    assert report["actual_peak_sse"] == 0


def test_unexercised_fault_and_product_gates_never_pass():
    counts = dict(opened=25, peak=25, sustained=25, errors=0, early_eof=0)
    report = assess_capacity(25, counts, "replica-loss")
    assert report["status"] == "NOT_EXERCISED"
    assert report["validated_capacity"] is None
    assert report["fault_status"] == "NOT_EXERCISED"


def test_remote_targets_rejected_without_leaking_url():
    import pytest

    with pytest.raises(ValueError, match="loopback"):
        validate_target(Target("p0", "https://example.com/secret"))


def test_actual_sse_and_wrong_content_type_are_counted_separately():
    async def scenario():
        async def serve(reader, writer):
            request = await reader.readuntil(b"\r\n\r\n")
            if b"/bad " in request:
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{}")
                await writer.drain()
                writer.close()
                return
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n: alive\n\n")
            await writer.drain()
            await reader.read()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            report = await run_probe(
                [
                    Target("p0", f"http://127.0.0.1:{port}/ok"),
                    Target("p1", f"http://127.0.0.1:{port}/bad"),
                ],
                observers=2,
                duration=0.15,
            )
        assert report["counts"]["opened"] == 1
        assert report["counts"]["errors"] == 1
        assert report["counts"]["peak"] == 1
        assert report["assessment"]["status"] == "FAIL"
        assert report["processes"]["p0"]["peak_active_sse"] == 1
        assert report["processes"]["p1"]["peak_active_sse"] == 0

    asyncio.run(scenario())


def test_early_eof_fails_sustained_capacity_and_preserves_open_count():
    async def scenario():
        async def serve(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n: alive\n\n")
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            result = await run_probe(
                [Target("p0", f"http://127.0.0.1:{port}/")], observers=2, duration=0.1
            )
        assert result["counts"]["opened"] == 2
        assert result["counts"]["early_eof"] == 2
        assert result["counts"]["sustained"] == 0
        assert result["assessment"]["status"] == "FAIL"

    asyncio.run(scenario())


def test_cohorts_keep_intentional_disconnects_separate():
    async def scenario():
        async def serve(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n: alive\n\n")
            await writer.drain()
            await reader.read()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            result = await run_probe(
                [Target("p0", f"http://127.0.0.1:{port}/")],
                observers=2,
                duration=0.1,
                mode="disconnect",
                slow_indices={1},
            )
        assert result["cohorts"]["slow"]["intentional_disconnects"] == 1
        assert result["cohorts"]["normal"]["intentional_disconnects"] == 0
        assert result["cohorts"]["normal"]["errors"] == 0

    asyncio.run(scenario())


def test_receive_os_error_is_not_lost_in_task_cleanup(monkeypatch):
    import socket

    async def disconnected_socket(*args):
        sock = socket.socket()
        sock.setblocking(False)
        return sock, 0

    monkeypatch.setattr("scripts.capacity.connection_capacity.connect_sse", disconnected_socket)
    result = asyncio.run(
        run_probe([Target("p0", "http://127.0.0.1:1/")], observers=1, duration=0.01)
    )
    assert result["counts"]["errors"] == 1
    assert result["cohorts"]["normal"]["errors"] == 1


def test_chunked_sse_field_split_between_http_chunks_is_valid():
    from scripts.capacity.transport_probe import connect_sse

    async def scenario():
        headers = (
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n"
        )
        # The SSE field name crosses chunk boundaries; framing is not SSE payload.
        wire = b"2\r\nda\r\nb\r\nta: hello\n\n\r\n0\r\n\r\n"

        async def serve(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(headers + wire)
            await writer.drain()
            await reader.read()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            sock, wire_bytes = await connect_sse(Target("p0", f"http://127.0.0.1:{port}/"))
            sock.close()
        assert wire_bytes == len(headers) + len(b"2\r\nda\r\nb\r\nta: hello\n\n")
        assert wire_bytes > len(headers) + len(b"data: hello\n\n")

    asyncio.run(scenario())


def test_terminal_http_chunk_does_not_complete_unterminated_sse_frame():
    import pytest

    from scripts.capacity.transport_probe import connect_sse

    async def scenario():
        async def serve(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n"
                b"b\r\ndata: hello\r\n0\r\n\r\n"
            )
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            with pytest.raises(ValueError, match="missing_or_oversized_first_sse_frame"):
                await connect_sse(Target("p0", f"http://127.0.0.1:{port}/"))

    asyncio.run(scenario())
