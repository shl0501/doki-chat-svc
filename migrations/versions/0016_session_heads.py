"""Add internal session heads without activating the metadata planner."""

import sqlalchemy as sa
from alembic import op

revision = "0016_session_heads"
down_revision = "0015_run_events"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.create_table(
        "session_heads",
        sa.Column("user_id", sa.Text, primary_key=True),
        sa.Column("character_uid", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("active_run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id")),
        sa.Column("lineage_tail_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id")),
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.CheckConstraint("version > 0", name="ck_session_heads_version"),
        schema="runtime",
    )
    op.create_index(
        "idx_chapter_runs_predecessor_metadata",
        "chapter_runs",
        ["user_id", "character_uid", "chapter_uid", "content_release_id", "started_at", "id"],
        schema="runtime",
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.drop_index(
        "idx_chapter_runs_predecessor_metadata", table_name="chapter_runs", schema="runtime"
    )
    op.drop_table("session_heads", schema="runtime")
