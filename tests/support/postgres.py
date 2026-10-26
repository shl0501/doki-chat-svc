"""Disposable PostgreSQL identity checks and table cleanup shared by pg fixtures.

`tests/conftest.py` only declares fixtures; every reusable piece lives here so tests
and tooling never import `tests.conftest`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping

import pytest

from scripts.db_ops.postgres_database import (
    PostgresAdminError,
    PostgresEndpoint,
    require_same_server,
)
from tests.support.paths import REPO_ROOT

DISPOSABLE_DATABASE = re.compile(r"rqc_test_[a-z0-9]+")
GATE_DATABASE_VARIABLE = "RQC_PG_TEST_DATABASE"
CHILD_DATABASE_URL_VARIABLES = (
    "RQC_DATABASE_URL",
    "RQC_MIGRATION_DATABASE_URL",
    "RQC_CONTENT_DATABASE_URL",
    "RQC_ADMIN_DATABASE_URL",
)
RETIRED_AXIS_DEFAULTS = (
    ("familiarity", 10),
    ("trust", 10),
    ("comfort", 10),
    ("attraction", 5),
)


class PostgresTestConfigurationError(pytest.UsageError):
    """A reachable PostgreSQL target was not proven to be gate-owned and disposable."""


def validated_postgres_endpoint(raw: str, *, variable: str) -> PostgresEndpoint:
    try:
        return PostgresEndpoint.parse(raw)
    except PostgresAdminError:
        raise PostgresTestConfigurationError(
            f"refusing destructive PostgreSQL tests: {variable} must be a valid "
            "PostgreSQL database URL"
        ) from None


def read_current_database_read_only(engine) -> str:
    with engine.connect() as connection:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        return connection.exec_driver_sql("SELECT current_database()").scalar_one()


def require_disposable_postgres_identity(
    database: str,
    environ: Mapping[str, str],
    *,
    runtime: PostgresEndpoint | None = None,
) -> str:
    expected = environ.get(GATE_DATABASE_VARIABLE)
    if (
        not isinstance(database, str)
        or DISPOSABLE_DATABASE.fullmatch(database) is None
        or expected != database
    ):
        raise PostgresTestConfigurationError(
            "refusing destructive PostgreSQL tests: current_database() must be the exact "
            "gate-created rqc_test_* database"
        )

    runtime = runtime or validated_postgres_endpoint(
        environ.get("RQC_DATABASE_URL", ""),
        variable="RQC_DATABASE_URL",
    )

    for variable in CHILD_DATABASE_URL_VARIABLES:
        endpoint = (
            runtime
            if variable == "RQC_DATABASE_URL"
            else validated_postgres_endpoint(environ.get(variable, ""), variable=variable)
        )
        if endpoint.database != database:
            raise PostgresTestConfigurationError(
                f"refusing destructive PostgreSQL tests: {variable} does not target the "
                "verified gate database"
            )
        try:
            require_same_server(runtime, endpoint)
        except PostgresAdminError:
            raise PostgresTestConfigurationError(
                f"refusing destructive PostgreSQL tests: {variable} does not target the "
                "verified runtime PostgreSQL server"
            ) from None
    return database


def verify_disposable_postgres_database(engine, environ: Mapping[str, str]) -> str:
    """Read the live identity without writes and bind every child DSN to that identity."""

    database = read_current_database_read_only(engine)
    return require_disposable_postgres_identity(database, environ)


def seed_retired_axis_defaults(engine) -> None:
    """Make current run creation work against a pre-0024 schema.

    Those columns were ``NOT NULL`` without server defaults. The retired writer
    supplied the values directly, while the current writer no longer knows about
    them, so migration-window tests temporarily restore the old values here.
    """

    import sqlalchemy as sa

    with engine.begin() as connection:
        for name, default in RETIRED_AXIS_DEFAULTS:
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.chapter_run_aggregate "
                    f"ALTER COLUMN {name} SET DEFAULT {default}"
                )
            )


def bridge_locale_axis(engine) -> Callable[[], None]:
    """Make current content writes work against a pre-0025 window.

    migration 0025 이후 현행 writer는 콘텐츠 발행과 run 생성에 항상 locale을
    쓴다. 마이그레이션 윈도우 시험은 DB를 pre-0025 리비전으로 옮겨두고 데이터를
    심으므로, 여기서 그 리비전의 DDL만 임시로 올린다. 반환 함수를 호출하면
    구조를 되돌려 뒤따르는 command.upgrade(config, "head")가 0025를 다시
    적용할 수 있게 한다. DDL은 migration 0025·0026과 한 쌍으로 유지한다 —
    캐릭터 membership의 locale 축(0026)도 같은 윈도우에서 필요하다.
    0025가 이미 적용된 스키마에서 호출하면 아무 것도 하지 않는다 — 이 경우
    undo는 진짜 0025 컬럼을 지우면 안 되므로 no-op이다.
    """

    import sqlalchemy as sa

    _LOCALE_GRAMMAR = "locale ~ '^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$'"
    _MEMBERSHIP_LOCAL = (
        "release_id, character_uid, chapter_uid, "
        "chapter_version_id, generation_profile_version_id"
    )
    _CHARACTER_MEMBERSHIP = "release_id, character_uid, locale, character_version_id"
    with engine.begin() as connection:
        already_applied = (
            connection.execute(
                sa.text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema='content' AND table_name='release_chapters' "
                    "AND column_name='locale'"
                )
            ).first()
            is not None
        )
    if already_applied:

        def undo() -> None:
            return None

        return undo
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_chapters "
                "ADD COLUMN locale TEXT NOT NULL DEFAULT 'ko'"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_chapters "
                "ADD CONSTRAINT ck_content_release_chapters_locale "
                f"CHECK ({_LOCALE_GRAMMAR})"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_chapters "
                "DROP CONSTRAINT pk_content_release_chapters"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_chapters "
                "ADD CONSTRAINT pk_content_release_chapters "
                "PRIMARY KEY (release_id, character_uid, chapter_uid, locale)"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_chapters "
                "ADD CONSTRAINT uq_release_chapters_locale_snapshot UNIQUE ("
                "release_id, character_uid, chapter_uid, locale, "
                "chapter_version_id, generation_profile_version_id)"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.chapter_runs "
                "ADD COLUMN locale TEXT NOT NULL DEFAULT 'ko'"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.chapter_runs "
                "ADD CONSTRAINT ck_chapter_runs_locale "
                f"CHECK ({_LOCALE_GRAMMAR})"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.run_content_snapshots "
                "ADD COLUMN locale TEXT NOT NULL DEFAULT 'ko'"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.run_content_snapshots "
                "DROP CONSTRAINT fk_run_content_snapshots_chapter_membership"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.run_content_snapshots "
                "ADD CONSTRAINT fk_run_content_snapshots_chapter_membership "
                "FOREIGN KEY (release_id, character_uid, chapter_uid, locale, "
                "chapter_version_id, generation_profile_version_id) "
                "REFERENCES content.release_chapters ("
                "release_id, character_uid, chapter_uid, locale, "
                "chapter_version_id, generation_profile_version_id) "
                "ON DELETE RESTRICT"
            )
        )
        # 여기부터 migration 0026 — 캐릭터 membership의 locale 축이다.
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_characters "
                "ADD COLUMN locale TEXT NOT NULL DEFAULT 'ko'"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_characters "
                "ADD CONSTRAINT ck_content_release_characters_locale "
                f"CHECK ({_LOCALE_GRAMMAR})"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.run_content_snapshots "
                "DROP CONSTRAINT fk_run_content_snapshots_character_membership"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_chapters "
                "DROP CONSTRAINT fk_content_release_chapters_release_character"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_characters "
                "DROP CONSTRAINT pk_content_release_characters"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_characters "
                "ADD CONSTRAINT pk_content_release_characters "
                "PRIMARY KEY (release_id, character_uid, locale)"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_characters "
                "ADD CONSTRAINT uq_release_characters_locale_snapshot UNIQUE ("
                f"{_CHARACTER_MEMBERSHIP})"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE content.release_chapters "
                "ADD CONSTRAINT fk_content_release_chapters_release_character "
                "FOREIGN KEY (release_id, character_uid, locale) "
                "REFERENCES content.release_characters "
                "(release_id, character_uid, locale) ON DELETE RESTRICT"
            )
        )
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.run_content_snapshots "
                "ADD CONSTRAINT fk_run_content_snapshots_character_membership "
                f"FOREIGN KEY ({_CHARACTER_MEMBERSHIP}) "
                f"REFERENCES content.release_characters ({_CHARACTER_MEMBERSHIP}) "
                "ON DELETE RESTRICT"
            )
        )

    def undo() -> None:
        """migration 0026·0025의 downgrade와 같은 순서로 브리지 DDL을 되돌린다."""

        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.run_content_snapshots "
                    "DROP CONSTRAINT fk_run_content_snapshots_character_membership"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_chapters "
                    "DROP CONSTRAINT fk_content_release_chapters_release_character"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_characters "
                    "DROP CONSTRAINT uq_release_characters_locale_snapshot"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_characters "
                    "DROP CONSTRAINT pk_content_release_characters"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_characters "
                    "ADD CONSTRAINT pk_content_release_characters "
                    "PRIMARY KEY (release_id, character_uid)"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_chapters "
                    "ADD CONSTRAINT fk_content_release_chapters_release_character "
                    "FOREIGN KEY (release_id, character_uid) "
                    "REFERENCES content.release_characters "
                    "(release_id, character_uid) ON DELETE RESTRICT"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.run_content_snapshots "
                    "ADD CONSTRAINT fk_run_content_snapshots_character_membership "
                    "FOREIGN KEY (release_id, character_uid, character_version_id) "
                    "REFERENCES content.release_characters "
                    "(release_id, character_uid, character_version_id) "
                    "ON DELETE RESTRICT"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_characters "
                    "DROP CONSTRAINT ck_content_release_characters_locale"
                )
            )
            connection.execute(
                sa.text("ALTER TABLE content.release_characters DROP COLUMN locale")
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.run_content_snapshots "
                    "DROP CONSTRAINT fk_run_content_snapshots_chapter_membership"
                )
            )
            connection.execute(
                sa.text("ALTER TABLE runtime.run_content_snapshots DROP COLUMN locale")
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.run_content_snapshots "
                    "ADD CONSTRAINT fk_run_content_snapshots_chapter_membership "
                    f"FOREIGN KEY ({_MEMBERSHIP_LOCAL}) "
                    "REFERENCES content.release_chapters (" 
                    "release_id, character_uid, chapter_uid, "
                    "chapter_version_id, generation_profile_version_id) "
                    "ON DELETE RESTRICT"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.chapter_runs "
                    "DROP CONSTRAINT ck_chapter_runs_locale"
                )
            )
            connection.execute(
                sa.text("ALTER TABLE runtime.chapter_runs DROP COLUMN locale")
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_chapters "
                    "DROP CONSTRAINT uq_release_chapters_locale_snapshot"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_chapters "
                    "DROP CONSTRAINT pk_content_release_chapters"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_chapters "
                    "ADD CONSTRAINT pk_content_release_chapters "
                    "PRIMARY KEY (release_id, character_uid, chapter_uid)"
                )
            )
            connection.execute(
                sa.text(
                    "ALTER TABLE content.release_chapters "
                    "DROP CONSTRAINT ck_content_release_chapters_locale"
                )
            )
            connection.execute(
                sa.text("ALTER TABLE content.release_chapters DROP COLUMN locale")
            )

    return undo


def open_disposable_engine():
    """Yield an engine against the gate-owned disposable PostgreSQL, migrated to head.

    Tests using it must carry the ``pg`` marker. Skips when ``RQC_DATABASE_URL``
    is unset or unreachable before an identity is known. A reachable target that
    is not the exact gate-owned ``rqc_test_*`` database fails closed.
    """

    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; start compose postgres to run pg tests")
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    runtime = validated_postgres_endpoint(url, variable="RQC_DATABASE_URL")
    engine = sa.create_engine(runtime.url, future=True)

    unreachable = False
    try:
        database = read_current_database_read_only(engine)
    except Exception:  # noqa: BLE001 - unreachable DB must skip, not error
        engine.dispose()
        unreachable = True
    if unreachable:
        pytest.skip("RQC_DATABASE_URL is set but unreachable")
    try:
        require_disposable_postgres_identity(database, os.environ, runtime=runtime)
    except PostgresTestConfigurationError:
        engine.dispose()
        raise

    @sa.event.listens_for(engine, "checkout")
    def _test_search_path(dbapi_connection, _connection_record, _connection_proxy) -> None:
        # Legacy SQL fixtures can address one table name unqualified while production
        # code remains schema-qualified. During 0001, nonexistent schemas are skipped
        # and objects still land in public until 0005 moves them.
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SET search_path TO runtime, content, public")

    command.upgrade(Config(str(REPO_ROOT / "alembic.ini")), "head")
    yield engine
    engine.dispose()


def truncate_content_tables(engine) -> None:
    """Clear the immutable aggregate store between PostgreSQL tests.

    설계 §5.1의 "UPDATE·DELETE 없음"은 **애플리케이션과 publish 경로의 규약**이며 테스트
    하네스에는 적용되지 않는다(§11.3).
    """

    import sqlalchemy as sa

    with engine.begin() as conn:
        conn.execute(sa.text("TRUNCATE content.content_releases CASCADE"))
        conn.execute(sa.text("TRUNCATE content.chapters, content.characters CASCADE"))
        conn.execute(sa.text("TRUNCATE content.generation_profile_versions CASCADE"))


def truncate_admin_tables(engine) -> None:
    """Mutable Admin test state only; runtime and published content are untouched."""

    import sqlalchemy as sa

    from relationship_quest_chat.adapters.storage.postgres.admin_schema import admin_metadata

    tables = ", ".join(f'"{table.schema}"."{table.name}"' for table in admin_metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(sa.text(f"TRUNCATE {tables} CASCADE"))


def content_clean_scope(engine):
    """Truncate the content store before and after the caller's body (fixture core)."""

    truncate_content_tables(engine)
    yield engine
    truncate_content_tables(engine)


def bridge_generation_text_fingerprint(engine) -> Callable[[], None]:
    """Make current generation-job reads work against a pre-0029 window.

    현행 repository는 `generation_jobs`를 읽을 때 0029의 `user_text_fingerprint`까지 고른다.
    마이그레이션 윈도우 시험은 옛 리비전에서 현행 repository로 결과를 읽으므로 그 컬럼만 임시로
    올린다(DDL은 migration 0029와 한 쌍). 반환 함수는 컬럼을 지워 뒤따르는 upgrade(head)가 0029를
    다시 적용하게 한다. 이미 적용된 스키마에서는 아무 것도 하지 않는다.
    """

    import sqlalchemy as sa

    with engine.begin() as connection:
        already_applied = (
            connection.execute(
                sa.text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema='runtime' AND table_name='generation_jobs' "
                    "AND column_name='user_text_fingerprint'"
                )
            ).first()
            is not None
        )
    if already_applied:

        def noop() -> None:
            return None

        return noop
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "ALTER TABLE runtime.generation_jobs "
                "ADD COLUMN user_text_fingerprint varchar(64)"
            )
        )

    def undo() -> None:
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "ALTER TABLE runtime.generation_jobs "
                    "DROP COLUMN user_text_fingerprint"
                )
            )

    return undo


__all__ = [
    "CHILD_DATABASE_URL_VARIABLES",
    "DISPOSABLE_DATABASE",
    "GATE_DATABASE_VARIABLE",
    "PostgresTestConfigurationError",
    "RETIRED_AXIS_DEFAULTS",
    "content_clean_scope",
    "bridge_generation_text_fingerprint",
    "bridge_locale_axis",
    "open_disposable_engine",
    "read_current_database_read_only",
    "require_disposable_postgres_identity",
    "seed_retired_axis_defaults",
    "truncate_admin_tables",
    "truncate_content_tables",
    "validated_postgres_endpoint",
    "verify_disposable_postgres_database",
]
