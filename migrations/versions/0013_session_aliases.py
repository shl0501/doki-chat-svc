"""Keep finite session resume keys bound to their first returned run."""

import sqlalchemy as sa
from alembic import op

revision = "0013_session_aliases"
down_revision = "0012_assessment_recovery"
branch_labels = None
depends_on = None


def upgrade():
    # Creator keys already address chapter_runs.id. Historical resume aliases
    # cannot be reconstructed safely, so only subsequent successful resumes bind.
    op.create_table(
        "session_run_aliases",
        sa.Column("requested_run_id", sa.Text(), primary_key=True),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runtime.chapter_runs.id"],
            ondelete="RESTRICT",
        ),
        schema="runtime",
    )
    op.create_index(
        "idx_session_run_aliases_run",
        "session_run_aliases",
        ["run_id"],
        schema="runtime",
    )


def downgrade():
    op.drop_table("session_run_aliases", schema="runtime")
