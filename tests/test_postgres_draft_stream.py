import asyncio
import json
import logging
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import psycopg
import pytest
import sqlalchemy as sa
from psycopg import sql

from relationship_quest_chat.adapters.draft_stream.postgres import (
    PostgresDraftEventListener,
    PostgresDraftEventPublisher,
)
from relationship_quest_chat.adapters.http.draft_stream import DraftSubscriberHub
from relationship_quest_chat.domain.draft_stream import (
    DRAFT_NOTIFY_CHANNEL,
    DraftDelta,
    DraftEvent,
    decode_draft_event,
    encode_draft_event,
)


@dataclass(frozen=True)
class FakeNotify:
    channel: str
    payload: str


class FakeAsyncConnection:
    def __init__(
        self,
        notifications: list[FakeNotify],
        *,
        notify_error: Exception | None = None,
    ) -> None:
        self._notifications = notifications
        self._notify_error = notify_error
        self.executed: list[str] = []
        self.closed = False

    async def execute(self, statement: str) -> None:
        self.executed.append(statement)

    async def notifies(self, *, timeout: float):
        del timeout
        while self._notifications:
            yield self._notifications.pop(0)
        if self._notify_error is not None:
            raise self._notify_error

    async def close(self) -> None:
        self.closed = True


def _delta() -> DraftDelta:
    return DraftDelta(
        generation_job_id="gen_1",
        run_id="run_1",
        turn_no=1,
        draft_id="draft_a",
        seq=0,
        text="안녕",
        published_at_unix_ms=1_000,
    )


def _operational_payloads(caplog: pytest.LogCaptureFixture) -> list[dict[str, object]]:
    return [
        json.loads(record.message)
        for record in caplog.records
        if record.name == "relationship_quest_chat.adapters.draft_stream.postgres"
        and record.message.startswith("{")
    ]


def test_publisher_executes_bound_pg_notify_in_autocommit() -> None:
    connection = MagicMock()
    configured = MagicMock()
    configured.__enter__.return_value = configured
    configured.__exit__.return_value = None
    connection.execution_options.return_value = configured
    checkout = MagicMock()
    checkout.__enter__.return_value = connection
    checkout.__exit__.return_value = None
    engine = MagicMock(spec=sa.Engine)
    engine.connect.return_value = checkout

    PostgresDraftEventPublisher(engine).publish(_delta())

    connection.execution_options.assert_called_once_with(isolation_level="AUTOCOMMIT")
    statement, parameters = configured.execute.call_args.args
    assert str(statement) == "SELECT pg_notify(:channel, :payload)"
    assert parameters["channel"] == "rqc_draft_events_v1"
    assert '"event":"draft_delta"' in parameters["payload"]


def test_async_listener_listens_once_and_decodes_notifications(monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO)

    async def scenario() -> None:
        connection = FakeAsyncConnection(
            [
                FakeNotify("other_channel", encode_draft_event(_delta())),
                FakeNotify(DRAFT_NOTIFY_CHANNEL, encode_draft_event(_delta())),
            ]
        )
        connect = AsyncMock(return_value=connection)
        monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
        listener = PostgresDraftEventListener(
            "postgresql+psycopg://rqc:secret@db/chat",
            connect_timeout_seconds=3,
            reconnect_base_seconds=0.01,
        )
        seen: list[DraftEvent] = []
        availability: list[bool] = []
        stop = asyncio.Event()

        async def on_event(event: DraftEvent) -> None:
            seen.append(event)
            stop.set()

        await listener.run(on_event, availability.append, stop)

        assert seen == [_delta()]
        assert availability[0] is True
        assert connection.executed == ["LISTEN rqc_draft_events_v1"]
        assert connection.closed is True
        assert connect.await_args.kwargs == {
            "autocommit": True,
            "connect_timeout": 3,
            "application_name": "relationship-quest-chat-draft-listener",
        }
        assert connect.await_args.args == ("postgresql://rqc:secret@db/chat",)

    asyncio.run(scenario())
    assert _operational_payloads(caplog) == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "generation.draft.listener_connected",
            "role": "api",
            "recovered": 0,
        }
    ]


def test_async_listener_discards_invalid_payload_without_exposing_it(monkeypatch, caplog) -> None:
    async def scenario() -> None:
        invalid_payload = '{"password":"secret-payload"}'
        connection = FakeAsyncConnection(
            [
                FakeNotify(DRAFT_NOTIFY_CHANNEL, invalid_payload),
                FakeNotify(DRAFT_NOTIFY_CHANNEL, encode_draft_event(_delta())),
            ]
        )
        monkeypatch.setattr(psycopg.AsyncConnection, "connect", AsyncMock(return_value=connection))
        listener = PostgresDraftEventListener(
            "postgresql+psycopg://rqc:secret@db/chat",
            reconnect_base_seconds=0.01,
        )
        seen: list[DraftEvent] = []
        stop = asyncio.Event()

        async def on_event(event: DraftEvent) -> None:
            seen.append(event)
            stop.set()

        await listener.run(on_event, lambda _available: None, stop)

        assert seen == [_delta()]
        assert invalid_payload not in caplog.text
        assert "secret@db" not in caplog.text

    asyncio.run(scenario())


def test_async_listener_reconnects_after_failure_with_availability_transitions(
    monkeypatch, caplog
) -> None:
    caplog.set_level(logging.INFO)

    async def scenario() -> None:
        first_connection = FakeAsyncConnection(
            [], notify_error=OSError("private notification connection detail")
        )
        second_connection = FakeAsyncConnection(
            [FakeNotify(DRAFT_NOTIFY_CHANNEL, encode_draft_event(_delta()))]
        )
        connect = AsyncMock(side_effect=[first_connection, second_connection])
        monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
        listener = PostgresDraftEventListener(
            "postgresql+psycopg://rqc:secret@db/chat",
            connect_timeout_seconds=3,
            reconnect_base_seconds=0.01,
        )
        availability: list[bool] = []
        stop = asyncio.Event()

        async def on_event(_event: DraftEvent) -> None:
            stop.set()

        await listener.run(on_event, availability.append, stop)

        assert availability == [True, False, True, False]
        assert connect.await_count == 2
        assert first_connection.closed is True
        assert second_connection.closed is True

    asyncio.run(scenario())
    assert _operational_payloads(caplog) == [
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "generation.draft.listener_connected",
            "role": "api",
            "recovered": 0,
        },
        {
            "schemaVersion": "rqc-ops-event-v1",
            "event": "generation.draft.listener_connected",
            "role": "api",
            "recovered": 1,
        },
    ]


@pytest.mark.pg
def test_postgres_publisher_delivers_without_inserting_a_generation_event(pg_clean) -> None:
    dsn = pg_clean.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as listener:
        listener.execute(sql.SQL("LISTEN {};").format(sql.Identifier("rqc_draft_events_v1")))

        PostgresDraftEventPublisher(pg_clean).publish(_delta())

        received = next(listener.notifies(timeout=2.0, stop_after=1))
    assert decode_draft_event(received.payload) == _delta()


@pytest.mark.pg
def test_postgres_notify_crosses_publisher_listener_and_hub(pg_clean) -> None:
    async def scenario() -> None:
        async def wait_until_ready(timeout: float) -> None:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            while not hub.ready:
                if loop.time() >= deadline:
                    raise TimeoutError("draft listener did not become ready")
                await asyncio.sleep(0.01)

        database_url = pg_clean.url.render_as_string(hide_password=False)
        listener = PostgresDraftEventListener(
            database_url, connect_timeout_seconds=2, reconnect_base_seconds=0.01
        )
        hub = DraftSubscriberHub(listener)
        await hub.start()
        subscription = None
        try:
            await wait_until_ready(timeout=2)
            subscription = hub.subscribe("run_1")

            await asyncio.to_thread(PostgresDraftEventPublisher(pg_clean).publish, _delta())

            assert await asyncio.wait_for(subscription.get(), timeout=2) == _delta()
        finally:
            if subscription is not None:
                subscription.close()
            await hub.stop()

    asyncio.run(scenario())
