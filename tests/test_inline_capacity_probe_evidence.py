"""The probe must not convert partial connection counts into a capacity PASS."""

from scripts.probe_inline_sse_capacity import summarize


def sample(connections=25, owners=25):
    return dict(
        workload_sse=connections,
        client_accepted_open=connections,
        owner_active=owners,
        rss_peak_bytes=100,
        file_descriptors=30,
        cpu_one_core_percent=10,
        queued_bytes=0,
    )


def final():
    return dict(
        ready_workload=25,
        canonical_workload=25,
        owner_active=0,
        owner_tasks=0,
        capacity_active=0,
        queued_bytes=0,
    )


def test_peak_target_does_not_replace_sustained_actual_connections():
    report = summarize(25, [sample(), sample(24)], [], None, 0.1, final())
    assert report["result"] == "TARGET_NOT_SUSTAINED"
    assert report["peak_sse"] == 25
    assert report["sustained_sse_min"] == 24


def test_shared_generation_owners_cannot_claim_distinct_generation_target():
    assert (
        summarize(25, [sample(25, 1)], [], None, 0.1, final())["result"] == "TARGET_NOT_SUSTAINED"
    )


def test_resource_stop_and_missing_canonical_commit_never_pass():
    assert summarize(25, [sample()], [], "RSS", 0.1, final())["result"] == "RESOURCE_GUARD"
    state = final()
    state["canonical_workload"] = 24
    assert summarize(25, [sample()], [], None, 0.1, state)["result"] == "CANONICAL_FAILURE"


def test_sustained_connections_require_ownership_release():
    state = final()
    state["owner_tasks"] = 1
    assert summarize(25, [sample()], [], None, 0.1, state)["result"] == "OWNER_NOT_RELEASED"
    assert (
        summarize(25, [sample()], [{"ready": True} for _ in range(25)], None, 0.1, final())[
            "result"
        ]
        == "OBSERVED"
    )


def test_terminal_identity_and_order_are_required():
    import pytest

    from scripts.probe_inline_sse_capacity import observe_event

    state = {"accepted": False, "ready": False}
    accepted = dict(runId="load-0", generationJobId="job", turnNo=1, attempt=1)
    with pytest.raises(ValueError):
        observe_event("load-0", state, "output_ready", "2", accepted)
    observe_event("load-0", state, "accepted", "1", accepted)
    with pytest.raises(ValueError):
        observe_event("load-0", state, "output_ready", "2", dict(accepted, generationJobId="other"))
    observe_event("load-0", state, "output_ready", "2", accepted)
    assert state["ready"]
    with pytest.raises(ValueError):
        observe_event("load-0", state, "output_ready", "3", accepted)


def test_existing_output_is_preserved(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import pytest

    from scripts.probe_inline_sse_capacity import matrix

    report = tmp_path / "matrix.json"
    report.write_text("original")
    with pytest.raises(FileExistsError):
        asyncio.run(matrix(SimpleNamespace(output=tmp_path), {}))
    assert report.read_text() == "original"


def test_all_owned_clients_including_normal_probe_are_cancelled():
    import asyncio

    from scripts.probe_inline_sse_capacity import cancel_clients

    async def scenario():
        closed = []

        async def waiting(name):
            try:
                await asyncio.Event().wait()
            finally:
                closed.append(name)

        tasks = [asyncio.create_task(waiting(name)) for name in ("load", "probe")]
        await asyncio.sleep(0)
        await cancel_clients(tasks)
        assert sorted(closed) == ["load", "probe"]

    asyncio.run(scenario())


def test_http_chunk_boundaries_and_data_text_cannot_forge_events():
    import asyncio
    import json

    from scripts.probe_inline_sse_capacity import client

    async def scenario():
        async def handler(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
                b"Content-Type: text/event-stream\r\n\r\n"
            )
            payload = dict(runId="load-0", generationJobId="job", turnNo=1, attempt=1)
            wire = ""
            for event_id, event in enumerate(("accepted", "output_ready"), 1):
                wire += f"id: {event_id}\nevent: {event}\ndata: {json.dumps(payload)}\n\n"
            for byte in wire.encode():
                writer.write(b"1\r\n" + bytes([byte]) + b"\r\n")
            writer.write(b"0\r\n\r\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        async with server:
            state = dict(open=False, accepted=False, ready=False, bytes=0)
            await client(server.sockets[0].getsockname()[1], "load-0", state)
        assert state["ready"] and state["event_count"] == 2
        assert not state.get("error")

    asyncio.run(scenario())
