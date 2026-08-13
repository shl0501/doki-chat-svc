"""namespace content/runtime and introduce release-pinned playthroughs

Revision ID: 0005_namespaced_playthroughs
Revises: 0004_content_integrity_v2
Create Date: 2026-08-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_namespaced_playthroughs"
down_revision = "0004_content_integrity_v2"
branch_labels = None
depends_on = None

CONTENT_TABLES = (
    "content_kinds",
    "content_pointer_kinds",
    "content_definitions",
    "content_releases",
    "content_release_head",
    "content_release_definitions",
    "content_release_pointers",
    "content_pointers",
    "content_pin_slots",
)
RUNTIME_TABLES = (
    "quest_sessions",
    "chapter_runs",
    "run_content_pins",
    "run_generation_pins",
    "dialogue_turns",
    "turn_assessments",
    "relationship_events",
    "topic_events",
    "objective_events",
    "chapter_run_aggregate",
    "final_proposals",
    "settlements",
    "assessment_jobs",
)


def _require_normalized_runs(bind: sa.Connection) -> None:
    legacy = bind.execute(
        sa.text(
            "SELECT count(*) FROM public.chapter_runs "
            "WHERE content_pin_version <> 2 OR content_release_id IS NULL"
        )
    ).scalar_one()
    if legacy:
        raise RuntimeError(
            "0005 requires every persisted run to have verified v2 pins; "
            f"found {legacy} legacy run(s)"
        )
    mixed = bind.execute(
        sa.text(
            "SELECT count(*) FROM ("
            "  SELECT quest_session_id FROM public.chapter_runs "
            "  GROUP BY quest_session_id HAVING count(DISTINCT content_release_id) > 1"
            ") AS mixed"
        )
    ).scalar_one()
    if mixed:
        raise RuntimeError(
            f"0005 cannot pin a playthrough that spans multiple releases; found {mixed} lineage(s)"
        )


def _move_tables(bind: sa.Connection, tables: tuple[str, ...], target: str) -> None:
    for table in tables:
        bind.execute(sa.text(f'ALTER TABLE public."{table}" SET SCHEMA "{target}"'))


def upgrade() -> None:
    bind = op.get_bind()
    _require_normalized_runs(bind)
    op.execute("CREATE SCHEMA IF NOT EXISTS content")
    op.execute("CREATE SCHEMA IF NOT EXISTS runtime")
    _move_tables(bind, CONTENT_TABLES, "content")
    _move_tables(bind, RUNTIME_TABLES, "runtime")

    op.rename_table("quest_sessions", "quest_playthroughs", schema="runtime")
    op.execute(
        "ALTER TABLE runtime.quest_playthroughs "
        "RENAME CONSTRAINT quest_sessions_pkey TO quest_playthroughs_pkey"
    )
    op.alter_column(
        "chapter_runs",
        "quest_session_id",
        new_column_name="playthrough_id",
        schema="runtime",
        existing_type=sa.Text(),
    )
    op.drop_constraint(
        "chapter_runs_quest_session_id_fkey",
        "chapter_runs",
        schema="runtime",
        type_="foreignkey",
    )
    op.alter_column(
        "chapter_runs",
        "content_release_id",
        existing_type=sa.Text(),
        nullable=False,
        schema="runtime",
    )

    op.add_column(
        "quest_playthroughs",
        sa.Column("content_release_id", sa.Text(), nullable=True),
        schema="runtime",
    )
    op.add_column(
        "quest_playthroughs",
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ACTIVE'")),
        schema="runtime",
    )
    op.add_column(
        "quest_playthroughs",
        sa.Column(
            "last_activity_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        schema="runtime",
    )
    op.add_column(
        "quest_playthroughs",
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        schema="runtime",
    )
    bind.execute(
        sa.text(
            "UPDATE runtime.quest_playthroughs p SET "
            "content_release_id = r.content_release_id, "
            "last_activity_at = r.last_activity_at "
            "FROM ("
            "  SELECT playthrough_id, min(content_release_id) AS content_release_id, "
            "         max(COALESCE(completed_at, started_at)) AS last_activity_at "
            "  FROM runtime.chapter_runs GROUP BY playthrough_id"
            ") r WHERE r.playthrough_id = p.id"
        )
    )
    head = bind.execute(
        sa.text("SELECT release_id FROM content.content_release_head WHERE singleton = 1")
    ).scalar_one_or_none()
    if head is None:
        empty = bind.execute(
            sa.text(
                "SELECT count(*) FROM runtime.quest_playthroughs WHERE content_release_id IS NULL"
            )
        ).scalar_one()
        if empty:
            raise RuntimeError(
                "0005 cannot backfill an empty playthrough without a content release head"
            )
    else:
        bind.execute(
            sa.text(
                "UPDATE runtime.quest_playthroughs SET content_release_id = :head "
                "WHERE content_release_id IS NULL"
            ),
            {"head": head},
        )
    op.alter_column(
        "quest_playthroughs",
        "content_release_id",
        existing_type=sa.Text(),
        nullable=False,
        schema="runtime",
    )
    op.create_check_constraint(
        "ck_quest_playthroughs_status",
        "quest_playthroughs",
        "status IN ('ACTIVE','COMPLETED','ABANDONED')",
        schema="runtime",
    )
    op.create_foreign_key(
        "fk_quest_playthroughs_content_release",
        "quest_playthroughs",
        "content_releases",
        ["content_release_id"],
        ["id"],
        source_schema="runtime",
        referent_schema="content",
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_quest_playthroughs_id_release",
        "quest_playthroughs",
        ["id", "content_release_id"],
        schema="runtime",
    )
    op.drop_index("idx_quest_sessions_user", table_name="quest_playthroughs", schema="runtime")
    op.create_index(
        "idx_quest_playthroughs_user_activity",
        "quest_playthroughs",
        ["user_id", sa.text("last_activity_at DESC")],
        schema="runtime",
    )
    op.create_index(
        "idx_quest_playthroughs_user_character",
        "quest_playthroughs",
        ["user_id", "character_id", "status"],
        schema="runtime",
    )

    op.create_foreign_key(
        "fk_chapter_runs_playthrough_release",
        "chapter_runs",
        "quest_playthroughs",
        ["playthrough_id", "content_release_id"],
        ["id", "content_release_id"],
        source_schema="runtime",
        referent_schema="runtime",
        ondelete="RESTRICT",
    )
    # The playthrough is the release owner. Keeping the old direct FK would encode
    # the same fact twice and obscure that chapter runs inherit the lineage release.
    op.drop_constraint(
        "fk_chapter_runs_content_release",
        "chapter_runs",
        schema="runtime",
        type_="foreignkey",
    )
    op.create_unique_constraint(
        "uq_chapter_runs_id_release",
        "chapter_runs",
        ["id", "content_release_id"],
        schema="runtime",
    )
    op.drop_index("idx_chapter_runs_session", table_name="chapter_runs", schema="runtime")
    op.create_index(
        "idx_chapter_runs_playthrough",
        "chapter_runs",
        ["playthrough_id", sa.text("started_at DESC")],
        schema="runtime",
    )
    op.drop_index("uq_chapter_runs_open", table_name="chapter_runs", schema="runtime")
    op.create_index(
        "uq_chapter_runs_open",
        "chapter_runs",
        ["playthrough_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
    )

    op.add_column(
        "run_content_pins",
        sa.Column("release_id", sa.Text(), nullable=True),
        schema="runtime",
    )
    bind.execute(
        sa.text(
            "UPDATE runtime.run_content_pins p SET release_id = r.content_release_id "
            "FROM runtime.chapter_runs r WHERE r.id = p.run_id"
        )
    )
    op.alter_column(
        "run_content_pins",
        "release_id",
        existing_type=sa.Text(),
        nullable=False,
        schema="runtime",
    )
    op.drop_constraint(
        "run_content_pins_run_id_fkey",
        "run_content_pins",
        schema="runtime",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_run_content_pins_definition",
        "run_content_pins",
        schema="runtime",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_run_content_pins_run_release",
        "run_content_pins",
        "chapter_runs",
        ["run_id", "release_id"],
        ["id", "content_release_id"],
        source_schema="runtime",
        referent_schema="runtime",
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_run_content_pins_release_definition",
        "run_content_pins",
        "content_release_definitions",
        ["release_id", "kind", "revision"],
        ["release_id", "kind", "revision"],
        source_schema="runtime",
        referent_schema="content",
        ondelete="RESTRICT",
    )
    op.drop_index(
        "idx_run_content_pins_definition", table_name="run_content_pins", schema="runtime"
    )
    op.create_index(
        "idx_run_content_pins_definition",
        "run_content_pins",
        ["release_id", "kind", "revision"],
        schema="runtime",
    )


def downgrade() -> None:
    bind = op.get_bind()
    op.drop_index(
        "idx_run_content_pins_definition", table_name="run_content_pins", schema="runtime"
    )
    op.create_index(
        "idx_run_content_pins_definition",
        "run_content_pins",
        ["kind", "revision"],
        schema="runtime",
    )
    op.drop_constraint(
        "fk_run_content_pins_release_definition",
        "run_content_pins",
        schema="runtime",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_run_content_pins_run_release",
        "run_content_pins",
        schema="runtime",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "run_content_pins_run_id_fkey",
        "run_content_pins",
        "chapter_runs",
        ["run_id"],
        ["id"],
        source_schema="runtime",
        referent_schema="runtime",
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_run_content_pins_definition",
        "run_content_pins",
        "content_definitions",
        ["kind", "revision"],
        ["kind", "revision"],
        source_schema="runtime",
        referent_schema="content",
        ondelete="RESTRICT",
    )
    op.drop_column("run_content_pins", "release_id", schema="runtime")

    op.drop_index("uq_chapter_runs_open", table_name="chapter_runs", schema="runtime")
    op.create_index(
        "uq_chapter_runs_open",
        "chapter_runs",
        ["playthrough_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
    )
    op.drop_index("idx_chapter_runs_playthrough", table_name="chapter_runs", schema="runtime")
    op.create_index(
        "idx_chapter_runs_session",
        "chapter_runs",
        ["playthrough_id"],
        schema="runtime",
    )
    op.drop_constraint(
        "fk_chapter_runs_playthrough_release",
        "chapter_runs",
        schema="runtime",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_chapter_runs_content_release",
        "chapter_runs",
        "content_releases",
        ["content_release_id"],
        ["id"],
        source_schema="runtime",
        referent_schema="content",
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        "uq_chapter_runs_id_release", "chapter_runs", schema="runtime", type_="unique"
    )
    op.alter_column(
        "chapter_runs",
        "content_release_id",
        existing_type=sa.Text(),
        nullable=True,
        schema="runtime",
    )

    op.drop_index(
        "idx_quest_playthroughs_user_character",
        table_name="quest_playthroughs",
        schema="runtime",
    )
    op.drop_index(
        "idx_quest_playthroughs_user_activity",
        table_name="quest_playthroughs",
        schema="runtime",
    )
    op.create_index(
        "idx_quest_sessions_user",
        "quest_playthroughs",
        ["user_id", "character_id"],
        schema="runtime",
    )
    op.drop_constraint(
        "uq_quest_playthroughs_id_release",
        "quest_playthroughs",
        schema="runtime",
        type_="unique",
    )
    op.drop_constraint(
        "fk_quest_playthroughs_content_release",
        "quest_playthroughs",
        schema="runtime",
        type_="foreignkey",
    )
    op.drop_constraint(
        "ck_quest_playthroughs_status",
        "quest_playthroughs",
        schema="runtime",
        type_="check",
    )
    for column in ("completed_at", "last_activity_at", "status", "content_release_id"):
        op.drop_column("quest_playthroughs", column, schema="runtime")

    op.alter_column(
        "chapter_runs",
        "playthrough_id",
        new_column_name="quest_session_id",
        schema="runtime",
        existing_type=sa.Text(),
    )
    op.execute(
        "ALTER TABLE runtime.quest_playthroughs "
        "RENAME CONSTRAINT quest_playthroughs_pkey TO quest_sessions_pkey"
    )
    op.rename_table("quest_playthroughs", "quest_sessions", schema="runtime")
    op.create_foreign_key(
        "chapter_runs_quest_session_id_fkey",
        "chapter_runs",
        "quest_sessions",
        ["quest_session_id"],
        ["id"],
        source_schema="runtime",
        referent_schema="runtime",
    )

    for table in reversed(RUNTIME_TABLES):
        bind.execute(sa.text(f'ALTER TABLE runtime."{table}" SET SCHEMA public'))
    for table in reversed(CONTENT_TABLES):
        bind.execute(sa.text(f'ALTER TABLE content."{table}" SET SCHEMA public'))
    op.execute("DROP SCHEMA runtime")
    op.execute("DROP SCHEMA content")
