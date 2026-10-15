"""pytest fixtures for the PostgreSQL lane.

Only fixtures live here. Reusable helpers are in `tests.support.postgres` and
`tests.support.paths` so tests never import `tests.conftest`.
"""

from __future__ import annotations

import os
import uuid

# RQC_ENV has no default, and `adapters/http/app.py` parses settings at import time, so
# the test process must say which world it is in before any test module imports the app.
# Tests that exercise prod/dev set RQC_ENV themselves via monkeypatch.
os.environ.setdefault("RQC_ENV", "local")

# RQC_ENV has no default, and `adapters/http/app.py` parses settings at import time, so
# the test process must say which world it is in before any test module imports the app.
# Tests that exercise prod/dev set RQC_ENV themselves via monkeypatch.
os.environ.setdefault("RQC_ENV", "local")

import pytest
import sqlalchemy as sa

from tests.support.postgres import (
    content_clean_scope,
    open_disposable_engine,
    truncate_admin_tables,
    verify_disposable_postgres_database,
)
from tests.support.run_scenarios import postgres_contract_repository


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


@pytest.fixture()
def fresh_database(monkeypatch):
    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; run the disposable PostgreSQL gate")
    base_url = sa.engine.make_url(url)
    gate = sa.create_engine(base_url, future=True)
    try:
        verify_disposable_postgres_database(gate, os.environ)
    finally:
        gate.dispose()

    database = f"rqc_test_{uuid.uuid4().hex[:12]}"
    admin = sa.create_engine(
        base_url.set(database="postgres"),
        future=True,
        isolation_level="AUTOCOMMIT",
    )
    try:
        with admin.connect() as conn:
            conn.execute(sa.text(f'CREATE DATABASE "{database}"'))
    except Exception:  # noqa: BLE001 - unavailable CREATEDB is skip evidence
        admin.dispose()
        pytest.skip("PostgreSQL gate role cannot create an isolated disposable database")

    target_url = base_url.set(database=database)
    rendered = target_url.render_as_string(hide_password=False)
    monkeypatch.setenv("RQC_DATABASE_URL", rendered)
    monkeypatch.setenv("RQC_MIGRATION_DATABASE_URL", rendered)
    monkeypatch.setenv("RQC_CONTENT_DATABASE_URL", rendered)
    monkeypatch.setenv("RQC_ADMIN_DATABASE_URL", rendered)
    target = sa.create_engine(target_url, future=True)
    try:
        yield target
    finally:
        target.dispose()
        with admin.connect() as conn:
            conn.execute(
                sa.text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :database AND pid <> pg_backend_pid()"
                ),
                {"database": database},
            )
            conn.execute(sa.text(f'DROP DATABASE "{database}"'))
        admin.dispose()


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.pg)])
def repository(request):
    if request.param == "memory":
        from relationship_quest_chat.adapters.storage.in_memory import (
            InMemoryChapterRunRepository,
        )

        return InMemoryChapterRunRepository()
    if request.param == "postgres":
        # `pg_clean`은 매 테스트마다 전 테이블을 TRUNCATE한다 — 아래 테스트들은 전부
        # **빈 저장소**를 전제로 하므로 `pg_engine`이 아니라 이쪽을 써야 한다.
        engine = request.getfixturevalue("pg_clean")
        return postgres_contract_repository(engine)
    raise AssertionError(request.param)
