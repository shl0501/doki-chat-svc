"""Settle lifecycle capacity at commit, so admission never holds the counter row."""

from pathlib import Path

from alembic import op

revision = "0022_deferred_lifecycle_capacity"
down_revision = "0021_generation_recovery_index"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.get_bind().exec_driver_sql(
        (Path(__file__).parents[1] / "sql" / "0022_deferred_lifecycle_capacity.sql").read_text()
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    sql = Path(__file__).parents[1] / "sql" / "0022_deferred_lifecycle_capacity_down.sql"
    op.get_bind().exec_driver_sql(sql.read_text())
