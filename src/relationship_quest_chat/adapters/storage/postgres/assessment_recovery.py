"""Transactional assessment recovery and durable operator receipts."""

from __future__ import annotations

from dataclasses import asdict

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.ports.chapter_run_repository import (
    AssessmentRecoveryAudit,
    AssessmentRecoveryOutcome,
    AssessmentRecoveryRejected,
    AssessmentRecoveryRequest,
    ChapterRepositoryError,
    ConflictingAssessment,
    StaleAssessmentClaim,
    validate_stored_assessment_result,
)


class AssessmentRecoveryMixin:
    def pin_claimed_assessment_input(
        self,
        run_id: str,
        turn_no: int,
        *,
        claim_version: int,
        input_fingerprint: str,
    ) -> None:
        if len(input_fingerprint) != 64 or any(
            c not in "0123456789abcdef" for c in input_fingerprint
        ):
            raise ChapterRepositoryError("invalid assessment input fingerprint")
        jobs = schema.assessment_jobs
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.select(jobs)
                    .where(
                        jobs.c.run_id == run_id,
                        jobs.c.turn_no == turn_no,
                    )
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise ChapterRepositoryError("assessment job does not exist")
            if (
                row["status"] != "RUNNING"
                or row["claim_version"] != claim_version
                or conn.scalar(
                    sa.select(jobs.c.lease_expires_at > sa.func.clock_timestamp()).where(
                        jobs.c.run_id == run_id,
                        jobs.c.turn_no == turn_no,
                    )
                )
                is not True
            ):
                raise StaleAssessmentClaim("assessment claim is no longer active")
            if (
                row["input_fingerprint"] is not None
                and row["input_fingerprint"] != input_fingerprint
            ):
                raise ConflictingAssessment("assessment input fingerprint changed")
            conn.execute(
                sa.update(jobs)
                .where(
                    jobs.c.run_id == run_id,
                    jobs.c.turn_no == turn_no,
                )
                .values(input_fingerprint=input_fingerprint)
            )

    def recover_assessment(
        self, request: AssessmentRecoveryRequest, *, input_fingerprint: str
    ) -> AssessmentRecoveryOutcome:
        # Pin validation is outside the write transaction: hydration takes aggregate
        # SHARE locks, while projection's lock order is projection -> aggregate -> run.
        persisted = self.load_run(request.run_id)
        jobs, audit = schema.assessment_jobs, schema.assessment_recovery_audit
        projection = schema.assessment_projection_jobs
        with self._engine.begin() as conn:
            # Match inference's job -> projection order. Do not lock the run before
            # projection: a projector needs the public cursor in its transaction.
            job = (
                conn.execute(
                    sa.select(jobs)
                    .where(
                        jobs.c.run_id == request.run_id,
                        jobs.c.turn_no == request.turn_no,
                    )
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if job is None:
                raise AssessmentRecoveryRejected("assessment job does not exist")
            existing = (
                conn.execute(
                    sa.select(audit).where(
                        audit.c.recovery_id == request.recovery_id,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if existing is not None:
                receipt = _audit(existing)
                if receipt.request != request or receipt.input_fingerprint != input_fingerprint:
                    raise AssessmentRecoveryRejected("recovery id already has a different request")
                return receipt.outcome
            if (
                int(job["claim_version"]) != request.expected_claim_version
                or job["status"] == "RUNNING"
            ):
                raise AssessmentRecoveryRejected("attempt changed or is still running")
            conn.execute(
                pg_insert(projection).values(run_id=request.run_id).on_conflict_do_nothing()
            )
            conn.execute(
                sa.select(projection.c.run_id)
                .where(
                    projection.c.run_id == request.run_id,
                )
                .with_for_update()
            ).one()
            run = (
                conn.execute(
                    sa.select(schema.chapter_runs)
                    .where(
                        schema.chapter_runs.c.id == request.run_id,
                    )
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            if run["user_id"] != request.user_id:
                raise AssessmentRecoveryRejected("run owner does not match recovery request")
            if run["status"] not in {"ACTIVE", "RESOLVING"}:
                raise AssessmentRecoveryRejected("run is not active or resolving")
            if (
                job["input_fingerprint"] is not None
                and job["input_fingerprint"] != input_fingerprint
            ):
                raise AssessmentRecoveryRejected("original input fingerprint differs")
            raw = (
                conn.execute(
                    sa.select(schema.assessment_results).where(
                        schema.assessment_results.c.run_id == request.run_id,
                        schema.assessment_results.c.turn_no == request.turn_no,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if raw is not None:
                result = self._stored_assessment_result(raw)
                validate_stored_assessment_result(persisted, result)
                if result.input_fingerprint != input_fingerprint:
                    raise AssessmentRecoveryRejected("saved result input fingerprint differs")
                action = "PROJECT_SAVED_RESULT"
                conn.execute(
                    sa.update(projection)
                    .where(projection.c.run_id == request.run_id)
                    .values(
                        requested_version=projection.c.requested_version + 1,
                        next_retry_at=sa.func.clock_timestamp(),
                        updated_at=sa.func.clock_timestamp(),
                    )
                )
                values = dict(status="DONE", lease_expires_at=None, next_retry_at=None)
            else:
                if job["status"] != "FAILED":
                    raise AssessmentRecoveryRejected("inference is not failed")
                action = "REQUEUE_INFERENCE"
                values = dict(
                    status="PENDING",
                    attempts=0,
                    retry_started_at=None,
                    input_fingerprint=input_fingerprint,
                    claim_version=jobs.c.claim_version + 1,
                    lease_expires_at=None,
                    next_retry_at=None,
                )
            receipt = AssessmentRecoveryAudit(
                request, action, input_fingerprint, job["attempts"], job["last_failure_kind"]
            )
            inserted = conn.execute(
                pg_insert(audit)
                .values(
                    **asdict(request),
                    action=action,
                    input_fingerprint=input_fingerprint,
                    prior_attempts=job["attempts"],
                    prior_failure_kind=job["last_failure_kind"],
                )
                .on_conflict_do_nothing()
                .returning(audit.c.recovery_id)
            ).scalar_one_or_none()
            if inserted is None:
                # A concurrent request reused an id on another job. Roll back all
                # changes, rather than accepting a receipt for a different request.
                raise AssessmentRecoveryRejected("recovery id already has a different request")
            conn.execute(
                sa.update(jobs)
                .where(
                    jobs.c.run_id == request.run_id,
                    jobs.c.turn_no == request.turn_no,
                )
                .values(**values, updated_at=sa.func.clock_timestamp())
            )
            return receipt.outcome

    def assessment_recovery_history(
        self, run_id: str, turn_no: int
    ) -> tuple[AssessmentRecoveryAudit, ...]:
        audit = schema.assessment_recovery_audit
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.select(audit)
                    .where(
                        audit.c.run_id == run_id,
                        audit.c.turn_no == turn_no,
                    )
                    .order_by(audit.c.created_at, audit.c.recovery_id)
                )
                .mappings()
                .all()
            )
        return tuple(_audit(row) for row in rows)


def _audit(row) -> AssessmentRecoveryAudit:
    return AssessmentRecoveryAudit(
        request=AssessmentRecoveryRequest(
            **{
                name: row[name]
                for name in [
                    "recovery_id",
                    "run_id",
                    "turn_no",
                    "user_id",
                    "actor",
                    "reason",
                    "expected_claim_version",
                ]
            }
        ),
        action=row["action"],
        input_fingerprint=row["input_fingerprint"],
        prior_attempts=row["prior_attempts"],
        prior_failure_kind=row["prior_failure_kind"],
    )
