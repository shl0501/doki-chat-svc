"""Fresh-database regression coverage for the complete Alembic chain."""

from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.conftest import _REPO_ROOT

pytestmark = pytest.mark.pg


@pytest.fixture()
def fresh_database(monkeypatch):
    url = os.environ.get("RQC_DATABASE_URL")
    if not url:
        pytest.skip("RQC_DATABASE_URL is not set; start compose postgres to run pg tests")
    base_url = sa.engine.make_url(url)
    database = f"rqc_fresh_{uuid.uuid4().hex[:12]}"
    admin = sa.create_engine(
        base_url.set(database="postgres"),
        future=True,
        isolation_level="AUTOCOMMIT",
    )
    try:
        with admin.connect() as conn:
            conn.execute(sa.text(f'CREATE DATABASE "{database}"'))
    except Exception:  # noqa: BLE001 - missing CREATEDB should skip this isolated test
        admin.dispose()
        pytest.skip("PostgreSQL test role cannot create an isolated database")

    target_url = base_url.set(database=database)
    monkeypatch.setenv("RQC_DATABASE_URL", target_url.render_as_string(hide_password=False))
    target = sa.create_engine(target_url, future=True)
    try:
        yield target
    finally:
        target.dispose()
        with admin.connect() as conn:
            conn.execute(sa.text(f'DROP DATABASE "{database}"'))
        admin.dispose()


def test_upgrade_head_succeeds_on_an_empty_database(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    inspector = sa.inspect(fresh_database)
    assert {"content_definitions", "content_releases"} <= set(
        inspector.get_table_names(schema="content")
    )
    assert {"quest_playthroughs", "chapter_runs", "run_content_pins"} <= set(
        inspector.get_table_names(schema="runtime")
    )


def test_fresh_head_has_only_normalized_run_provenance(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    columns = {
        column["name"]
        for column in sa.inspect(fresh_database).get_columns("chapter_runs", schema="runtime")
    }
    assert {"playthrough_id", "content_release_id"} <= columns
    assert {
        "user_id",
        "quest_session_id",
        "persona_revision",
        "prompt_versions",
        "model_configs",
        "content_revisions",
        "content_pin_version",
    }.isdisjoint(columns)


def test_fresh_head_stamps_the_latest_revision(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    with fresh_database.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert stamped == "0006_normalized_run_provenance"
