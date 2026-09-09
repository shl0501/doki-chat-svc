"""Durable lifecycle commands and completion claims."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_lifecycle_commands"
down_revision = "0013_session_aliases"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "lifecycle_commands",
        sa.Column("operation_id", sa.Text(), primary_key=True),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("character_uid", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("command_kind", sa.Text(), nullable=False),
        sa.Column("client_action_id", sa.Text(), nullable=False),
        sa.Column("request_fingerprint", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("cutoff_turn", sa.Integer()),
        sa.Column("result_payload", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column("result_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("result_digest", sa.Text()),
        sa.Column(
            "available_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("claim_token", sa.Uuid(as_uuid=True)),
        sa.Column("claim_until", sa.TIMESTAMP(timezone=True)),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error_code", sa.Text()),
        sa.Column("completion_claim_token", sa.Uuid(as_uuid=True)),
        sa.Column("completion_claim_until", sa.TIMESTAMP(timezone=True)),
        sa.Column("acked_at", sa.TIMESTAMP(timezone=True)),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True)),
        sa.CheckConstraint(
            "state IN ('PENDING','WAITING_ASSESSMENT','SUCCEEDED','FAILED')",
            name="ck_lifecycle_commands_state",
        ),
        sa.CheckConstraint(
            "command_kind IN ('FINALIZE','CLOSE_WITHOUT_SETTLEMENT')",
            name="ck_lifecycle_commands_kind",
        ),
        sa.CheckConstraint(
            "result_payload IS NULL OR octet_length(result_payload::text) <= 16384",
            name="ck_lifecycle_commands_result_payload_size",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["runtime.chapter_runs.id"]),
        sa.UniqueConstraint("run_id", name="uq_lifecycle_commands_run"),
        schema="runtime",
    )
    op.create_index(
        "idx_lifecycle_commands_due",
        "lifecycle_commands",
        ["available_at", "operation_id"],
        schema="runtime",
        postgresql_where=sa.text(
            "state IN ('PENDING','WAITING_ASSESSMENT')"
        ),
    )
    op.create_index(
        "idx_lifecycle_commands_completion_claim",
        "lifecycle_commands",
        ["available_at", "completed_at", "operation_id"],
        schema="runtime",
        postgresql_where=sa.text(
            "state = 'SUCCEEDED' AND acked_at IS NULL"
        ),
    )


def downgrade():
    pending = op.get_bind().execute(
        sa.text(
            "SELECT 1 FROM runtime.lifecycle_commands "
            "WHERE acked_at IS NULL LIMIT 1"
        )
    ).first()
    if pending is not None:
        raise RuntimeError(
            "drain and acknowledge lifecycle commands before downgrade"
        )
    op.drop_table("lifecycle_commands", schema="runtime")
