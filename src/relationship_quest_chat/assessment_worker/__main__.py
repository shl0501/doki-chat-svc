"""assessment-worker 엔트리포인트 (스펙 §6.1).

```bash
export RQC_DATABASE_URL=postgresql+psycopg://rqc:rqc-local-only@localhost:54329/rqc
uv run relationship-quest-assessment-worker          # 폴링 루프 (SIGTERM/SIGINT로 graceful 종료)
uv run relationship-quest-assessment-worker --once   # 실제 잡 한 바퀴 처리
uv run relationship-quest-assessment-worker --check  # DB·schema·content 무변경 점검
```

구 콘솔 스크립트 `relationship-quest-chat-worker`는 같은 `main`에 묶인 한 주기 별칭이다.

배선은 API와 같은 자산을 쓴다 — 같은 저장소, 같은 `PipelineFactory`. 다른 것은 HTTP가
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
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.llm.role_clients import EnvRoleClientFactory
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_release_head,
)
from relationship_quest_chat.adapters.storage.postgres.engine import (
    build_postgres_engine,
    check_database,
)
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.assessment_worker.loop import AssessmentWorker, WorkerConfig
from relationship_quest_chat.config import RuntimeSettings, SettingsError
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_model_config,
    resolve_quest_chapter,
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


def _check_worker_dependencies(
    engine: sa.Engine,
    *,
    content_source: PostgresContentSource,
) -> None:
    """Validate worker dependencies without touching the assessment queue."""

    check_database(engine)
    expected_head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    with engine.connect() as connection:
        current = connection.execute(
            sa.text("SELECT version_num FROM alembic_version")
        ).scalar_one()
        release = connection.execute(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        ).scalar_one_or_none()
    if current != expected_head:
        raise RuntimeError(
            f"database migration mismatch: current={current!r}, expected={expected_head!r}"
        )
    if release is None:
        raise RuntimeError("content release head is missing")
    quests = list_quests(content_source)
    if not quests:
        raise RuntimeError("published quest catalog is empty")
    model_revisions: set[str] = set()
    for quest in quests:
        for binding in quest.chapters:
            resolved = resolve_quest_chapter(content_source, quest, binding.chapter_id)
            model_revisions.update(
                (
                    resolved.prompt_bundle.dialogue.model_config_revision,
                    resolved.prompt_bundle.assessment.model_config_revision,
                    resolved.prompt_bundle.final_dialogue.model_config_revision,
                )
            )
    for revision in model_revisions:
        config = resolve_model_config(content_source, revision)
        if not os.getenv(config.api_key_env):
            raise RuntimeError("a provider credential is not configured")


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    engine: sa.Engine | None = None
    try:
        settings = RuntimeSettings.from_env()
        settings.validate_worker()
        # app.py의 _build_default_store()와 같은 모양이다 — content_source 하나를
        # repository와 role client 배선 양쪽에 공유한다(§9.6).
        engine = build_postgres_engine(settings, role="runtime")
        content_source = PostgresContentSource(engine)
        if args.check:
            try:
                _check_worker_dependencies(engine, content_source=content_source)
                LOGGER.info("worker dependency check passed")
                return 0
            finally:
                engine.dispose()
        repository = PostgresChapterRunRepository(engine, content_source=content_source)
        # `EnvRoleClientFactory`가 `.env`/모델 설정의 apiKeyEnv를 읽는다 — 키가 없으면
        # 여기서 안내 메시지와 함께 죽는다(API의 503 PROVIDER_UNCONFIGURED와 같은 원인).
        pipeline_factory = PipelineFactory(
            EnvRoleClientFactory(content_source), content_source=content_source
        )
    except (RuntimeError, SettingsError, sa.exc.SQLAlchemyError) as exc:
        if engine is not None:
            engine.dispose()
        print(str(exc), file=sys.stderr)
        return EXIT_MISCONFIGURED

    worker = AssessmentWorker(
        repository=repository,
        pipeline_factory=pipeline_factory,
        config=WorkerConfig.from_settings(settings),
        content_source=content_source,
    )
    if args.once:
        processed = worker.run_once()
        LOGGER.info("single sweep processed %d job(s)", processed)
        engine.dispose()
        return 0

    stop = threading.Event()

    def _request_stop(signum: int, _frame: object) -> None:
        # 새 claim만 멈춘다. 이미 집은 배치는 `run_forever`가 끝까지 처리하고 나간다.
        LOGGER.info("received signal %d; finishing the current batch", signum)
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
