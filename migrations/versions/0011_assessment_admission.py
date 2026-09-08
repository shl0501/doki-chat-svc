"""Durable admission reservations and shadow policy for assessed turns."""

from pathlib import Path

from alembic import op

revision = "0011_assessment_admission"
down_revision = "0010_generation_terminal_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).parents[1] / "sql" / "0011_assessment_admission.sql").read_text()
    op.get_bind().exec_driver_sql(sql)


def downgrade() -> None:
    # Preserve accepted-work accounting on rollback; drain/project first.
    conn = op.get_bind()
    conn.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    conn.exec_driver_sql(
        "LOCK TABLE runtime.generation_jobs, runtime.chapter_runs, "
        "runtime.assessment_jobs IN ACCESS EXCLUSIVE MODE"
    )
    if conn.exec_driver_sql(
        "SELECT count(*) FROM runtime.assessment_admission_credits WHERE state<>'RELEASED'"
    ).scalar_one():
        raise RuntimeError("cannot drop admission while accepted credits remain")
    conn.exec_driver_sql("""
      DROP TRIGGER generation_assessment_admission ON runtime.generation_jobs;
      DROP TRIGGER assessment_admission_transfer ON runtime.assessment_jobs;
      DROP TRIGGER assessment_admission_release ON runtime.chapter_runs;
      DROP FUNCTION runtime.track_generation_admission();
      DROP FUNCTION runtime.track_assessment_admission();
      DROP FUNCTION runtime.release_assessment_admission();
      DROP FUNCTION runtime.lock_assessment_admission_policy(boolean);
      DROP TABLE runtime.assessment_admission_credits;
      DROP TABLE runtime.assessment_admission_policy_audit;
      DROP TABLE runtime.assessment_admission_policy;
      DROP INDEX runtime.idx_inline_generation_expired_lease;
    """)
