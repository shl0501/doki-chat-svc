"""Alembic environment for the chat-svc migration role.

offline(`--sql`) 모드는 지원하지 않는다: 마이그레이션이 SQLAlchemy `metadata`의
`create_all`이라 실제 연결 없이는 DDL을 낼 수 없다.
"""

from __future__ import annotations

from alembic import context

from relationship_quest_chat.adapters.storage.postgres.admin_schema import admin_metadata
from relationship_quest_chat.adapters.storage.postgres.content_schema import content_metadata
from relationship_quest_chat.adapters.storage.postgres.engine import build_postgres_engine
from relationship_quest_chat.adapters.storage.postgres.schema import metadata
from relationship_quest_chat.config import RuntimeSettings

# 두 MetaData를 모두 넘긴다(§11.2-1). 콘텐츠 metadata를 빼면 이후 누군가
# `alembic revision --autogenerate`를 돌릴 때 콘텐츠 테이블 DROP이 리비전에 찍힌다.
# 0001의 `create_all`은 여전히 chat metadata만 물질화한다 — 이 목록은 autogenerate 비교
# 대상일 뿐 마이그레이션 실행에 관여하지 않는다.
target_metadata = [metadata, content_metadata, admin_metadata]


def run_migrations_online() -> None:
    settings = RuntimeSettings.from_env()
    settings.validate_job("migration")
    connectable = build_postgres_engine(settings, role="migration")
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported; run against a live database")

run_migrations_online()
