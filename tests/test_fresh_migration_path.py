"""Fresh-database regression coverage for the single Alembic baseline."""

from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.conftest import _REPO_ROOT, verify_disposable_postgres_database

pytestmark = pytest.mark.pg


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


def test_upgrade_head_creates_only_the_aggregate_content_shape(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    inspector = sa.inspect(fresh_database)
    assert {
        "characters",
        "chapters",
        "character_versions",
        "chapter_versions",
        "generation_profile_versions",
        "content_releases",
        "release_characters",
        "release_chapters",
        "content_release_head",
    } == set(inspector.get_table_names(schema="content"))
    runtime_tables = set(inspector.get_table_names(schema="runtime"))
    assert "run_content_snapshots" in runtime_tables
    assert {"run_content_pins", "run_generation_pins"}.isdisjoint(runtime_tables)


def test_fresh_head_has_canonical_runtime_identity_and_lineage(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    inspector = sa.inspect(fresh_database)
    playthrough_columns = {
        column["name"]: column
        for column in inspector.get_columns("quest_playthroughs", schema="runtime")
    }
    run_columns = {
        column["name"]: column for column in inspector.get_columns("chapter_runs", schema="runtime")
    }
    assert str(playthrough_columns["character_uid"]["type"]) == "UUID"
    assert playthrough_columns["content_release_id"]["nullable"] is False
    assert str(run_columns["chapter_uid"]["type"]) == "UUID"
    assert run_columns["content_release_id"]["nullable"] is False


def test_fresh_head_installs_release_lookup_and_snapshot_membership_keys(
    fresh_database,
) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    inspector = sa.inspect(fresh_database)
    character_indexes = {
        index["name"]: tuple(index["column_names"])
        for index in inspector.get_indexes("release_characters", schema="content")
    }
    chapter_indexes = {
        index["name"]: tuple(index["column_names"])
        for index in inspector.get_indexes("release_chapters", schema="content")
    }
    character_uniques = {
        constraint["name"]: tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints("release_characters", schema="content")
    }
    chapter_uniques = {
        constraint["name"]: tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints("release_chapters", schema="content")
    }
    snapshot_foreign_keys = {
        key["name"]: {
            "constrained_columns": tuple(key["constrained_columns"]),
            "referred_schema": key["referred_schema"],
            "referred_table": key["referred_table"],
            "referred_columns": tuple(key["referred_columns"]),
        }
        for key in inspector.get_foreign_keys("run_content_snapshots", schema="runtime")
    }

    assert character_indexes["idx_release_characters_page"] == (
        "release_id",
        "display_order",
        "character_uid",
    )
    assert character_uniques["uq_release_characters_snapshot_target"] == (
        "release_id",
        "character_uid",
        "character_version_id",
    )
    assert chapter_indexes["idx_release_chapters_character"] == (
        "release_id",
        "character_uid",
        "number",
        "chapter_uid",
    )
    assert chapter_uniques["uq_release_chapters_snapshot_target"] == (
        "release_id",
        "character_uid",
        "chapter_uid",
        "chapter_version_id",
        "generation_profile_version_id",
    )
    assert snapshot_foreign_keys == {
        "fk_run_content_snapshots_character_membership": {
            "constrained_columns": (
                "release_id",
                "character_uid",
                "character_version_id",
            ),
            "referred_schema": "content",
            "referred_table": "release_characters",
            "referred_columns": (
                "release_id",
                "character_uid",
                "character_version_id",
            ),
        },
        "fk_run_content_snapshots_chapter_membership": {
            "constrained_columns": (
                "release_id",
                "character_uid",
                "chapter_uid",
                "chapter_version_id",
                "generation_profile_version_id",
            ),
            "referred_schema": "content",
            "referred_table": "release_chapters",
            "referred_columns": (
                "release_id",
                "character_uid",
                "chapter_uid",
                "chapter_version_id",
                "generation_profile_version_id",
            ),
        },
        "fk_run_content_snapshots_run_release": {
            "constrained_columns": ("run_id", "release_id"),
            "referred_schema": "runtime",
            "referred_table": "chapter_runs",
            "referred_columns": ("id", "content_release_id"),
        },
    }


def test_snapshot_membership_foreign_keys_reject_mixed_release_versions(
    fresh_database,
) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    character_uid = "11111111-1111-4111-8111-111111111111"
    chapter_uid = "21111111-1111-4111-8111-111111111111"
    with fresh_database.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO content.characters (character_uid) VALUES (:character_uid)"),
            {"character_uid": character_uid},
        )
        conn.execute(
            sa.text(
                "INSERT INTO content.chapters (chapter_uid, character_uid) "
                "VALUES (:chapter_uid, :character_uid)"
            ),
            {"chapter_uid": chapter_uid, "character_uid": character_uid},
        )
        character_version_ids = (
            conn.execute(
                sa.text(
                    "INSERT INTO content.character_versions "
                    "(character_uid, revision, name, tagline, display_order, persona, "
                    "payload_hash) VALUES "
                    "(:character_uid, 'character-v1', 'Character', 'Tagline', 1, "
                    "'{}'::jsonb, repeat('1', 64)), "
                    "(:character_uid, 'character-v2', 'Character', 'Tagline', 2, "
                    "'{}'::jsonb, repeat('2', 64)) RETURNING id"
                ),
                {"character_uid": character_uid},
            )
            .scalars()
            .all()
        )
        chapter_version_ids = (
            conn.execute(
                sa.text(
                    "INSERT INTO content.chapter_versions "
                    "(chapter_uid, revision, source_chapter_revision, number, title, goal, "
                    "turn_limit, entry_stage, kernel_ready, payload, payload_hash) VALUES "
                    "(:chapter_uid, 'chapter-v1', 'source-v1', 1, 'Chapter', 'Goal', 5, "
                    "'ENTRY', true, '{}'::jsonb, repeat('3', 64)), "
                    "(:chapter_uid, 'chapter-v2', 'source-v2', 2, 'Chapter', 'Goal', 5, "
                    "'ENTRY', true, '{}'::jsonb, repeat('4', 64)) RETURNING id"
                ),
                {"chapter_uid": chapter_uid},
            )
            .scalars()
            .all()
        )
        profile_version_ids = (
            conn.execute(
                sa.text(
                    "INSERT INTO content.generation_profile_versions "
                    "(revision, payload, payload_hash) VALUES "
                    "('profile-v1', '{}'::jsonb, repeat('5', 64)), "
                    "('profile-v2', '{}'::jsonb, repeat('6', 64)) RETURNING id"
                )
            )
            .scalars()
            .all()
        )
        conn.execute(
            sa.text(
                "INSERT INTO content.content_releases (id, manifest_hash) VALUES "
                "('release-one', repeat('7', 64)), ('release-two', repeat('8', 64))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO content.release_characters "
                "(release_id, character_uid, character_version_id, display_order) VALUES "
                "('release-one', :character_uid, :character_v1, 1), "
                "('release-two', :character_uid, :character_v2, 2)"
            ),
            {
                "character_uid": character_uid,
                "character_v1": character_version_ids[0],
                "character_v2": character_version_ids[1],
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO content.release_chapters "
                "(release_id, character_uid, chapter_uid, chapter_version_id, "
                "generation_profile_version_id, number) VALUES "
                "('release-one', :character_uid, :chapter_uid, :chapter_v1, :profile_v1, 1), "
                "('release-two', :character_uid, :chapter_uid, :chapter_v2, :profile_v2, 2)"
            ),
            {
                "character_uid": character_uid,
                "chapter_uid": chapter_uid,
                "chapter_v1": chapter_version_ids[0],
                "chapter_v2": chapter_version_ids[1],
                "profile_v1": profile_version_ids[0],
                "profile_v2": profile_version_ids[1],
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_uid, content_release_id) VALUES "
                "('playthrough', 'user', :character_uid, 'release-one')"
            ),
            {"character_uid": character_uid},
        )
        conn.execute(
            sa.text(
                # 소유자는 run 이 직접 든다(0004).
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, user_id, character_uid, content_release_id, "
                "chapter_uid, status, completed_at) VALUES "
                "('run-valid', 'playthrough', 'user', :owner_character_uid, "
                "'release-one', :chapter_uid, 'COMPLETED', now()), "
                "('run-mixed-character', 'playthrough', 'user', :owner_character_uid, "
                "'release-one', :chapter_uid, 'COMPLETED', now()), "
                "('run-mixed-chapter', 'playthrough', 'user', :owner_character_uid, "
                "'release-one', :chapter_uid, 'ACTIVE', NULL)"
            ),
            {"chapter_uid": chapter_uid, "owner_character_uid": character_uid},
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.run_content_snapshots "
                "(run_id, release_id, character_uid, chapter_uid, character_version_id, "
                "chapter_version_id, generation_profile_version_id) VALUES "
                "('run-valid', 'release-one', :character_uid, :chapter_uid, "
                ":character_v1, :chapter_v1, :profile_v1)"
            ),
            {
                "character_uid": character_uid,
                "chapter_uid": chapter_uid,
                "character_v1": character_version_ids[0],
                "chapter_v1": chapter_version_ids[0],
                "profile_v1": profile_version_ids[0],
            },
        )

        with pytest.raises(sa.exc.IntegrityError) as character_error:
            with conn.begin_nested():
                conn.execute(
                    sa.text(
                        "INSERT INTO runtime.run_content_snapshots "
                        "(run_id, release_id, character_uid, chapter_uid, "
                        "character_version_id, chapter_version_id, "
                        "generation_profile_version_id) VALUES "
                        "('run-mixed-character', 'release-one', :character_uid, "
                        ":chapter_uid, :character_v2, :chapter_v1, :profile_v1)"
                    ),
                    {
                        "character_uid": character_uid,
                        "chapter_uid": chapter_uid,
                        "character_v2": character_version_ids[1],
                        "chapter_v1": chapter_version_ids[0],
                        "profile_v1": profile_version_ids[0],
                    },
                )
        assert character_error.value.orig.diag.constraint_name == (
            "fk_run_content_snapshots_character_membership"
        )

        with pytest.raises(sa.exc.IntegrityError) as chapter_error:
            with conn.begin_nested():
                conn.execute(
                    sa.text(
                        "INSERT INTO runtime.run_content_snapshots "
                        "(run_id, release_id, character_uid, chapter_uid, "
                        "character_version_id, chapter_version_id, "
                        "generation_profile_version_id) VALUES "
                        "('run-mixed-chapter', 'release-one', :character_uid, "
                        ":chapter_uid, :character_v1, :chapter_v2, :profile_v2)"
                    ),
                    {
                        "character_uid": character_uid,
                        "chapter_uid": chapter_uid,
                        "character_v1": character_version_ids[0],
                        "chapter_v2": chapter_version_ids[1],
                        "profile_v2": profile_version_ids[1],
                    },
                )
        assert chapter_error.value.orig.diag.constraint_name == (
            "fk_run_content_snapshots_chapter_membership"
        )


def test_fresh_head_stamps_the_current_head_revision(fresh_database) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "head")

    assert (
        ScriptDirectory.from_config(config).get_current_head()
        == "0005_release_playthrough_writes"
    )
    with fresh_database.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert stamped == "0005_release_playthrough_writes"


def test_fresh_head_installs_ordered_terminal_delivery_constraints(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    inspector = sa.inspect(fresh_database)
    indexes = {
        index["name"]: index
        for index in inspector.get_indexes("terminal_delivery_jobs", schema="runtime")
    }
    constraints = {
        constraint["name"]: constraint["sqltext"]
        for constraint in inspector.get_check_constraints(
            "terminal_delivery_jobs", schema="runtime"
        )
    }

    assert indexes["uq_terminal_delivery_running_user"]["unique"] is True
    assert indexes["uq_terminal_delivery_running_user"]["column_names"] == ["user_id"]
    assert indexes["idx_terminal_delivery_unresolved_lane"]["column_names"] == [
        "user_id",
        "created_at",
        "event_id",
    ]
    assert "status = 'RUNNING'" in str(
        indexes["uq_terminal_delivery_running_user"]["dialect_options"]["postgresql_where"]
    )
    status_constraint = constraints["ck_terminal_delivery_jobs_status"]
    columns = {
        column["name"]: column
        for column in inspector.get_columns("terminal_delivery_jobs", schema="runtime")
    }
    assert columns["last_http_status"]["nullable"] is True
    assert "ck_terminal_delivery_jobs_last_http_status" in constraints
    assert all(
        status in status_constraint
        for status in ("PENDING", "RUNNING", "DONE", "FAILED", "DEAD")
    )


def test_ordered_terminal_delivery_migration_normalizes_legacy_rows_and_downgrades(
    fresh_database,
) -> None:
    from relationship_quest_chat.adapters.storage.postgres import schema
    from tests.test_ordered_terminal_delivery_postgres import _enqueue_output
    from tests.test_split_run_repository_contract import (
        _created,
        postgres_contract_repository,
    )

    config = Config(str(_REPO_ROOT / "alembic.ini"))
    # 리포지토리는 언제나 **head 스키마**를 기술한다. 0004 가 run 에 소유자 컬럼을
    # 더한 뒤로는 0002 에서 쓸 수 없으므로, head 에서 행을 만들고 0002 로 내려가
    # legacy 상태를 심은 다음 다시 올린다. 검증 대상(0003 의 정규화 백필)은 그대로다.
    command.upgrade(config, "0005_release_playthrough_writes")
    repository = postgres_contract_repository(fresh_database)
    event_ids: dict[str, int] = {}
    for legacy_status in ("retryable", "permanent", "running"):
        run_id = f"migration-{legacy_status}"
        _created(repository, run_id, user_id=f"user-{legacy_status}")
        event_ids[legacy_status] = _enqueue_output(repository, run_id, legacy_status)

    command.downgrade(config, "0002_free_chat")

    jobs = schema.terminal_delivery_jobs
    with fresh_database.begin() as conn:
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.event_id == event_ids["retryable"])
            .values(
                status="FAILED",
                next_retry_at=sa.func.now() + sa.text("interval '60 seconds'"),
            )
        )
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.event_id == event_ids["permanent"])
            .values(status="FAILED", next_retry_at=None)
        )
        conn.execute(
            sa.update(jobs)
            .where(jobs.c.event_id == event_ids["running"])
            .values(
                status="RUNNING",
                lease_expires_at=sa.func.now() + sa.text("interval '60 seconds'"),
            )
        )

    command.upgrade(config, "0005_release_playthrough_writes")

    with fresh_database.connect() as conn:
        upgraded = {
            row.event_id: row
            for row in conn.execute(
                sa.select(
                    jobs.c.event_id,
                    jobs.c.status,
                    jobs.c.next_retry_at,
                    jobs.c.lease_expires_at,
                ).where(jobs.c.event_id.in_(event_ids.values()))
            )
        }
    assert upgraded[event_ids["retryable"]].status == "PENDING"
    assert upgraded[event_ids["retryable"]].next_retry_at is not None
    assert upgraded[event_ids["permanent"]].status == "DEAD"
    assert upgraded[event_ids["permanent"]].next_retry_at is None
    assert upgraded[event_ids["running"]].status == "PENDING"
    assert upgraded[event_ids["running"]].lease_expires_at is None

    upgraded_inspector = sa.inspect(fresh_database)
    upgraded_indexes = {
        index["name"]: index
        for index in upgraded_inspector.get_indexes(
            "terminal_delivery_jobs", schema="runtime"
        )
    }
    upgraded_constraints = {
        constraint["name"]: constraint["sqltext"]
        for constraint in upgraded_inspector.get_check_constraints(
            "terminal_delivery_jobs", schema="runtime"
        )
    }
    assert upgraded_indexes["uq_terminal_delivery_running_user"]["unique"] is True
    assert upgraded_indexes["idx_terminal_delivery_unresolved_lane"]["column_names"] == [
        "user_id",
        "created_at",
        "event_id",
    ]
    assert "status = 'RUNNING'" in str(
        upgraded_indexes["uq_terminal_delivery_running_user"]["dialect_options"][
            "postgresql_where"
        ]
    )
    upgraded_sweep_predicate = str(
        upgraded_indexes["idx_terminal_delivery_jobs_sweep"]["dialect_options"][
            "postgresql_where"
        ]
    )
    assert all(status in upgraded_sweep_predicate for status in ("PENDING", "RUNNING", "FAILED"))
    assert "DONE" not in upgraded_sweep_predicate
    assert "DEAD" not in upgraded_sweep_predicate
    assert "DEAD" in upgraded_constraints["ck_terminal_delivery_jobs_status"]
    assert "ck_terminal_delivery_jobs_last_http_status" in upgraded_constraints

    command.downgrade(config, "0002_free_chat")

    downgraded_inspector = sa.inspect(fresh_database)
    downgraded_indexes = {
        index["name"]: index
        for index in downgraded_inspector.get_indexes(
            "terminal_delivery_jobs", schema="runtime"
        )
    }
    downgraded_constraints = {
        constraint["name"]: constraint["sqltext"]
        for constraint in downgraded_inspector.get_check_constraints(
            "terminal_delivery_jobs", schema="runtime"
        )
    }
    assert "uq_terminal_delivery_running_user" not in downgraded_indexes
    assert "idx_terminal_delivery_unresolved_lane" not in downgraded_indexes
    assert "last_http_status" not in {
        column["name"]
        for column in downgraded_inspector.get_columns(
            "terminal_delivery_jobs", schema="runtime"
        )
    }
    assert "status <> 'DONE'" in str(
        downgraded_indexes["idx_terminal_delivery_jobs_sweep"]["dialect_options"][
            "postgresql_where"
        ]
    )
    status_constraint = downgraded_constraints["ck_terminal_delivery_jobs_status"]
    assert all(status in status_constraint for status in ("PENDING", "RUNNING", "DONE", "FAILED"))
    assert "DEAD" not in status_constraint
    with fresh_database.connect() as conn:
        downgraded_status = conn.execute(
            sa.select(jobs.c.status).where(jobs.c.event_id == event_ids["permanent"])
        ).scalar_one()
    assert downgraded_status == "FAILED"
    with pytest.raises(sa.exc.IntegrityError):
        with fresh_database.begin() as conn:
            conn.execute(
                sa.update(jobs)
                .where(jobs.c.event_id == event_ids["permanent"])
                .values(status="DEAD")
            )


def test_downgrade_base_removes_all_owned_schemas(fresh_database) -> None:
    """baseline까지만 올린 DB는 여전히 base로 내려간다 — 소유 스키마 3개가 사라진다.

    head(`0002_free_chat`)에서 내려가는 경로는 아래 테스트가 따로 고정한다: 그
    마이그레이션은 downgrade를 갖지 않는다.
    """

    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0001_initial_schema")
    command.downgrade(config, "base")

    inspector = sa.inspect(fresh_database)
    assert inspector.has_schema("admin") is False
    assert inspector.has_schema("runtime") is False
    assert inspector.has_schema("content") is False


def test_head_has_no_schema_downgrade_past_free_chat(fresh_database) -> None:
    """`0002_free_chat`의 downgrade는 실행되지 않고 정책을 말하며 멈춘다.

    되돌리기는 복합 FK 재생성(통화 run이 하나라도 있으면 실패)과 발행된 불변 콘텐츠
    삭제를 뜻한다. 자동 경로를 남겨 두면 언젠가 누군가 그것을 실행한다.
    """

    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "head")

    with pytest.raises(NotImplementedError, match="application rollback is not a schema"):
        command.downgrade(config, "0001_initial_schema")

    with fresh_database.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    # Alembic runs the downgrade chain in one transaction, so 0002's refusal rolls
    # back 0003's otherwise reversible downgrade too.
    assert stamped == "0005_release_playthrough_writes"
