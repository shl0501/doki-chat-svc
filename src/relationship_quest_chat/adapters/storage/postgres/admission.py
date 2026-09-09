"""Policy control and cheap inspection; reservations are transactionally tracked by DB triggers.

Lock order is existing job -> run -> single admission-policy row. No policy holder
locks another job/run. Trigger bookkeeping makes rolling old/new API writers count.
"""

from __future__ import annotations

from dataclasses import asdict
from functools import wraps

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from relationship_quest_chat.ports.chapter_run_repository import (
    AdmissionPolicy,
    AssessmentCapacityExceeded,
    validate_audit,
)

from . import schema


def map_admission_error(operation):
    @wraps(operation)
    def mapped(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except DBAPIError as error:
            diagnostic = getattr(getattr(error, "orig", None), "diag", None)
            if (
                getattr(diagnostic, "message_primary", None) == "ASSESSMENT_CAPACITY_EXCEEDED"
                or getattr(error.orig, "sqlstate", None) == "55P03"
            ):
                raise AssessmentCapacityExceeded("assessment capacity is full") from error
            raise

    return mapped


def requires_assessment(conn, run_id):
    """Read only the immutable assessment pin; caller owns the run when admitting."""
    return (
        conn.scalar(
            sa.text(
                "SELECT jsonb_typeof(v.payload #> '{splitPromptBundle,assessment}')='object' "
                "FROM runtime.run_content_snapshots p "
                "JOIN content.chapter_versions v ON v.id=p.chapter_version_id "
                "WHERE p.run_id=:run_id"
            ),
            {"run_id": run_id},
        )
        is True
    )


def replaces_legacy(conn, run_id):
    p = schema.assessment_admission_policy
    return bool(
        conn.execute(
            sa.select(p.c.id).where(
                p.c.id == 1,
                p.c.mode == "enforce",
                p.c.enforce_members.contains(
                    sa.func.jsonb_build_array(
                        sa.select(schema.chapter_runs.c.user_id)
                        .where(schema.chapter_runs.c.id == run_id)
                        .scalar_subquery()
                    )
                ),
            )
        ).scalar_one_or_none()
    )


def configure(engine, policy: AdmissionPolicy, *, actor, reason, expected_version):
    validate_audit(actor, reason)
    p = schema.assessment_admission_policy
    with engine.begin() as conn:
        conn.execute(sa.text("SELECT runtime.lock_assessment_admission_policy()"))
        current = conn.execute(sa.select(p.c.version).where(p.c.id == 1)).scalar_one()
        if current != expected_version:
            raise ValueError("admission policy version changed")
        values = asdict(policy)
        values["enforce_members"] = list(policy.enforce_members)
        version = current + 1
        conn.execute(sa.update(p).where(p.c.id == 1).values(**values, version=version))
        conn.execute(
            sa.insert(schema.assessment_admission_policy_audit).values(
                version=version, actor=actor, reason=reason, policy=values
            )
        )
        return version


def snapshot(engine):
    with engine.connect() as conn:
        p = conn.execute(sa.select(schema.assessment_admission_policy)).mappings().one_or_none()
        credits = schema.assessment_admission_credits
        counts = conn.execute(
            sa.select(credits.c.state, sa.func.count())
            .where(credits.c.state != "RELEASED")
            .group_by(credits.c.state)
        ).all()
        return {
            "outstanding": sum(row[1] for row in counts),
            "byState": dict(counts),
            "mode": p["mode"] if p else "shadow",
            "version": p["version"] if p else 0,
            "shadowRejected": p["shadow_rejected"] if p else 0,
        }
