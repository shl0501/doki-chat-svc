"""Add a monotonic identity for assessment job claims."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_assessment_lease_fencing"
down_revision = "0013_binary_chapter_outcome"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "assessment_jobs",
        sa.Column("claim_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("assessment_jobs", "claim_version", schema="runtime")
