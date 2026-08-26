from __future__ import annotations

import sqlalchemy as sa

from relationship_quest_chat.domain.draft_stream import (
    DRAFT_NOTIFY_CHANNEL,
    MAX_DRAFT_NOTIFY_PAYLOAD_BYTES,
    DraftEvent,
    encode_draft_event,
)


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
