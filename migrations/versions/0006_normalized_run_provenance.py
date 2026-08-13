"""remove legacy run provenance columns

Revision ID: 0006_normalized_run_provenance
Revises: 0005_namespaced_playthroughs
Create Date: 2026-08-13
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006_normalized_run_provenance"
down_revision = "0005_namespaced_playthroughs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    incomplete = bind.execute(
        sa.text(
            "SELECT count(*) FROM runtime.chapter_runs r WHERE "
            "NOT EXISTS (SELECT 1 FROM runtime.run_content_pins p WHERE p.run_id = r.id) OR "
            "(SELECT count(*) FROM runtime.run_generation_pins g WHERE g.run_id = r.id) <> 3"
        )
    ).scalar_one()
    if incomplete:
        raise RuntimeError(
            f"0006 refuses to remove legacy provenance from {incomplete} incompletely pinned run(s)"
        )
    op.drop_index("idx_chapter_runs_user", table_name="chapter_runs", schema="runtime")
    op.drop_constraint(
        "ck_chapter_runs_v2_release", "chapter_runs", schema="runtime", type_="check"
    )
    op.drop_constraint(
        "ck_chapter_runs_content_pin_version",
        "chapter_runs",
        schema="runtime",
        type_="check",
    )
    for column in (
        "user_id",
        "persona_revision",
        "prompt_versions",
        "model_configs",
        "content_revisions",
        "content_pin_version",
    ):
        op.drop_column("chapter_runs", column, schema="runtime")


def downgrade() -> None:
    op.add_column(
        "chapter_runs", sa.Column("user_id", sa.Text(), nullable=True), schema="runtime"
    )
    op.add_column(
        "chapter_runs", sa.Column("persona_revision", sa.Text(), nullable=True), schema="runtime"
    )
    op.add_column(
        "chapter_runs", sa.Column("prompt_versions", JSONB(), nullable=True), schema="runtime"
    )
    op.add_column(
        "chapter_runs", sa.Column("model_configs", JSONB(), nullable=True), schema="runtime"
    )
    op.add_column(
        "chapter_runs", sa.Column("content_revisions", JSONB(), nullable=True), schema="runtime"
    )
    op.add_column(
        "chapter_runs",
        sa.Column("content_pin_version", sa.SmallInteger(), nullable=False, server_default="2"),
        schema="runtime",
    )
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "WITH cp AS ("
            "  SELECT run_id, "
            "    max(revision) FILTER (WHERE slot = 'persona') AS persona_revision, "
            "    jsonb_object_agg(slot, revision) AS content_revisions "
            "  FROM runtime.run_content_pins GROUP BY run_id"
            "), gp AS ("
            "  SELECT g.run_id, "
            "    jsonb_object_agg(g.role, jsonb_build_object('version', g.prompt_version)) "
            "      AS prompt_versions, "
            "    jsonb_object_agg(g.role, pins.revision) AS model_configs "
            "  FROM runtime.run_generation_pins g "
            "  JOIN runtime.run_content_pins pins "
            "    ON pins.run_id = g.run_id AND pins.slot = g.model_config_slot "
            "  GROUP BY g.run_id"
            ") UPDATE runtime.chapter_runs r SET "
            "user_id = p.user_id, "
            "persona_revision = cp.persona_revision, "
            "content_revisions = cp.content_revisions, "
            "prompt_versions = gp.prompt_versions, "
            "model_configs = gp.model_configs "
            "FROM runtime.quest_playthroughs p, cp, gp "
            "WHERE p.id = r.playthrough_id AND cp.run_id = r.id AND gp.run_id = r.id"
        )
    )
    for column in (
        "user_id",
        "persona_revision",
        "prompt_versions",
        "model_configs",
    ):
        op.alter_column(
            "chapter_runs", column, nullable=False, schema="runtime", existing_type=sa.Text()
            if column in {"user_id", "persona_revision"}
            else JSONB()
        )
    op.create_check_constraint(
        "ck_chapter_runs_content_pin_version",
        "chapter_runs",
        "content_pin_version IN (1, 2)",
        schema="runtime",
    )
    op.create_check_constraint(
        "ck_chapter_runs_v2_release",
        "chapter_runs",
        "content_pin_version = 1 OR content_release_id IS NOT NULL",
        schema="runtime",
    )
    op.create_index(
        "idx_chapter_runs_user",
        "chapter_runs",
        ["user_id", "status"],
        schema="runtime",
    )
