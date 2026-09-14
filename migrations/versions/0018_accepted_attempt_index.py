"""Index immutable accepted identities for bounded manifest recovery."""
import sqlalchemy as sa
from alembic import op

revision = "0018_accepted_attempt_index"
down_revision = "0017_run_state_delivery"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.create_index(
        "idx_generation_events_accepted_attempt",
        "generation_events",
        ["job_id", sa.text("(payload ->> 'attempt')")],
        schema="runtime",
        postgresql_where=sa.text("event_type = 'accepted'"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.drop_index(
        "idx_generation_events_accepted_attempt", table_name="generation_events", schema="runtime"
    )
