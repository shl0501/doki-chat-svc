"""Policy control and cheap inspection; reservations are transactionally tracked by DB triggers.

Lock order is existing job -> run -> existing credit -> admission-policy row. No policy holder
locks another job/run. Trigger bookkeeping makes rolling old/new API writers count.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from functools import wraps

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from relationship_quest_chat.operations.events import emit_operational_event
from relationship_quest_chat.ports.chapter_run_repository import (
    AdmissionPolicy,
    AssessmentBacklog,
    AssessmentCapacityExceeded,
    validate_audit,
)

from . import schema

_LOG = logging.getLogger(__name__)


def map_admission_error(operation):
    @wraps(operation)
    def mapped(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except DBAPIError as error:
            diagnostic = getattr(getattr(error, "orig", None), "diag", None)
            message = getattr(diagnostic, "message_primary", None)
            reason = {
                "ASSESSMENT_BACKLOG": "backlog_limit",
                "ASSESSMENT_CAPACITY_EXCEEDED": "capacity_limit",
                "ASSESSMENT_CAPACITY_BACKFILL_REQUIRED": "backfill_required",
            }.get(message)
            if getattr(error.orig, "sqlstate", None) == "55P03":
                reason = "sql_lock_timeout"
            if reason is not None:
                emit_operational_event(
                    _LOG, "assessment.admission_rejected", rejectionReason=reason, count=1
                )
            if message == "ASSESSMENT_BACKLOG":
                raise AssessmentBacklog("assessment backlog is full") from error
            if (
                message in {"ASSESSMENT_CAPACITY_EXCEEDED", "ASSESSMENT_CAPACITY_BACKFILL_REQUIRED"}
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
        counts = conn.execute(
            sa.select(schema.capacity_counters.c.scope, schema.capacity_counters.c.used).where(
                schema.capacity_counters.c.scope.in_(
                    ("assessment_state:RESERVED", "assessment_state:ASSESSMENT")
                ),
                schema.capacity_counters.c.used > 0,
            )
        ).all()
        counts = [(scope.split(":", 1)[1], used) for scope, used in counts]
        return {
            "accountingReady": not bool(
                conn.scalar(
                    sa.text(
                        "SELECT EXISTS(SELECT 1 FROM runtime.assessment_admission_credits "
                        "WHERE state<>'RELEASED' AND accounted IS NOT TRUE)"
                    )
                )
            ),
            "outstanding": sum(row[1] for row in counts),
            "byState": dict(counts),
            "mode": p["mode"] if p else "shadow",
            "version": p["version"] if p else 0,
            "shadowRejected": p["shadow_rejected"] if p else 0,
        }


def backfill(engine, *, batch: int = 100) -> int:
    """At most batch credits, each in its own run-before-policy transaction."""
    if not 1 <= batch <= 1000:
        raise ValueError("batch must be 1..1000")
    changed = 0
    for _ in range(batch):
        with engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
            conn.exec_driver_sql("SET LOCAL statement_timeout='2s'")
            count = conn.scalar(sa.text("SELECT runtime.backfill_assessment_capacity()"))
        changed += count
        if not count:
            break
    return changed


def reconcile(engine):
    """Explicit diagnostic only: bounded output/time; never repairs or admits work.

    The policy boundary keeps accepted credit transitions stable while this audit
    aggregates the active partial-index set. Historical RELEASED credits are not
    read. This is deliberately absent from request admission and worker polling.
    """
    with engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL lock_timeout='500ms'")
        conn.exec_driver_sql("SET LOCAL statement_timeout='2s'")
        conn.execute(sa.text("SELECT runtime.lock_assessment_admission_policy()"))
        ready = not conn.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM runtime.assessment_admission_credits "
                "WHERE state<>'RELEASED' AND accounted IS NOT TRUE)"
            )
        )
        mismatches = (
            conn.execute(
                sa.text("""
            WITH active AS MATERIALIZED (
              SELECT run_id,user_id,state FROM runtime.assessment_admission_credits
              WHERE state<>'RELEASED' AND accounted IS TRUE
            ), expected AS (
              SELECT 'assessment' AS scope,count(*) AS used FROM active
              UNION ALL SELECT 'assessment_member:'||user_id,count(*) FROM active GROUP BY user_id
              UNION ALL SELECT 'assessment_run:'||run_id,count(*) FROM active
                WHERE state='ASSESSMENT' GROUP BY run_id
              UNION ALL SELECT 'assessment_state:'||state,count(*) FROM active GROUP BY state
            ), actual AS (
              SELECT scope,used FROM runtime.capacity_counters
              WHERE scope='assessment' OR scope LIKE 'assessment_%'
            )
            SELECT COALESCE(e.scope,a.scope) AS scope,
              COALESCE(e.used,0) AS expected,COALESCE(a.used,0) AS actual
            FROM expected e FULL JOIN actual a USING(scope)
            WHERE COALESCE(e.used,0)<>COALESCE(a.used,0)
            ORDER BY scope LIMIT 21
        """)
            )
            .mappings()
            .all()
        )
        return {
            "accountingReady": ready,
            "consistent": ready and not mismatches,
            "truncated": len(mismatches) > 20,
            "mismatches": [dict(row) for row in mismatches[:20]],
        }
