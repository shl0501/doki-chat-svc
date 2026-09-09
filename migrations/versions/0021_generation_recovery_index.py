"""Bound exact terminal attempt lookup independently of accumulated job retries."""

import sqlalchemy as sa
from alembic import op

revision = "0021_generation_recovery_index"
down_revision = "0020_assessment_counters"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.create_index(
        "idx_generation_events_terminal_attempt",
        "generation_events",
        ["job_id", sa.text("(payload ->> 'attempt')")],
        schema="runtime",
        postgresql_where=sa.text("event_type IN ('output_ready','failed')"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.drop_index("idx_generation_events_terminal_attempt", "generation_events", schema="runtime")
