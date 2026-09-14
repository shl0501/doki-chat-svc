"""Drop the retired presentation outbox tables (contract step).

`presentation_jobs`와 `turn_outputs`는 inline generation 전환 뒤 어떤 릴리스 코드도 읽거나
쓰지 않았고, `terminal_delivery_jobs`는 terminal delivery outbox가 은퇴한 뒤 같은 처지가
됐다. 스키마 문서는 "한 릴리스 유지 뒤 drop"을 약속했고, 이 리비전이 그 약속이다.

**되돌릴 수 없는 삭제다.** downgrade는 세 표의 **모양만** 되살린다 — 지워진 행은
복원하지 않는다. 과거 리비전(`0003_ordered_terminal_delivery`)이 `terminal_delivery_jobs`를
수정하므로, 그 아래로 내려가려면 표가 다시 있어야 한다. 그래서 downgrade는 0022 head가
가지고 있던 DDL을 그대로 만든다.

Revision ID: 0023_drop_legacy_presentation
Revises: 0022_deferred_lifecycle_capacity
Create Date: 2026-09-14
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0023_drop_legacy_presentation"
down_revision = "0022_deferred_lifecycle_capacity"
branch_labels = None
depends_on = None


def _timestamp(name: str) -> sa.Column:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    # terminal_delivery_jobs가 generation_events를 참조하므로 먼저 지운다. 나머지 둘은
    # generation_jobs·chapter_runs만 참조해 순서가 없다.
    op.drop_table("terminal_delivery_jobs", schema="runtime")
    op.drop_table("turn_outputs", schema="runtime")
    op.drop_table("presentation_jobs", schema="runtime")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout='500ms'")
    op.execute("SET LOCAL statement_timeout='10s'")
    op.create_table(
        "presentation_jobs",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("generation_attempt", sa.Integer(), nullable=False),
        sa.Column("tts_client_id", sa.Text()),
        sa.Column("preset_id", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("claim_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("last_error_code", sa.Text()),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("job_id", name="presentation_jobs_pkey"),
        sa.ForeignKeyConstraint(
            ["job_id"], ["runtime.generation_jobs.job_id"], name="presentation_jobs_job_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runtime.chapter_runs.id"], name="presentation_jobs_run_id_fkey"
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','DONE','FAILED')",
            name="ck_presentation_jobs_status",
        ),
        schema="runtime",
    )
    op.create_index(
        "idx_presentation_jobs_sweep",
        "presentation_jobs",
        ["status", "next_retry_at", "created_at"],
        schema="runtime",
        postgresql_where=sa.text("status <> 'DONE'"),
    )

    op.create_table(
        "turn_outputs",
        sa.Column("turn_output_id", sa.Text(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("segments", JSONB(), nullable=False),
        sa.Column("audio_refs", JSONB(), nullable=False),
        sa.Column("preset_ref", sa.Text()),
        sa.Column("video_ref", sa.Text()),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("turn_output_id", name="turn_outputs_pkey"),
        sa.ForeignKeyConstraint(
            ["job_id"], ["runtime.generation_jobs.job_id"], name="turn_outputs_job_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runtime.chapter_runs.id"], name="turn_outputs_run_id_fkey"
        ),
        sa.UniqueConstraint("job_id", name="turn_outputs_job_id_key"),
        sa.UniqueConstraint("run_id", "turn_no", name="uq_turn_outputs_run_turn"),
        schema="runtime",
    )

    op.create_table(
        "terminal_delivery_jobs",
        sa.Column("event_id", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("client_message_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("generation_attempt", sa.Integer(), nullable=False),
        sa.Column("execution_mode", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("claim_version", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("last_error_code", sa.Text()),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.Column("last_http_status", sa.Integer()),
        sa.PrimaryKeyConstraint("event_id", name="terminal_delivery_jobs_pkey"),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["runtime.generation_events.event_id"],
            name="terminal_delivery_jobs_event_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["runtime.generation_jobs.job_id"],
            name="terminal_delivery_jobs_job_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["runtime.chapter_runs.id"], name="terminal_delivery_jobs_run_id_fkey"
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','DONE','FAILED','DEAD')",
            name="ck_terminal_delivery_jobs_status",
        ),
        sa.CheckConstraint(
            "event_type IN ('output_ready','failed')",
            name="ck_terminal_delivery_jobs_event_type",
        ),
        sa.CheckConstraint(
            "last_http_status IS NULL OR last_http_status BETWEEN 100 AND 599",
            name="ck_terminal_delivery_jobs_last_http_status",
        ),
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
