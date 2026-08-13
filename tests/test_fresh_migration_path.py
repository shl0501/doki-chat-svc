"""빈 스키마에서 `upgrade head`가 성공하는가 — 0001~0003 갈래 회귀 (설계 §11.2-3).

**공유 `pg_engine`(session scope)을 쓰지 않는다.** 이 검증은 처음부터 마이그레이션을 돌려야
하는데, 공유 엔진에 `downgrade base`를 걸면 같은 세션의 나머지 pg 테스트 74건이 실행 순서에
따라 빈 DB를 보고 깨진다. 그래서 매 테스트가 새 스키마를 만들고 `search_path`를 그 스키마로
고정한 function-scope 연결 위에서 돌린 뒤 스키마째 버린다.

**URL에 `%`를 넣지 마라.** `migrations/env.py:31`의 `config.set_main_option`은 configparser
보간을 타므로 `?options=-csearch_path%3Dfoo`는 `ValueError: invalid interpolation syntax`로
죽는다. `parse_qsl`이 첫 `=`만 분리하므로 `?options=-csearch_path=foo`를 인코딩 없이 그대로
쓴다(실측 확인).
"""

from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.conftest import _REPO_ROOT

pytestmark = pytest.mark.pg

EXPECTED_FRESH_TABLES = {
    "alembic_version",
    "chapter_runs",
    "content_definitions",
    "content_pointers",
}


@pytest.fixture()
def fresh_schema(monkeypatch):
    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; start compose postgres to run pg tests")
    admin = sa.create_engine(url, future=True)
    try:
        with admin.connect():
            pass
    except Exception:  # noqa: BLE001 - unreachable DB must skip, not error
        admin.dispose()
        pytest.skip("RQC_DATABASE_URL is set but unreachable")
    schema = f"fresh_{uuid.uuid4().hex[:8]}"
    with admin.begin() as conn:
        conn.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
    # 이 테스트는 `pg_engine`을 요청하지 않으므로, monkeypatch가 살아 있는 동안 세션 fixture가
    # 이 스코프 URL로 만들어질 일은 없다(다른 테스트의 setup 시점에는 이미 복원돼 있다).
    monkeypatch.setenv("RQC_DATABASE_URL", f"{url}?options=-csearch_path={schema}")
    try:
        yield admin, schema
    finally:
        with admin.begin() as conn:
            conn.execute(sa.text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def _names(admin: sa.Engine, schema: str, query: str, **params: str) -> set[str]:
    with admin.connect() as conn:
        return set(conn.execute(sa.text(query), {"schema": schema, **params}).scalars())


def test_upgrade_head_succeeds_on_an_empty_schema(fresh_schema) -> None:
    admin, schema = fresh_schema

    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    names = _names(
        admin,
        schema,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = :schema",
    )
    assert EXPECTED_FRESH_TABLES <= names


def test_fresh_head_has_the_content_revisions_column(fresh_schema) -> None:
    admin, schema = fresh_schema

    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    columns = _names(
        admin,
        schema,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = :schema AND table_name = 'chapter_runs'",
    )
    assert "content_revisions" in columns


def test_fresh_head_stamps_the_latest_revision(fresh_schema) -> None:
    admin, schema = fresh_schema

    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    with admin.connect() as conn:
        stamped = conn.execute(
            sa.text(f'SELECT version_num FROM "{schema}".alembic_version')
        ).scalar_one()
    assert stamped == "0004_content_integrity_v2"
