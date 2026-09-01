from __future__ import annotations

import argparse
import asyncio
import signal
import sys

import sqlalchemy as sa
from alembic.util.exc import CommandError

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.outbound.tts import tts_client_for
from relationship_quest_chat.adapters.outbound.vod import vod_client_for
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.config import RuntimeSettings
from relationship_quest_chat.operations.logging_setup import configure_logging
from relationship_quest_chat.operations.worker_check import check_worker_dependencies
from relationship_quest_chat.presentation_worker.loop import PresentationWorker


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    # 핸들러가 없으면 INFO ops 이벤트가 lastResort(WARNING 미만 버림)에 걸려
    # 통째로 유실된다.
    configure_logging()
    settings = RuntimeSettings.from_env()
    settings.validate_presentation()
    if args.check:
        return _check(settings)
    return asyncio.run(_run(args, settings))


def _check(settings: RuntimeSettings) -> int:
    engine: sa.Engine | None = None
    try:
        engine = build_postgres_engine(settings, role="runtime")
        check_worker_dependencies(engine, content_source=PostgresContentSource(engine))
        return 0
    except (CommandError, RuntimeError, sa.exc.SQLAlchemyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        if engine is not None:
            engine.dispose()


async def _run(args, settings) -> int:
    engine = build_postgres_engine(settings, role="runtime")
    source = PostgresContentSource(engine)
    repo = PostgresChapterRunRepository(engine, content_source=source)
    worker = PresentationWorker(
        repo,
        tts=tts_client_for(
            base_url=settings.tts_base_url,
            api_token=settings.tts_internal_token or settings.internal_auth_token,
            timeout_seconds=settings.tts_timeout_seconds,
        ),
        media=vod_client_for(
            base_url=settings.vod_base_url,
            internal_token=settings.vod_internal_token or settings.internal_auth_token,
            timeout_seconds=settings.vod_timeout_seconds,
        ),
        lease_seconds=settings.worker_lease_seconds,
        max_in_flight=settings.generation_max_in_flight,
        text_only_beta=settings.text_only_beta,
        max_attempts=settings.worker_max_attempts,
        backoff_base_seconds=settings.worker_backoff_base_seconds,
        live_channel_ttl_seconds=settings.presentation_live_channel_ttl_seconds,
        tts_dispatch_mode=settings.tts_dispatch_mode,
    )
    if args.once:
        await worker.run_once()
        return 0
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await worker.run_forever(stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
