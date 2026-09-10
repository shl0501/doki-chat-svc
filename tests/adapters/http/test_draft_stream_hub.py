from __future__ import annotations

import asyncio
import json
import logging

import pytest

from relationship_quest_chat.adapters.http.draft_stream import (
    DraftStreamGap,
    DraftStreamUnavailable,
    DraftSubscriberHub,
)
from relationship_quest_chat.domain.draft_stream import DraftDelta


def _operational_payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "relationship_quest_chat.adapters.http.draft_stream"
        and record.message.startswith("{")
    ]


def _delta(*, run_id: str = "run_1", job_id: str = "gen_1", seq: int = 0) -> DraftDelta:
    return DraftDelta(
        generation_job_id=job_id,
        run_id=run_id,
        turn_no=1,
        draft_id="draft_a",
        seq=seq,
        text=f"delta-{seq}",
        published_at_unix_ms=1_000 + seq,
    )


class ControlledListener:
    def __init__(self) -> None:
        self.runs = 0
        self.events: asyncio.Queue[object] = asyncio.Queue()

    async def run(self, on_event, on_availability, stop) -> None:
        self.runs += 1
        on_availability(True)
        while not stop.is_set():
            item = await self.events.get()
            if item == "disconnect":
                on_availability(False)
                continue
            if item == "reconnect":
                on_availability(True)
                continue
            await on_event(item)


def test_hub_uses_one_listener_and_routes_only_the_matching_run() -> None:
    async def scenario() -> None:
        listener = ControlledListener()
        hub = DraftSubscriberHub(listener)
        await hub.start()
        await hub.start()
        first = hub.subscribe("run_1")
        second = hub.subscribe("run_2")
        await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=0))

        assert await asyncio.wait_for(first.get(), timeout=1) == _delta(
            run_id="run_1", job_id="gen_1", seq=0
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(second.get(), timeout=0.01)
        assert listener.runs == 1
        first.close()
        second.close()
        await hub.stop()

    asyncio.run(scenario())


def test_queue_overflow_switches_only_that_subscription_to_stream_gap(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)

    async def scenario() -> None:
        listener = ControlledListener()
        hub = DraftSubscriberHub(listener, queue_size=2)
        await hub.start()
        subscription = hub.subscribe("run_1")
        other = hub.subscribe("run_2")
        for seq in range(3):
            await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=seq))
        item = await asyncio.wait_for(subscription.get(), timeout=1)
        assert isinstance(item, DraftStreamGap)
        assert item.discarded_draft_id == "draft_a"
        await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=3))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(subscription.get(), timeout=0.01)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(other.get(), timeout=0.01)
        other.close()
        await hub.stop()

    asyncio.run(scenario())
    assert _operational_payloads(caplog) == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "generation.draft.stream_gap",
            "role": "api",
            "runId": "run_1",
            "reasonCode": "QUEUE_OVERFLOW",
        }
    ]


def test_listener_disconnect_marks_existing_subscriptions_gapped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)

    async def scenario() -> None:
        listener = ControlledListener()
        hub = DraftSubscriberHub(listener)
        await hub.start()
        subscription = hub.subscribe("run_1")
        await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=0))
        assert isinstance(await asyncio.wait_for(subscription.get(), timeout=1), DraftDelta)
        await listener.events.put("disconnect")
        assert isinstance(await asyncio.wait_for(subscription.get(), timeout=1), DraftStreamGap)
        assert hub.ready is False
        await listener.events.put("disconnect")
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(subscription.get(), timeout=0.01)
        subscription.close()
        await hub.stop()

    asyncio.run(scenario())
    assert _operational_payloads(caplog) == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "generation.draft.stream_gap",
            "role": "api",
            "runId": "run_1",
            "reasonCode": "LISTENER_DISCONNECTED",
        }
    ]


def test_hub_without_listener_stays_unavailable() -> None:
    hub = DraftSubscriberHub(None)

    assert hub.ready is False
    with pytest.raises(DraftStreamUnavailable):
        hub.subscribe("run_1")


def test_reconnected_listener_does_not_reopen_gapped_subscription() -> None:
    async def scenario() -> None:
        listener = ControlledListener()
        hub = DraftSubscriberHub(listener)
        await hub.start()
        subscription = hub.subscribe("run_1")
        await listener.events.put("disconnect")
        assert isinstance(await asyncio.wait_for(subscription.get(), timeout=1), DraftStreamGap)
        await listener.events.put("reconnect")
        await listener.events.put(_delta(run_id="run_1", job_id="gen_1", seq=1))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(subscription.get(), timeout=0.01)
        subscription.close()
        await hub.stop()

    asyncio.run(scenario())
