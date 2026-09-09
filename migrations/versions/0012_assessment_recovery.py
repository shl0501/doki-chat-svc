"""Retain assessment retry epochs and immutable operator recovery receipts."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_assessment_recovery"
down_revision = "0011_assessment_admission"
branch_labels = None
depends_on = None


def upgrade():
    for column in [
        sa.Column("retry_started_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("last_failure_kind", sa.Text()),
        sa.Column("input_fingerprint", sa.Text()),
        sa.Column("last_failure_retryable", sa.Boolean()),
    ]:
        op.add_column("assessment_jobs", column, schema="runtime")
    op.execute("""UPDATE runtime.assessment_jobs SET retry_started_at = created_at
                  WHERE claim_version > 0""")
    op.create_table(
        "assessment_recovery_audit",
        sa.Column("recovery_id", sa.Text(), primary_key=True),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("expected_claim_version", sa.Integer(), nullable=False),
        sa.Column("prior_attempts", sa.Integer(), nullable=False),
        sa.Column("prior_failure_kind", sa.Text()),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("input_fingerprint", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id", "turn_no"],
            ["runtime.assessment_jobs.run_id", "runtime.assessment_jobs.turn_no"],
        ),
        sa.CheckConstraint(
            "action IN ('REQUEUE_INFERENCE','PROJECT_SAVED_RESULT')",
            name="ck_assessment_recovery_action",
        ),
        sa.CheckConstraint(
            "input_fingerprint ~ '^[0-9a-f]{64}$'", name="ck_assessment_recovery_fingerprint"
        ),
        sa.CheckConstraint(
            "length(btrim(actor)) > 0 AND length(btrim(reason)) > 0",
            name="ck_assessment_recovery_attribution",
        ),
        sa.CheckConstraint(
            "expected_claim_version > 0 AND prior_attempts >= 0",
            name="ck_assessment_recovery_attempt",
        ),
        schema="runtime",
    )
    op.create_index(
        "idx_assessment_recovery_run",
        "assessment_recovery_audit",
        ["run_id", "turn_no", "created_at"],
        schema="runtime",
    )


def downgrade():
    op.drop_table("assessment_recovery_audit", schema="runtime")
    for name in [
        "last_failure_retryable",
        "input_fingerprint",
        "last_failure_kind",
        "retry_started_at",
    ]:
        op.drop_column("assessment_jobs", name, schema="runtime")
