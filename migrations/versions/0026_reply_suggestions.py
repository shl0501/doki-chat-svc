"""Add pinned, fenced reply suggestion sets without modifying conversation state."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026_reply_suggestions"
down_revision = "0025_release_chapter_locale"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.create_table(
        "reply_suggestion_sets",
        sa.Column("set_id", sa.Text, primary_key=True),
        sa.Column(
            "run_id",
            sa.Text,
            sa.ForeignKey("runtime.chapter_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("based_on_turn_no", sa.Integer, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("claim_token", sa.Text, nullable=False),
        sa.Column("response_digest", sa.Text, nullable=False),
        sa.Column("input_digest", sa.Text, nullable=False),
        sa.Column("generation_profile_version_id", sa.BigInteger, nullable=False),
        sa.Column("prompt_version", sa.Text, nullable=False),
        sa.Column("input_policy_version", sa.Text, nullable=False),
        sa.Column("model_config_revision", sa.Text, nullable=False),
        sa.Column("suggestions", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("failure_code", sa.Text),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("result_deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("run_id", "based_on_turn_no", name="uq_reply_suggestion_basis"),
        sa.CheckConstraint("based_on_turn_no >= 0", name="ck_reply_suggestion_basis"),
        sa.CheckConstraint("attempt BETWEEN 1 AND 2", name="ck_reply_suggestion_attempt"),
        sa.CheckConstraint("generation_profile_version_id > 0", name="ck_reply_suggestion_profile"),
        sa.CheckConstraint(
            "status IN ('GENERATING','READY','UNAVAILABLE','STALE')",
            name="ck_reply_suggestion_status",
        ),
        sa.CheckConstraint(
            "response_digest ~ '^[0-9a-f]{64}$' AND input_digest ~ '^[0-9a-f]{64}$'",
            name="ck_reply_suggestion_digest",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(suggestions) = 'array' AND jsonb_array_length(suggestions) = "
        "CASE WHEN status = 'READY' THEN 3 ELSE 0 END",
            name="ck_reply_suggestion_count",
        ),
        sa.CheckConstraint(
            "(status = 'GENERATING') = (completed_at IS NULL)",
            name="ck_reply_suggestion_completion",
        ),
        schema="runtime",
    )


def downgrade():
    op.drop_table("reply_suggestion_sets", schema="runtime")
