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
        for constraint in inspector.get_unique_constraints(
            "release_characters", schema="content"
        )
    }
    chapter_uniques = {
        constraint["name"]: tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints(
            "release_chapters", schema="content"
        )
    }
    snapshot_foreign_keys = {
        key["name"]: tuple(key["constrained_columns"])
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
        "fk_run_content_snapshots_character_membership": (
            "release_id",
            "character_uid",
            "character_version_id",
        ),
        "fk_run_content_snapshots_chapter_membership": (
            "release_id",
            "character_uid",
            "chapter_uid",
            "chapter_version_id",
            "generation_profile_version_id",
        ),
        "fk_run_content_snapshots_run_release": ("run_id", "release_id"),
    }


def test_fresh_head_stamps_the_single_initial_revision(fresh_database) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "head")

    assert ScriptDirectory.from_config(config).get_current_head() == "0001_initial_schema"
    with fresh_database.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert stamped == "0001_initial_schema"


def test_downgrade_base_removes_all_owned_schemas(fresh_database) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    inspector = sa.inspect(fresh_database)
    assert inspector.has_schema("admin") is False
    assert inspector.has_schema("runtime") is False
    assert inspector.has_schema("content") is False
