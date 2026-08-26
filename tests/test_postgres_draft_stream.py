from unittest.mock import MagicMock

import psycopg
import pytest
import sqlalchemy as sa
from psycopg import sql

from relationship_quest_chat.adapters.draft_stream.postgres import (
    PostgresDraftEventPublisher,
)
from relationship_quest_chat.domain.draft_stream import DraftDelta, decode_draft_event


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


@pytest.mark.pg
def test_postgres_publisher_delivers_without_inserting_a_generation_event(pg_clean) -> None:
    dsn = pg_clean.url.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, autocommit=True) as listener:
        listener.execute(sql.SQL("LISTEN {};").format(sql.Identifier("rqc_draft_events_v1")))

        PostgresDraftEventPublisher(pg_clean).publish(_delta())

        received = next(listener.notifies(timeout=2.0, stop_after=1))
    assert decode_draft_event(received.payload) == _delta()
