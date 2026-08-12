"""chat-worker 엔트리포인트 (스펙 §6.1).

```bash
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc
uv run relationship-quest-chat-worker          # 폴링 루프 (SIGTERM/SIGINT로 graceful 종료)
uv run relationship-quest-chat-worker --once   # 한 바퀴만 (스모크·운영 점검)
```

배선은 API와 같은 자산을 쓴다 — 같은 저장소, 같은 `PocPipelineFactory`. 다른 것은 HTTP가
없다는 것뿐이다. 잘못된 배선은 조용히 강등하지 않고 종료 코드 2로 죽는다.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading

import sqlalchemy as sa

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresSplitRunRepository,
)
from relationship_quest_chat.chat_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.poc_api.generation import (
    PocPipelineFactory,
    build_role_clients,
)

LOGGER = logging.getLogger("relationship_quest_chat.chat_worker")

# 잘못된 배선의 종료 코드. 1(런타임 실패)과 구분해 두면 프로세스 감독자가 "재시작해도
# 소용없는 실패"를 구별할 수 있다.
EXIT_MISCONFIGURED = 2

_MISSING_DATABASE_URL = (
    "RQC_DATABASE_URL is required: the assessment outbox lives in PostgreSQL and the "
    "worker has nothing to poll without it.\n"
    "  docker compose up -d postgres\n"
    "  export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc@localhost:54329/rqc"
)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="relationship-quest-chat-worker",
        description="Drain the assessment outbox (assessment_jobs) for chat runs.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="run a single sweep and exit (smoke check / operational probe)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    if not os.environ.get("RQC_DATABASE_URL"):
        print(_MISSING_DATABASE_URL, file=sys.stderr)
        return EXIT_MISCONFIGURED
    try:
        # app.py의 _build_default_store()와 같은 모양이다 — content_source 하나를
        # repository와 role client 배선 양쪽에 공유한다(§9.6).
        engine = sa.create_engine(os.environ["RQC_DATABASE_URL"], future=True)
        content_source = PostgresContentSource(engine)
        repository = PostgresSplitRunRepository(engine, content_source=content_source)
        # `build_role_clients()`가 `.env`/모델 설정의 apiKeyEnv를 읽는다 — 키가 없으면
        # 여기서 안내 메시지와 함께 죽는다(API의 503 PROVIDER_UNCONFIGURED와 같은 원인).
        pipeline_factory = PocPipelineFactory(
            build_role_clients(content_source), content_source=content_source
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_MISCONFIGURED

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=pipeline_factory,
        config=WorkerConfig(),
        content_source=content_source,
    )
    if args.once:
        processed = worker.run_once()
        LOGGER.info("single sweep processed %d job(s)", processed)
        return 0

    stop = threading.Event()

    def _request_stop(signum: int, _frame: object) -> None:
        # 새 claim만 멈춘다. 이미 집은 배치는 `run_forever`가 끝까지 처리하고 나간다.
        LOGGER.info("received signal %d; finishing the current batch", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    worker.run_forever(stop=stop)
    return 0


if __name__ == "__main__":  # pragma: no cover - 콘솔 스크립트 경로
    raise SystemExit(main())
