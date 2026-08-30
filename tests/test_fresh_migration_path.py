"""Fresh-database regression coverage for the complete Alembic chain."""

from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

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
    rendered = target_url.render_as_string(hide_password=False)
    # The migration/content roles prefer their dedicated URLs over RQC_DATABASE_URL, so a
    # caller that exports them (the isolated gate does) would otherwise migrate the shared
    # gate database instead of this test's own throwaway one.
    monkeypatch.setenv("RQC_DATABASE_URL", rendered)
    monkeypatch.setenv("RQC_MIGRATION_DATABASE_URL", rendered)
    monkeypatch.setenv("RQC_CONTENT_DATABASE_URL", rendered)
    target = sa.create_engine(target_url, future=True)
    try:
        yield target
    finally:
        target.dispose()
        with admin.connect() as conn:
            # A migration that raises leaves Alembic's engine undisposed, and PostgreSQL
            # refuses to drop a database that still has any backend attached.
            conn.execute(
                sa.text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :database AND pid <> pg_backend_pid()"
                ),
                {"database": database},
            )
            conn.execute(sa.text(f'DROP DATABASE "{database}"'))
        admin.dispose()


def _insert_deep_runtime_children(
    conn: sa.Connection,
    *,
    release_id: str,
    run_id: str,
) -> tuple[str, ...]:
    revision = f"{run_id}-model-config"
    job_id = f"{run_id}-generation-job"
    conn.execute(
        sa.text(
            "INSERT INTO content.content_definitions "
            "(kind, revision, content, content_hash) VALUES "
            "('model_config', :revision, '{}', repeat('1', 64))"
        ),
        {"revision": revision},
    )
    conn.execute(
        sa.text(
            "INSERT INTO content.content_release_definitions "
            "(release_id, kind, revision) VALUES "
            "(:release_id, 'model_config', :revision)"
        ),
        {"release_id": release_id, "revision": revision},
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.run_content_pins "
            "(run_id, release_id, slot, kind, revision) VALUES "
            "(:run_id, :release_id, 'dialogue_model_config', "
            "'model_config', :revision)"
        ),
        {"run_id": run_id, "release_id": release_id, "revision": revision},
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.run_generation_pins "
            "(run_id, role, prompt_version, response_schema_version, model_config_slot) "
            "VALUES (:run_id, 'dialogue', 'prompt-v1', 'response-v1', "
            "'dialogue_model_config')"
        ),
        {"run_id": run_id},
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.generation_jobs "
            "(job_id, run_id, turn_no, client_message_id, user_text, status) VALUES "
            "(:job_id, :run_id, 1, 'message-1', 'hello', 'READY')"
        ),
        {"job_id": job_id, "run_id": run_id},
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.presentation_jobs "
            "(job_id, run_id, turn_no, generation_attempt, status) VALUES "
            "(:job_id, :run_id, 1, 1, 'DONE')"
        ),
        {"job_id": job_id, "run_id": run_id},
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.turn_outputs "
            "(turn_output_id, job_id, run_id, turn_no, segments, audio_refs) VALUES "
            "(:output_id, :job_id, :run_id, 1, '[]'::jsonb, '[]'::jsonb)"
        ),
        {"output_id": f"{run_id}-output", "job_id": job_id, "run_id": run_id},
    )
    conn.execute(
        sa.text(
            "INSERT INTO runtime.generation_events "
            "(job_id, run_id, turn_no, event_type, payload) VALUES "
            "(:job_id, :run_id, 1, 'READY', '{}'::jsonb)"
        ),
        {"job_id": job_id, "run_id": run_id},
    )
    return (
        "run_content_pins",
        "run_generation_pins",
        "generation_jobs",
        "presentation_jobs",
        "turn_outputs",
        "generation_events",
    )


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


def test_fresh_head_has_uid_runtime_identity(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    inspector = sa.inspect(fresh_database)
    playthrough_columns = {
        column["name"]: column
        for column in inspector.get_columns("quest_playthroughs", schema="runtime")
    }
    run_columns = {
        column["name"]: column
        for column in inspector.get_columns("chapter_runs", schema="runtime")
    }

    assert "character_id" not in playthrough_columns
    assert playthrough_columns["character_uid"]["nullable"] is False
    assert str(playthrough_columns["character_uid"]["type"]) == "UUID"
    assert "chapter_id" not in run_columns
    assert run_columns["chapter_uid"]["nullable"] is False
    assert str(run_columns["chapter_uid"]["type"]) == "UUID"


def test_fresh_head_has_non_null_assessment_claim_version(fresh_database) -> None:
    command.upgrade(Config(str(_REPO_ROOT / "alembic.ini")), "head")

    column = next(
        column
        for column in sa.inspect(fresh_database).get_columns(
            "assessment_jobs", schema="runtime"
        )
        if column["name"] == "claim_version"
    )
    assert column["nullable"] is False
    assert str(column["default"]).strip() in {"0", "'0'::integer"}


def test_fresh_head_stamps_the_latest_revision(fresh_database) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "head")

    expected_head = ScriptDirectory.from_config(config).get_current_head()
    with fresh_database.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert stamped == expected_head


def test_upgrade_deduplicates_active_playthroughs_without_deleting_history(
    fresh_database,
) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0006_normalized_run_provenance")
    with fresh_database.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content.content_releases (id, manifest_hash, published_by) "
                "VALUES ('release-dedup', repeat('0', 64), 'test')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_id, content_release_id, last_activity_at) VALUES "
                "('playthrough-old', 'user', 'character', 'release-dedup', "
                " '2026-08-12T00:00:00Z'), "
                "('playthrough-tie-a', 'user', 'character', 'release-dedup', "
                " '2026-08-13T00:00:00Z'), "
                "('playthrough-tie-b', 'user', 'character', 'release-dedup', "
                " '2026-08-13T00:00:00Z')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, content_release_id, chapter_id) VALUES "
                "('run-old', 'playthrough-old', 'release-dedup', 'chapter'), "
                "('run-tie-a', 'playthrough-tie-a', 'release-dedup', 'chapter'), "
                "('run-tie-b', 'playthrough-tie-b', 'release-dedup', 'chapter')"
            )
        )

    command.upgrade(config, "0018_run_voice_set")

    with fresh_database.connect() as conn:
        playthroughs = conn.execute(
            sa.text(
                "SELECT id, status, completed_at FROM runtime.quest_playthroughs "
                "ORDER BY id"
            )
        ).all()
        runs = conn.execute(
            sa.text("SELECT id, status FROM runtime.chapter_runs ORDER BY id")
        ).all()
    assert playthroughs == [
        ("playthrough-old", "ABANDONED", None),
        ("playthrough-tie-a", "ABANDONED", None),
        ("playthrough-tie-b", "ACTIVE", None),
    ]
    assert runs[0].status == "ABANDONED"
    assert runs[1].status == "ABANDONED"
    assert runs[2].status == "ACTIVE"


def test_uid_runtime_upgrade_truncates_parent_and_child_rows(fresh_database) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0018_run_voice_set")
    with fresh_database.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content.content_releases (id, manifest_hash, published_by) "
                "VALUES ('release-before-uid', repeat('0', 64), 'test')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_id, content_release_id) VALUES "
                "('playthrough-before-uid', 'user', 'character-slug', 'release-before-uid')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, chapter_id, content_release_id) VALUES "
                "('run-before-uid', 'playthrough-before-uid', 'AUTHORED_CHAPTER_KEY', "
                "'release-before-uid')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.dialogue_turns "
                "(run_id, turn_no, route, user_message, character_dialogue) VALUES "
                "('run-before-uid', 1, 'NORMAL', 'hello', 'hi')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.relationship_events "
                "(run_id, turn_no, seq, kind) VALUES ('run-before-uid', 1, 0, 'TURN')"
            )
        )
        deep_child_tables = _insert_deep_runtime_children(
            conn,
            release_id="release-before-uid",
            run_id="run-before-uid",
        )

    command.upgrade(config, "0019_uid_runtime_identity")

    inspector = sa.inspect(fresh_database)
    playthrough_columns = {
        column["name"]: column
        for column in inspector.get_columns("quest_playthroughs", schema="runtime")
    }
    run_columns = {
        column["name"]: column
        for column in inspector.get_columns("chapter_runs", schema="runtime")
    }
    with fresh_database.connect() as conn:
        counts = tuple(
            conn.execute(sa.text(f"SELECT count(*) FROM runtime.{table}")).scalar_one()
            for table in (
                "quest_playthroughs",
                "chapter_runs",
                "dialogue_turns",
                "relationship_events",
                *deep_child_tables,
            )
        )

    assert counts == (0,) * 10
    assert "character_id" not in playthrough_columns
    assert playthrough_columns["character_uid"]["nullable"] is False
    assert "chapter_id" not in run_columns
    assert run_columns["chapter_uid"]["nullable"] is False


def test_uid_runtime_downgrade_truncates_rows_and_restores_text_identity(
    fresh_database,
) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0019_uid_runtime_identity")
    with fresh_database.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content.content_releases (id, manifest_hash, published_by) "
                "VALUES ('release-after-uid', repeat('0', 64), 'test')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_uid, content_release_id) VALUES "
                "('playthrough-after-uid', 'user', :character_uid, 'release-after-uid')"
            ),
            {"character_uid": uuid.UUID("11111111-1111-4111-8111-111111111111")},
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, chapter_uid, content_release_id) VALUES "
                "('run-after-uid', 'playthrough-after-uid', :chapter_uid, "
                "'release-after-uid')"
            ),
            {"chapter_uid": uuid.UUID("21111111-1111-4111-8111-111111111111")},
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.dialogue_turns "
                "(run_id, turn_no, route, user_message, character_dialogue) VALUES "
                "('run-after-uid', 1, 'NORMAL', 'hello', 'hi')"
            )
        )
        deep_child_tables = _insert_deep_runtime_children(
            conn,
            release_id="release-after-uid",
            run_id="run-after-uid",
        )

    command.downgrade(config, "0018_run_voice_set")

    inspector = sa.inspect(fresh_database)
    playthrough_columns = {
        column["name"]: column
        for column in inspector.get_columns("quest_playthroughs", schema="runtime")
    }
    run_columns = {
        column["name"]: column
        for column in inspector.get_columns("chapter_runs", schema="runtime")
    }
    with fresh_database.connect() as conn:
        counts = tuple(
            conn.execute(sa.text(f"SELECT count(*) FROM runtime.{table}")).scalar_one()
            for table in (
                "quest_playthroughs",
                "chapter_runs",
                "dialogue_turns",
                *deep_child_tables,
            )
        )
    indexes = {
        index["name"]: index
        for index in inspector.get_indexes("quest_playthroughs", schema="runtime")
    }

    assert counts == (0,) * 9
    assert "character_uid" not in playthrough_columns
    assert playthrough_columns["character_id"]["nullable"] is False
    assert isinstance(playthrough_columns["character_id"]["type"], sa.Text)
    assert "chapter_uid" not in run_columns
    assert run_columns["chapter_id"]["nullable"] is False
    assert isinstance(run_columns["chapter_id"]["type"], sa.Text)
    assert indexes["idx_quest_playthroughs_user_character"]["column_names"] == [
        "user_id",
        "character_id",
        "status",
    ]
    active = indexes["uq_quest_playthroughs_active"]
    assert active["unique"] is True
    assert active["column_names"] == ["user_id", "character_id"]
    assert "status = 'ACTIVE'" in active["dialect_options"]["postgresql_where"]


def test_binary_outcome_upgrade_rejects_existing_settlement_rows(fresh_database) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0012_prompt_frame_kind")
    with fresh_database.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content.content_releases (id, manifest_hash, published_by) "
                "VALUES ('release-before-binary', repeat('0', 64), 'test')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_id, content_release_id) VALUES "
                "('playthrough-before-binary', 'user', 'character', 'release-before-binary')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, chapter_id, content_release_id) VALUES "
                "('run-before-binary', 'playthrough-before-binary', 'chapter', "
                "'release-before-binary')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.settlements "
                "(run_id, outcome, character_act, hold_reason, axes_snapshot, "
                "decision_digest, rules_version, metrics_version, payload) VALUES "
                "('run-before-binary', 'HOLD', 'DEFER', 'HOLD_READINESS', "
                "'{}'::jsonb, repeat('1', 64), 'rules-v1', 'metrics-v1', '{}'::jsonb)"
            )
        )

    with pytest.raises(RuntimeError, match="requires an empty runtime.settlements table"):
        command.upgrade(config, "0013_binary_chapter_outcome")

    with fresh_database.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == (
            "0012_prompt_frame_kind"
        )


def test_assessment_claim_version_migration_preserves_existing_jobs(fresh_database) -> None:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    command.upgrade(config, "0013_binary_chapter_outcome")
    with fresh_database.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO content.content_releases (id, manifest_hash, published_by) "
                "VALUES ('release-claim-version', repeat('0', 64), 'test')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.quest_playthroughs "
                "(id, user_id, character_id, content_release_id) VALUES "
                "('playthrough-claim-version', 'user', 'character', 'release-claim-version')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.chapter_runs "
                "(id, playthrough_id, chapter_id, content_release_id) VALUES "
                "('run-claim-version', 'playthrough-claim-version', 'chapter', "
                "'release-claim-version')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO runtime.assessment_jobs (run_id, turn_no) "
                "VALUES ('run-claim-version', 1)"
            )
        )

    command.upgrade(config, "0014_assessment_lease_fencing")
    with fresh_database.connect() as conn:
        assert conn.execute(
            sa.text(
                "SELECT claim_version FROM runtime.assessment_jobs "
                "WHERE run_id = 'run-claim-version' AND turn_no = 1"
            )
        ).scalar_one() == 0

    command.downgrade(config, "0013_binary_chapter_outcome")
    with fresh_database.connect() as conn:
        columns = {
            column["name"]
            for column in sa.inspect(fresh_database).get_columns(
                "assessment_jobs", schema="runtime"
            )
        }
        assert "claim_version" not in columns
        assert conn.execute(
            sa.text(
                "SELECT count(*) FROM runtime.assessment_jobs "
                "WHERE run_id = 'run-claim-version' AND turn_no = 1"
            )
        ).scalar_one() == 1
