"""Executable entry point for the asynchronous generation-job worker."""

from __future__ import annotations

import argparse
import asyncio
import signal
from concurrent.futures import ThreadPoolExecutor

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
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
from relationship_quest_chat.config import RuntimeSettings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="relationship-quest-generation-worker")
    parser.add_argument("--once", action="store_true", help="drain one claimed batch and exit")
    parser.add_argument("--poll-seconds", type=float, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    settings = RuntimeSettings.from_env()
    settings.validate_generation()
    loop = asyncio.new_event_loop()
    executor = ThreadPoolExecutor(max_workers=settings.generation_max_in_flight + 8)
    loop.set_default_executor(executor)
    try:
        return loop.run_until_complete(_async_main(args, settings))
    finally:
        executor.shutdown(wait=True)
        loop.close()


async def _async_main(args: argparse.Namespace, settings: RuntimeSettings) -> int:
    engine = build_postgres_engine(settings, role="runtime")
    content_source = PostgresContentSource(engine)
    repository = PostgresChapterRunRepository(engine, content_source=content_source)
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
