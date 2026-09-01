"""Executable entry point for the asynchronous generation-job worker."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from concurrent.futures import ThreadPoolExecutor

import sqlalchemy as sa
from alembic.util.exc import CommandError

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.draft_stream.postgres import PostgresDraftEventPublisher
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.adapters.outbound.tts import tts_client_for
from relationship_quest_chat.adapters.outbound.vod import vod_client_for
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.safety import DEFAULT_SAFETY_POLICY
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from relationship_quest_chat.chat_generation_worker.loop import GenerationWorker
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.operations.logging_setup import configure_logging
from relationship_quest_chat.operations.worker_check import (
    check_worker_dependencies as _check_worker_dependencies,
)

LOGGER = logging.getLogger("relationship_quest_chat.chat_generation_worker")
EXIT_MISCONFIGURED = 2


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="relationship-quest-generation-worker")
    parser.add_argument("--once", action="store_true", help="drain one claimed batch and exit")
    parser.add_argument(
        "--check",
        action="store_true",
        help="check DB, migration head, content and provider configuration without claiming jobs",
    )
    parser.add_argument("--poll-seconds", type=float, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    # 핸들러가 없으면 INFO ops 이벤트가 lastResort(WARNING 미만 버림)에 걸려
    # 통째로 유실된다 — 워커 heartbeat·generation 이벤트가 실제로 그랬다.
    configure_logging()
    try:
        settings = RuntimeSettings.from_env()
        settings.validate_generation()
    except SettingsError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_MISCONFIGURED
    if args.check:
        return _check(settings)
    loop = asyncio.new_event_loop()
    executor = ThreadPoolExecutor(max_workers=settings.generation_max_in_flight + 8)
    loop.set_default_executor(executor)
    try:
        return loop.run_until_complete(_async_main(args, settings))
    finally:
        executor.shutdown(wait=True)
        loop.close()


def _check(settings: RuntimeSettings) -> int:
    engine: sa.Engine | None = None
    try:
        engine = build_postgres_engine(settings, role="runtime")
        content_source = PostgresContentSource(engine)
        _check_worker_dependencies(engine, content_source=content_source)
        LOGGER.info("worker dependency check passed")
        return 0
    except (CommandError, RuntimeError, SettingsError, sa.exc.SQLAlchemyError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_MISCONFIGURED
    finally:
        if engine is not None:
            engine.dispose()


async def _async_main(args: argparse.Namespace, settings: RuntimeSettings) -> int:
    engine = build_postgres_engine(settings, role="runtime")
    content_source = PostgresContentSource(engine)
    repository = PostgresChapterRunRepository(engine, content_source=content_source)
    draft_publisher = PostgresDraftEventPublisher(engine)
    pipeline_factory = PipelineFactory(
        EnvRoleClientFactory(content_source), content_source=content_source
    )
    poll_seconds = (
        args.poll_seconds if args.poll_seconds is not None else settings.worker_poll_seconds
    )
    worker = GenerationWorker(
        repository,
        text=PipelineTextGenerator(repository, pipeline_factory, content_source),
        tts=tts_client_for(
            base_url=settings.tts_base_url,
            api_token=settings.tts_internal_token or settings.internal_auth_token,
            timeout_seconds=settings.tts_timeout_seconds,
        ),
        tts_dispatch_mode=settings.tts_dispatch_mode,
        text_only_beta=settings.text_only_beta,
        safety_policy=DEFAULT_SAFETY_POLICY,
        draft_publisher=draft_publisher,
        media=vod_client_for(
            base_url=settings.vod_base_url,
            internal_token=settings.vod_internal_token or settings.internal_auth_token,
            timeout_seconds=settings.vod_timeout_seconds,
        ),
        max_in_flight=settings.generation_max_in_flight,
        lease_seconds=settings.worker_lease_seconds,
        max_attempts=settings.worker_max_attempts,
        backoff_base_seconds=settings.worker_backoff_base_seconds,
        poll_seconds=poll_seconds,
        generated_session_opening_enabled=settings.generated_session_opening_enabled,
    )
    if args.once:
        await worker._drain_claimed()
        return 0
    stop = asyncio.Event()
    running = asyncio.get_running_loop()

    def _request_stop() -> None:
        stop.set()

    running.add_signal_handler(signal.SIGTERM, _request_stop)
    running.add_signal_handler(signal.SIGINT, _request_stop)
    await worker.run_forever(stop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
