"""assessment-worker 엔트리포인트 (스펙 §6.1).

```bash
export RQC_DATABASE_URL=postgresql+psycopg://dokilabs:dokilabs-local@localhost:54329/chat_svc
uv run relationship-quest-assessment-worker          # 폴링 루프 (SIGTERM/SIGINT로 graceful 종료)
uv run relationship-quest-assessment-worker --once   # 실제 잡 한 바퀴 처리
uv run relationship-quest-assessment-worker --check  # DB·schema·content 무변경 점검
```

배선은 API와 같은 자산을 쓴다 — 같은 저장소, 같은 `PipelineFactory`. 다른 것은 HTTP가
없다는 것뿐이다. 잘못된 배선은 조용히 강등하지 않고 종료 코드 2로 죽는다.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

import sqlalchemy as sa
from alembic.util.exc import CommandError

from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.adapters.storage.postgres.engine import (
    build_postgres_engine,
)
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.operations.logging_setup import configure_logging
from relationship_quest_chat.operations.worker_check import (
    check_worker_dependencies as _check_worker_dependencies,
)

LOGGER = logging.getLogger("relationship_quest_chat.assessment_worker")

# 잘못된 배선의 종료 코드. 1(런타임 실패)과 구분해 두면 프로세스 감독자가 "재시작해도
# 소용없는 실패"를 구별할 수 있다.
EXIT_MISCONFIGURED = 2

def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="relationship-quest-assessment-worker",
        description="Drain the assessment outbox (assessment_jobs) for chat runs.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="process a single assessment sweep and exit (mutates jobs)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="check DB, migration head, content and provider configuration without claiming jobs",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    # ops 이벤트 JSON 라인은 무접두 통과, 일반 로그는 기존과 같은 접두 포맷.
    configure_logging()
    engine: sa.Engine | None = None
    try:
        settings = RuntimeSettings.from_env()
        settings.validate_worker()
        # API처럼 하나의 runtime engine을 저장소와 pinned content 재수화에 공유한다.
        engine = build_postgres_engine(settings, role="runtime")
        if args.check:
            try:
                _check_worker_dependencies(engine)
                LOGGER.info("worker dependency check passed")
                return 0
            finally:
                engine.dispose()
                engine = None
        # API 와 같은 설정에서 플래그를 받는다 — 생성자 기본값에 기대면 env 로 끌 수 없다.
        repository = PostgresChapterRunRepository(
            engine,
            run_events_enabled=settings.run_events_enabled,
            session_heads_enabled=settings.session_heads_enabled,
            execution_state_enabled=settings.execution_state_enabled,
        )
        # `EnvRoleClientFactory`가 `.env`/모델 설정의 apiKeyEnv를 읽는다 — 키가 없으면
        # 여기서 안내 메시지와 함께 죽는다(API의 503 PROVIDER_UNCONFIGURED와 같은 원인).
        pipeline_factory = PipelineFactory(EnvRoleClientFactory())
    except (CommandError, RuntimeError, SettingsError, sa.exc.SQLAlchemyError) as exc:
        if engine is not None:
            engine.dispose()
        print(str(exc), file=sys.stderr)
        return EXIT_MISCONFIGURED

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=pipeline_factory,
        config=WorkerConfig.from_settings(settings),
    )
    if args.once:
        processed = worker.run_once()
        LOGGER.info("single sweep processed %d job(s)", processed)
        engine.dispose()
        return 0

    stop = threading.Event()

    def _request_stop(signum: int, _frame: object) -> None:
        # 새 claim만 멈추며 실제 호출이 끝날 때까지 실행 슬롯과 lease 갱신을 유지한다.
        LOGGER.info("received signal %d; draining active assessments", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    try:
        worker.run_forever(stop=stop)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":  # pragma: no cover - 콘솔 스크립트 경로
    raise SystemExit(main())
