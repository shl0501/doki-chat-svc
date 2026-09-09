"""Scalar assessment credit counters with bounded legacy cutover."""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0020_assessment_counters"
down_revision = "0019_capacity_accounting"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    op.add_column("assessment_admission_credits", sa.Column("policy_version", sa.BigInteger),
                  schema="runtime")
    op.add_column(
        "assessment_admission_credits", sa.Column("accounted", sa.Boolean), schema="runtime"
    )
    op.create_index(
        "ix_assessment_unaccounted",
        "assessment_admission_credits",
        ["run_id", "turn_no"],
        schema="runtime",
        postgresql_where=sa.text("state<>'RELEASED' AND accounted IS NOT TRUE"),
    )
    op.get_bind().exec_driver_sql(
        (Path(__file__).parents[1] / "sql" / "0020_assessment_counters.sql").read_text()
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '500ms'")
    op.execute("SET LOCAL statement_timeout = '10s'")
    conn = op.get_bind()
    conn.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
    conn.exec_driver_sql(
        "LOCK TABLE runtime.generation_jobs,runtime.chapter_runs,"
        "runtime.assessment_jobs,runtime.assessment_admission_credits IN ACCESS EXCLUSIVE MODE"
    )
    if conn.scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM runtime.assessment_admission_credits "
            "WHERE state<>'RELEASED')"
        )
    ):
        raise RuntimeError("drain accepted credits before downgrade")
    for trigger, table in (
        ("assessment_credit_accounting", "assessment_admission_credits"),
        ("assessment_credit_mark", "assessment_admission_credits"),
        ("assessment_counter_policy", "assessment_admission_policy"),
    ):
        op.execute(f"DROP TRIGGER {trigger} ON runtime.{table}")
    for function in (
        "account_assessment_credit",
        "mark_assessment_credit_accounted",
        "sync_assessment_counter_policy",
        "backfill_assessment_capacity",
    ):
        op.execute(f"DROP FUNCTION runtime.{function}()")
    original = (Path(__file__).parents[1] / "sql" / "0011_assessment_admission.sql").read_text()
    start = original.index("CREATE FUNCTION runtime.track_generation_admission()")
    stop = original.index("-- Existing accepted work must count", start)
    conn.exec_driver_sql(
        original[start:stop].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")
    )
    op.execute(
        "DELETE FROM runtime.capacity_counters "
        "WHERE scope='assessment' OR scope LIKE 'assessment_%'"
    )
    op.drop_index("ix_assessment_unaccounted", "assessment_admission_credits", schema="runtime")
    op.drop_column("assessment_admission_credits", "accounted", schema="runtime")
    op.drop_column("assessment_admission_credits", "policy_version", schema="runtime")
