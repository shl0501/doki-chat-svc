from __future__ import annotations

import argparse
import asyncio
import signal
import sys

import sqlalchemy as sa
from alembic.util.exc import CommandError

from relationship_quest_chat.adapters.outbound.api_svc import HttpTerminalDeliveryClient
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresTerminalDeliveryRepository,
)
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.operations.logging_setup import configure_logging
from relationship_quest_chat.operations.worker_check import check_worker_dependencies
from relationship_quest_chat.terminal_delivery_worker.loop import TerminalDeliveryWorker


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    # 핸들러가 없으면 INFO ops 이벤트가 lastResort(WARNING 미만 버림)에 걸려 유실된다.
    configure_logging()
    settings = RuntimeSettings.from_env()
    settings.validate_terminal_delivery()
    if args.check:
        return _check(settings)
    return asyncio.run(_run(args, settings))


def _check(settings: RuntimeSettings) -> int:
    engine: sa.Engine | None = None
    try:
        engine = build_postgres_engine(settings, role="runtime")
        # 이 워커는 outbox를 api-svc로 밀 뿐 프로바이더를 호출하지 않는다
        # (validate_terminal_delivery와 같은 경계) — 자격 유무로 배포를 막지 않는다.
        check_worker_dependencies(engine, require_provider_credentials=False)
        return 0
    except (CommandError, RuntimeError, sa.exc.SQLAlchemyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        if engine is not None:
            engine.dispose()


async def _run(args, settings: RuntimeSettings) -> int:
    if not settings.api_svc_base_url:
        raise SettingsError("RQC_API_SVC_BASE_URL is required to run terminal-delivery-worker")
    engine = build_postgres_engine(settings, role="runtime")
    repo = PostgresTerminalDeliveryRepository(engine)
    worker = TerminalDeliveryWorker(
        repo,
        client=HttpTerminalDeliveryClient(
            base_url=settings.api_svc_base_url,
            internal_token=settings.api_svc_internal_token or settings.internal_auth_token,
            timeout_seconds=settings.api_svc_timeout_seconds,
        ),
        lease_seconds=settings.worker_lease_seconds,
        max_in_flight=settings.terminal_delivery_max_in_flight,
        backoff_base_seconds=settings.worker_backoff_base_seconds,
        max_backoff_seconds=settings.terminal_delivery_max_backoff_seconds,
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
