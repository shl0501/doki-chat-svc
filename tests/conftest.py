"""pytest fixtures for the PostgreSQL lane.

Only fixtures live here. Reusable helpers are in `tests.support.postgres` and
`tests.support.paths` so tests never import `tests.conftest`.
"""

from __future__ import annotations

import pytest

from tests.support.postgres import (
    content_clean_scope,
    open_disposable_engine,
    truncate_admin_tables,
)


@pytest.fixture(scope="session")
def pg_engine():
    """Session-scoped engine against a live PostgreSQL, migrated to head.

    Tests using it must carry the ``pg`` marker. Skips when ``RQC_DATABASE_URL``
    is unset or unreachable before an identity is known. A reachable target that
    is not the exact gate-owned ``rqc_test_*`` database fails closed.
    """

    yield from open_disposable_engine()


@pytest.fixture()
def pg_clean(pg_engine):
    """`pg_engine` with every chat table truncated before and after the test."""

    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.schema import metadata

    tables = ", ".join(f'"{table.schema}"."{table.name}"' for table in metadata.sorted_tables)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))
    yield pg_engine
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture()
def pg_content_clean(pg_engine):
    """`pg_engine` with the content store emptied before *and after* the test body runs.

    `pg_clean`(chat metadata)과 담당이 겹치지 않으므로 함께 요청해도 된다. 세션 스코프
    `pg_engine`을 여러 테스트가 공유하므로, teardown 정리가 없으면 세션의 마지막 pg 테스트가
    남긴 행이 다음 실행(또는 실제 `data/` 트리 publish)까지 그대로 남는다.
    """

    yield from content_clean_scope(pg_engine)


@pytest.fixture()
def pg_admin_clean(pg_engine):
    """`pg_engine` with only Admin control-plane rows cleared around the test."""

    truncate_admin_tables(pg_engine)
    yield pg_engine
    truncate_admin_tables(pg_engine)
