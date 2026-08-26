from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import psycopg
import sqlalchemy as sa
from sqlalchemy.engine import make_url

from relationship_quest_chat.domain.draft_stream import (
    DRAFT_NOTIFY_CHANNEL,
    MAX_DRAFT_NOTIFY_PAYLOAD_BYTES,
    DraftEvent,
    decode_draft_event,
    encode_draft_event,
)
from relationship_quest_chat.operations.events import emit_operational_event

LOGGER = logging.getLogger("relationship_quest_chat.adapters.draft_stream.postgres")


class PostgresDraftEventListener:
    def __init__(
        self,
        database_url: str,
        *,
        connect_timeout_seconds: float = 5.0,
        reconnect_base_seconds: float = 0.25,
    ) -> None:
        url = make_url(database_url)
        self._dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
        self._connect_timeout_seconds = connect_timeout_seconds
        self._reconnect_base_seconds = reconnect_base_seconds
        self._connected_once = False

    async def run(
        self,
        on_event: Callable[[DraftEvent], Awaitable[None]],
        on_availability: Callable[[bool], None],
        stop: asyncio.Event,
    ) -> None:
        delay = self._reconnect_base_seconds
        while not stop.is_set():
            connection = None
            try:
                connection = await psycopg.AsyncConnection.connect(
                    self._dsn,
                    autocommit=True,
                    connect_timeout=self._connect_timeout_seconds,
                    application_name="relationship-quest-chat-draft-listener",
                )
                await connection.execute(f"LISTEN {DRAFT_NOTIFY_CHANNEL}")
                emit_operational_event(
                    LOGGER,
                    "generation.draft.listener_connected",
                    role="api",
                    recovered=int(self._connected_once),
                )
                self._connected_once = True
                on_availability(True)
                delay = self._reconnect_base_seconds
                while not stop.is_set():
                    async for notification in connection.notifies(timeout=1.0):
                        if notification.channel != DRAFT_NOTIFY_CHANNEL:
                            continue
                        try:
                            event = decode_draft_event(notification.payload)
                        except ValueError:
                            continue
                        await on_event(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                on_availability(False)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except TimeoutError:
                    delay = min(delay * 2, 5.0)
            finally:
                if connection is not None:
                    await connection.close()
        on_availability(False)


class PostgresDraftEventPublisher:
    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine

    def publish(self, event: DraftEvent) -> None:
        payload = encode_draft_event(event)
        if len(payload.encode("utf-8")) > MAX_DRAFT_NOTIFY_PAYLOAD_BYTES:
            raise ValueError("draft event exceeds PostgreSQL NOTIFY payload limit")
        with self._engine.connect() as checked_out:
            with checked_out.execution_options(isolation_level="AUTOCOMMIT") as connection:
                connection.execute(
                    sa.text("SELECT pg_notify(:channel, :payload)"),
                    {"channel": DRAFT_NOTIFY_CHANNEL, "payload": payload},
                )
