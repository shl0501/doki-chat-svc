"""Fresh-database regression coverage for the single Alembic baseline."""

from __future__ import annotations

import os
import pprint
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata, produce_migrations, render_python_code
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.storage.postgres.admin_schema import admin_metadata
from relationship_quest_chat.adapters.storage.postgres.content_schema import content_metadata
from relationship_quest_chat.adapters.storage.postgres.schema import metadata
from tests.conftest import _REPO_ROOT, verify_disposable_postgres_database

pytestmark = pytest.mark.pg

OWNED_SCHEMAS = frozenset({"runtime", "content", "admin"})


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


def _merged_metadata() -> sa.MetaData:
    """세 MetaData 를 하나로 합친다.

    `runtime.run_content_snapshots` 가 `content.release_*` 를 문자열 FK(`use_alter=True`)로
    가리키는데, Alembic 의 FK 서명은 `ForeignKey.column` 을 역참조하므로 참조 표가 같은
    MetaData 안에 있어야 한다.
    """

    merged = sa.MetaData()
    for source in (metadata, content_metadata, admin_metadata):
        for table in source.tables.values():
            table.to_metadata(merged)
    return merged


def _owned_schema_name(name: str | None, type_: str, parent_names: object) -> bool:
    del parent_names
    return name in OWNED_SCHEMAS if type_ == "schema" else True


def _owned_table(
    obj: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    del name, reflected, compare_to
    return getattr(obj, "schema", None) in OWNED_SCHEMAS if type_ == "table" else True


def test_head_schema_matches_metadata_and_is_the_single_head(fresh_database) -> None:
    """빈 DB 에 head 까지 올린 스키마와 `schema.py` 류 메타데이터 사이에 드리프트가 없다.

    코드는 메타데이터로 쿼리를 짜고 DB 는 마이그레이션이 만든다. 둘이 어긋나면 런타임에서
    터지므로 이 하나가 표 집합·컬럼·타입·nullable·server default·인덱스·unique·FK 를 통째로
    대조한다. 표 이름이나 컬럼 타입을 테스트에 다시 적지 않는다 — 그건 작성자가 같은 값을 두
    번 적는 것뿐이라 결함을 못 잡는다(`docs/tech-debt.md` §E).

    Alembic 이 비교하지 않는 것: CHECK 제약, FK 의 `ondelete`, partial index 술어. 그중
    규칙이 중요한 것은 위반 행을 넣어 거부되는지로 따로 검증한다.
    """

    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "head")
    target = _merged_metadata()

    with fresh_database.connect() as conn:
        context = MigrationContext.configure(
            conn,
            opts={
                "compare_type": True,
                "compare_server_default": True,
                "include_schemas": True,
                "include_name": _owned_schema_name,
                "include_object": _owned_table,
            },
        )
        diff = compare_metadata(context, target)
        if diff:
            rendered = render_python_code(produce_migrations(context, target).upgrade_ops)
            pytest.fail(
                "migrations head != metadata. autogenerate would emit:\n"
                f"{rendered}\n\n{pprint.pformat(diff)}"
            )

        # 단일 head 이고 그 head 가 stamp 되어 있다(`get_current_head` 는 head 가 둘이면 raise).
        assert context.get_current_revision() == ScriptDirectory.from_config(
            config
        ).get_current_head()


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
                # 소유자는 run 이 직접 든다(0004) — 회차 표는 0006 이 지웠다.
                "INSERT INTO runtime.chapter_runs "
                "(id, user_id, character_uid, content_release_id, "
                "chapter_uid, status, completed_at) VALUES "
                "('run-valid', 'user', :owner_character_uid, "
                "'release-one', :chapter_uid, 'COMPLETED', now()), "
                "('run-mixed-character', 'user', :owner_character_uid, "
                "'release-one', :chapter_uid, 'COMPLETED', now()), "
                "('run-mixed-chapter', 'user', :owner_character_uid, "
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
        == "0012_assessment_recovery"
    )
    with fresh_database.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert stamped == "0012_assessment_recovery"


def test_authoring_upgrades_from_remote_runtime_head_without_reviving_playthroughs(
    fresh_database,
) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0006_drop_quest_playthroughs")

    inspector = sa.inspect(fresh_database)
    assert "quest_playthroughs" not in inspector.get_table_names(schema="runtime")
    assert "playthrough_id" not in {
        column["name"]
        for column in inspector.get_columns("chapter_runs", schema="runtime")
    }

    command.upgrade(config, "0007_authoring_workspace")

    inspector = sa.inspect(fresh_database)
    assert {
        "authoring_projects",
        "authoring_documents",
        "authoring_revisions",
        "authoring_revision_documents",
        "draft_evidence",
    } <= set(inspector.get_table_names(schema="admin"))
    assert "quest_playthroughs" not in inspector.get_table_names(schema="runtime")
    assert "playthrough_id" not in {
        column["name"]
        for column in inspector.get_columns("chapter_runs", schema="runtime")
    }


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
    from tests.test_split_run_repository_contract import (
        _created,
        postgres_contract_repository,
    )
    from tests.test_turn_output_repository_contract import _commit_ready, _start_inline

    config = Config(str(_REPO_ROOT / "alembic.ini"))
    # 리포지토리는 언제나 **head 스키마**를 기술한다. 0004 가 run 에 소유자 컬럼을
    # 더한 뒤로는 0002 에서 쓸 수 없으므로, head 에서 행을 만들고 0002 로 내려가
    # legacy 상태를 심은 다음 다시 올린다. 검증 대상(0003 의 정규화 백필)은 그대로다.
    #
    # **중간 리비전에 고정하지 않는다.** 0008 이 `chapter_runs.voice_set` 을 `voice_id` 로
    # rename 했으므로, 행을 만드는 자리를 head 아래에 고정하면 메타데이터의 컬럼 이름이
    # 그 시점 DB 에 없어 INSERT 가 깨진다. 이 테스트가 보는 것은 terminal_delivery_jobs 뿐이라
    # head 까지 올려도 단언은 달라지지 않는다.
    command.upgrade(config, "head")
    repository = postgres_contract_repository(fresh_database)
    event_ids: dict[str, int] = {}
    for legacy_status in ("retryable", "permanent", "running"):
        run_id = f"migration-{legacy_status}"
        user_id = f"user-{legacy_status}"
        _created(repository, run_id, user_id=user_id)
        job = _start_inline(repository, run_id, legacy_status).job
        _commit_ready(repository, run_id, job.job_id, job, text=legacy_status)
        terminal = repository.generation_terminal_event(
            job.job_id, claim_attempt=job.attempts
        )
        event_ids[legacy_status] = terminal.event_id
        payload = dict(terminal.payload)
        payload["segments"] = [dict(segment) for segment in payload["segments"]]
        # Runtime no longer writes this retired queue. Seed a historical row
        # explicitly so the migration's normalization and downgrade remain covered.
        with fresh_database.begin() as conn:
            conn.execute(
                sa.insert(schema.terminal_delivery_jobs).values(
                    event_id=terminal.event_id,
                    job_id=job.job_id,
                    run_id=run_id,
                    turn_no=job.turn_no,
                    user_id=user_id,
                    client_message_id=legacy_status,
                    event_type=terminal.event_type,
                    generation_attempt=job.attempts,
                    execution_mode=job.execution_mode.value,
                    payload=payload,
                )
            )

    # The historical delivery fixture represents closed calls. Retire accepted
    # assessment credits through the real abandonment boundary before downgrade;
    # 0011 correctly refuses to remove accounting for still-accepted work.
    from dataclasses import replace

    from relationship_quest_chat.domain.chapter.models import ChapterStatus

    for legacy_status in ("retryable", "permanent", "running"):
        run_id = f"migration-{legacy_status}"
        before = repository.load_run(run_id)
        repository.abandon_run(
            run_id, expected_state_version=before.state_version, before=before.snapshot,
            after=replace(before.snapshot, status=ChapterStatus.ABANDONED),
        )
    assert repository.assessment_admission_snapshot()["outstanding"] == 0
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

    command.upgrade(config, "head")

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
    # back the otherwise reversible later downgrades too.
    assert stamped == "0012_assessment_recovery"
