"""Add a singleton generation job for chapter opening.

Revision ID: 0017_opening_gen_singleton
Revises: 0016_inline_generation
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# alembic_version.version_num is varchar(32); keep the persisted id within it.
revision = "0017_opening_gen_singleton"
down_revision = "0016_inline_generation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_generation_jobs_opening_run",
        "generation_jobs",
        ["run_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("turn_no = 0"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_generation_jobs_opening_run",
        table_name="generation_jobs",
        schema="runtime",
    )
