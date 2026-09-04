"""Serialize terminal delivery events per user.

Revision ID: 0003_ordered_terminal_delivery
Revises: 0002_free_chat
Create Date: 2026-09-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_ordered_terminal_delivery"
down_revision = "0002_free_chat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "terminal_delivery_jobs",
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        schema="runtime",
    )
    op.create_check_constraint(
        "ck_terminal_delivery_jobs_last_http_status",
        "terminal_delivery_jobs",
        "last_http_status IS NULL OR last_http_status BETWEEN 100 AND 599",
        schema="runtime",
    )
    op.drop_constraint(
        "ck_terminal_delivery_jobs_status",
        "terminal_delivery_jobs",
        schema="runtime",
        type_="check",
    )
    op.create_check_constraint(
        "ck_terminal_delivery_jobs_status",
        "terminal_delivery_jobs",
        "status IN ('PENDING', 'RUNNING', 'DONE', 'FAILED', 'DEAD')",
        schema="runtime",
    )
    op.execute(
        "UPDATE runtime.terminal_delivery_jobs "
        "SET status = 'PENDING' "
        "WHERE status = 'FAILED' AND next_retry_at IS NOT NULL"
    )
    op.execute(
        "UPDATE runtime.terminal_delivery_jobs "
        "SET status = 'DEAD' "
        "WHERE status = 'FAILED' AND next_retry_at IS NULL"
    )
    op.execute(
        "UPDATE runtime.terminal_delivery_jobs "
        "SET status = 'PENDING', lease_expires_at = NULL "
        "WHERE status = 'RUNNING'"
    )
    op.drop_index(
        "idx_terminal_delivery_jobs_sweep",
        table_name="terminal_delivery_jobs",
        schema="runtime",
    )
    op.create_index(
        "idx_terminal_delivery_jobs_sweep",
        "terminal_delivery_jobs",
        ["status", "next_retry_at", "created_at"],
        schema="runtime",
        postgresql_where=sa.text("status IN ('PENDING','RUNNING','FAILED')"),
    )
    op.create_index(
        "uq_terminal_delivery_running_user",
        "terminal_delivery_jobs",
        ["user_id"],
        unique=True,
        schema="runtime",
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.create_index(
        "idx_terminal_delivery_unresolved_lane",
        "terminal_delivery_jobs",
        ["user_id", "created_at", "event_id"],
        schema="runtime",
        postgresql_where=sa.text("status IN ('PENDING','RUNNING','FAILED')"),
    )


def downgrade() -> None:
    op.drop_index(
        "idx_terminal_delivery_unresolved_lane",
        table_name="terminal_delivery_jobs",
        schema="runtime",
    )
    op.drop_index(
        "uq_terminal_delivery_running_user",
        table_name="terminal_delivery_jobs",
        schema="runtime",
    )
    op.drop_index(
        "idx_terminal_delivery_jobs_sweep",
        table_name="terminal_delivery_jobs",
        schema="runtime",
    )
    op.drop_constraint(
        "ck_terminal_delivery_jobs_status",
        "terminal_delivery_jobs",
        schema="runtime",
        type_="check",
    )
    op.execute(
        "UPDATE runtime.terminal_delivery_jobs "
        "SET status = 'FAILED' "
        "WHERE status = 'DEAD'"
    )
    op.create_check_constraint(
        "ck_terminal_delivery_jobs_status",
        "terminal_delivery_jobs",
        "status IN ('PENDING', 'RUNNING', 'DONE', 'FAILED')",
        schema="runtime",
    )
    op.create_index(
        "idx_terminal_delivery_jobs_sweep",
        "terminal_delivery_jobs",
        ["status", "next_retry_at", "created_at"],
        schema="runtime",
        postgresql_where=sa.text("status <> 'DONE'"),
    )
    op.drop_constraint(
        "ck_terminal_delivery_jobs_last_http_status",
        "terminal_delivery_jobs",
        schema="runtime",
        type_="check",
    )
    op.drop_column("terminal_delivery_jobs", "last_http_status", schema="runtime")
