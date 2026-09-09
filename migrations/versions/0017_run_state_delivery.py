"""Reserve two run-state slots across outstanding durable producers."""

import sqlalchemy as sa
from alembic import op

revision = "0017_run_state_delivery"
down_revision = "0016_session_heads"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.add_column(
        "chapter_runs", sa.Column("control_version", sa.BigInteger, nullable=True), schema="runtime"
    )
    op.create_table(
        "run_state_channels",
        sa.Column("run_id", sa.Text, sa.ForeignKey("runtime.chapter_runs.id"), primary_key=True),
        sa.Column(
            "slot_one",
            sa.Text,
            sa.ForeignKey("runtime.capacity_reservations.reservation_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "slot_two",
            sa.Text,
            sa.ForeignKey("runtime.capacity_reservations.reservation_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("published_version", sa.BigInteger),
        schema="runtime",
    )
    op.create_table(
        "run_state_producers",
        sa.Column(
            "run_id",
            sa.Text,
            sa.ForeignKey("runtime.run_state_channels.run_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("producer_key", sa.Text, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("turn_no", sa.Integer),
        schema="runtime",
    )
    op.create_index(
        "ix_run_state_producers_turn",
        "run_state_producers",
        ["run_id", "kind", "turn_no"],
        schema="runtime",
    )
    op.create_index(
        "ix_run_events_state",
        "run_events",
        ["run_id", "state_version"],
        schema="runtime",
        postgresql_where=sa.text("event_kind='RUN_STATE'"),
    )
    op.execute("""
CREATE FUNCTION runtime.advance_run_control_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.status, NEW.current_turn_no, NEW.assessed_through_turn)
    IS DISTINCT FROM (OLD.status, OLD.current_turn_no, OLD.assessed_through_turn) THEN
   NEW.control_version := COALESCE(OLD.control_version, OLD.state_version) + 1;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER advance_run_control_version BEFORE UPDATE ON runtime.chapter_runs
FOR EACH ROW EXECUTE FUNCTION runtime.advance_run_control_version();
CREATE FUNCTION runtime.advance_lifecycle_control_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' OR NEW.cutoff_turn IS DISTINCT FROM OLD.cutoff_turn THEN
   UPDATE runtime.chapter_runs
   SET control_version=COALESCE(control_version,state_version)+1 WHERE id=NEW.run_id;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER advance_lifecycle_control_version
AFTER INSERT OR UPDATE ON runtime.lifecycle_commands
FOR EACH ROW EXECUTE FUNCTION runtime.advance_lifecycle_control_version();
""")


def downgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.execute(
        "DO $$ BEGIN IF EXISTS(SELECT 1 FROM runtime.run_state_channels) "
        "THEN RAISE EXCEPTION 'cannot downgrade active run-state delivery'; END IF; END $$"
    )
    op.execute("DROP TRIGGER advance_lifecycle_control_version ON runtime.lifecycle_commands")
    op.execute("DROP FUNCTION runtime.advance_lifecycle_control_version()")
    op.execute("DROP TRIGGER advance_run_control_version ON runtime.chapter_runs")
    op.execute("DROP FUNCTION runtime.advance_run_control_version()")
    op.drop_index("ix_run_events_state", table_name="run_events", schema="runtime")
    op.drop_table("run_state_producers", schema="runtime")
    op.drop_table("run_state_channels", schema="runtime")
    op.drop_column("chapter_runs", "control_version", schema="runtime")
