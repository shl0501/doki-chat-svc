"""frozen initial chat schema

Revision ID: 0001_chat_schema
Revises:
Create Date: 2026-08-12

This migration is a self-contained historical snapshot. It must never import live
application metadata: later model changes belong to later Alembic revisions.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_chat_schema"
down_revision = None
branch_labels = None
depends_on = None


def _created_at(name: str = "created_at") -> sa.Column:
    return sa.Column(
        name,
        sa.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def _run_fk(*, primary_key: bool = True) -> sa.Column:
    return sa.Column(
        "run_id", sa.Text(), sa.ForeignKey("chapter_runs.id"), primary_key=primary_key
    )


def upgrade() -> None:
    op.create_table(
        "quest_sessions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("character_id", sa.Text(), nullable=False),
        _created_at(),
    )
    op.create_index(
        "idx_quest_sessions_user", "quest_sessions", ["user_id", "character_id"]
    )
    op.create_table(
        "chapter_runs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column(
            "quest_session_id",
            sa.Text(),
            sa.ForeignKey("quest_sessions.id"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("chapter_id", sa.Text(), nullable=False),
        sa.Column("meeting_context", sa.Text()),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("current_turn_no", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("assessed_through_turn", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("state_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("persona_revision", sa.Text(), nullable=False),
        sa.Column("prompt_versions", JSONB(), nullable=False),
        sa.Column("model_configs", JSONB(), nullable=False),
        sa.Column("carryover_from_run_id", sa.Text(), sa.ForeignKey("chapter_runs.id")),
        sa.Column(
            "started_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True)),
        sa.CheckConstraint(
            "status IN ('ACTIVE','RESOLVING','COMPLETED','ABORTED')",
            name="ck_chapter_runs_status",
        ),
    )
    op.create_index("idx_chapter_runs_session", "chapter_runs", ["quest_session_id"])
    op.create_index("idx_chapter_runs_user", "chapter_runs", ["user_id", "status"])
    op.create_index(
        "uq_chapter_runs_open",
        "chapter_runs",
        ["quest_session_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('ACTIVE','RESOLVING')"),
    )
    op.create_table(
        "dialogue_turns",
        _run_fk(),
        sa.Column("turn_no", sa.Integer(), primary_key=True),
        sa.Column("route", sa.Text(), nullable=False),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("character_dialogue", sa.Text(), nullable=False),
        sa.Column("emotion", sa.Text()),
        sa.Column("beat_variant", sa.Text()),
        sa.Column("beat_id", sa.Text()),
        sa.Column("beat_candidate_id", sa.Text()),
        sa.Column("client_message_id", sa.Text()),
        _created_at(),
        sa.CheckConstraint("route IN ('NORMAL','FINAL')", name="ck_dialogue_turns_route"),
    )
    op.create_index(
        "uq_dialogue_turns_client_msg",
        "dialogue_turns",
        ["run_id", "client_message_id"],
        unique=True,
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    )
    op.create_table(
        "turn_assessments",
        _run_fk(),
        sa.Column("turn_no", sa.Integer(), primary_key=True),
        sa.Column("assessor_version", sa.Text(), primary_key=True),
        sa.Column("payload", JSONB(), nullable=False),
        _created_at("received_at"),
    )
    op.create_table(
        "relationship_events",
        _run_fk(),
        sa.Column("turn_no", sa.Integer(), primary_key=True),
        sa.Column("seq", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("axis", sa.Text()),
        sa.Column("delta", sa.SmallInteger()),
        sa.Column("reason", sa.Text()),
        sa.Column("evidence", sa.Text()),
        sa.Column("payload", JSONB()),
        sa.CheckConstraint(
            "kind IN ('IMPACT','FLAG','BLOCKER','TURN')",
            name="ck_relationship_events_kind",
        ),
        sa.CheckConstraint(
            "axis IN ('FAMILIARITY','TRUST','COMFORT','ATTRACTION')",
            name="ck_relationship_events_axis",
        ),
    )
    op.create_table(
        "topic_events",
        _run_fk(),
        sa.Column("turn_no", sa.Integer(), primary_key=True),
        sa.Column("seq", sa.Integer(), primary_key=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
    )
    op.create_table(
        "objective_events",
        _run_fk(),
        sa.Column("seq", sa.Integer(), primary_key=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", JSONB()),
        _created_at(),
    )
    op.create_table(
        "chapter_run_aggregate",
        _run_fk(),
        sa.Column("familiarity", sa.SmallInteger(), nullable=False),
        sa.Column("trust", sa.SmallInteger(), nullable=False),
        sa.Column("comfort", sa.SmallInteger(), nullable=False),
        sa.Column("attraction", sa.SmallInteger(), nullable=False),
        sa.Column("meaningful_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "distinct_positive_reasons",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("flags", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("blockers", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "recent_turn_reasons",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("assessed_through_turn", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_table(
        "final_proposals",
        _run_fk(),
        sa.Column("proposal_turn_no", sa.Integer(), nullable=False),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("router_evidence", sa.Text()),
        _created_at(),
    )
    op.create_table(
        "settlements",
        _run_fk(),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("character_act", sa.Text(), nullable=False),
        sa.Column("hold_reason", sa.Text()),
        sa.Column("axes_snapshot", JSONB(), nullable=False),
        sa.Column("decision_digest", sa.Text(), nullable=False),
        sa.Column("rules_version", sa.Text(), nullable=False),
        sa.Column("metrics_version", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        _created_at("settled_at"),
        sa.CheckConstraint("outcome IN ('PASS','HOLD','FAIL')", name="ck_settlements_outcome"),
    )
    op.create_table(
        "assessment_jobs",
        _run_fk(),
        sa.Column("turn_no", sa.Integer(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.TIMESTAMP(timezone=True)),
        sa.Column("lease_expires_at", sa.TIMESTAMP(timezone=True)),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('PENDING','RUNNING','DONE','FAILED')",
            name="ck_assessment_jobs_status",
        ),
    )
    op.create_index(
        "idx_assessment_jobs_sweep",
        "assessment_jobs",
        ["status", "next_retry_at"],
        postgresql_where=sa.text("status <> 'DONE'"),
    )


def downgrade() -> None:
    for table in (
        "assessment_jobs",
        "settlements",
        "final_proposals",
        "chapter_run_aggregate",
        "objective_events",
        "topic_events",
        "relationship_events",
        "turn_assessments",
        "dialogue_turns",
        "chapter_runs",
        "quest_sessions",
    ):
        op.drop_table(table)
