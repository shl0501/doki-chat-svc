"""Bounded delivery reservations and immutable run event feed."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015_run_events"
down_revision = "0014_lifecycle_commands"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.create_table(
        "capacity_counters",
        sa.Column("scope", sa.Text, primary_key=True),
        sa.Column("used", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("hard_limit", sa.BigInteger, nullable=False),
        sa.Column("version", sa.BigInteger, nullable=False, server_default="1"),
        sa.CheckConstraint("used >= 0 AND hard_limit >= 0"),
        schema="runtime",
    )
    op.create_table(
        "capacity_reservations",
        sa.Column("reservation_id", sa.Text, primary_key=True),
        sa.Column(
            "scope", sa.Text, sa.ForeignKey("runtime.capacity_counters.scope"), nullable=False
        ),
        sa.Column("identity", sa.Text, nullable=False),
        sa.Column("member_id", sa.Text),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("policy_version", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("scope", "identity"),
        schema="runtime",
    )
    op.create_table(
        "run_events",
        sa.Column("event_id", sa.Text, primary_key=True),
        sa.Column("run_id", sa.Text, nullable=False),
        sa.Column("event_kind", sa.Text, nullable=False),
        sa.Column("state_version", sa.BigInteger, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("digest", sa.Text, nullable=False),
        sa.Column("payload_bytes", sa.Integer, nullable=False),
        sa.Column(
            "reservation_id",
            sa.Text,
            sa.ForeignKey("runtime.capacity_reservations.reservation_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "available_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("claim_token", sa.Text),
        sa.Column("claimed_once", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("claim_until", sa.TIMESTAMP(timezone=True)),
        sa.CheckConstraint("payload_bytes BETWEEN 1 AND 16384"),
        schema="runtime",
    )
    op.create_index(
        "ix_run_events_due", "run_events", ["available_at", "event_id"], schema="runtime"
    )
    op.create_table(
        "run_event_tombstones",
        sa.Column("event_id", sa.Text, primary_key=True),
        sa.Column("claim_token", sa.Text, nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("digest", sa.Text, nullable=False),
        sa.Column(
            "acked_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        schema="runtime",
    )
    op.execute(
        "INSERT INTO runtime.capacity_counters(scope,hard_limit) "
        "VALUES ('generation_delivery',10000),('run_state_delivery',10000)"
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM runtime.capacity_reservations) "
        "OR EXISTS(SELECT 1 FROM runtime.run_event_tombstones) "
        "THEN RAISE EXCEPTION 'cannot downgrade delivery data'; END IF; END $$"
    )
    for table in (
        "run_event_tombstones",
        "run_events",
        "capacity_reservations",
        "capacity_counters",
    ):
        op.drop_table(table, schema="runtime")
