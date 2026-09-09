"""Database-owned reservation mutations and bounded lifecycle cutover."""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0019_capacity_accounting"
down_revision = "0018_accepted_attempt_index"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.add_column(
        "lifecycle_commands", sa.Column("capacity_reservation_id", sa.Text), schema="runtime"
    )
    op.create_foreign_key(
        "fk_lifecycle_capacity",
        "lifecycle_commands",
        "capacity_reservations",
        ["capacity_reservation_id"],
        ["reservation_id"],
        source_schema="runtime",
        referent_schema="runtime",
        deferrable=True,
        initially="DEFERRED",
    )
    op.create_index(
        "ix_lifecycle_unaccounted",
        "lifecycle_commands",
        ["operation_id"],
        schema="runtime",
        postgresql_where=sa.text("acked_at IS NULL AND capacity_reservation_id IS NULL"),
    )
    op.get_bind().exec_driver_sql(
        (Path(__file__).parents[1] / "sql" / "0019_capacity_accounting.sql").read_text()
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM runtime.lifecycle_commands "
        "WHERE capacity_reservation_id IS NOT NULL) THEN RAISE EXCEPTION "
        "'drain lifecycle reservations before downgrade'; END IF; END $$"
    )
    op.execute("DROP TRIGGER lifecycle_capacity ON runtime.lifecycle_commands")
    op.execute("DROP FUNCTION runtime.track_lifecycle_capacity()")
    op.execute("DROP FUNCTION runtime.backfill_lifecycle_capacity(integer)")
    op.drop_index("ix_lifecycle_unaccounted", "lifecycle_commands", schema="runtime")
    op.drop_constraint(
        "fk_lifecycle_capacity", "lifecycle_commands", schema="runtime", type_="foreignkey"
    )
    op.drop_column("lifecycle_commands", "capacity_reservation_id", schema="runtime")
    op.execute("DROP FUNCTION runtime.reserve_capacity(text,text,text,boolean)")
    op.execute("DROP FUNCTION runtime.release_capacity(text,text)")
