"""Append-only terminal Draft review use cases."""

from __future__ import annotations

from dataclasses import dataclass, replace

from relationship_quest_chat.application.admin.authorization import require_role
from relationship_quest_chat.application.admin.drafts import (
    REVIEW_FROM,
    Clock,
    DraftMutationResult,
    _check_version,
    _clock,
    _draft_metadata,
    _id,
    _validate_identifier,
    _validate_version,
)
from relationship_quest_chat.application.admin.errors import (
    AdminConflict,
    AdminInputInvalid,
    AdminNotFound,
)
from relationship_quest_chat.application.admin.idempotency import (
    IdFactory,
    claim_idempotency,
    complete_idempotency,
    require_idempotency_key,
)
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    DraftState,
    ReviewDecision,
    ReviewRecord,
)
from relationship_quest_chat.ports.admin_control_plane import AdminRepository


@dataclass(frozen=True, slots=True)
class ReviewDraft:
    draft_id: str
    draft_version: int
    decision: ReviewDecision
    reason: str


def _reason(value: object) -> str:
    if not isinstance(value, str):
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    trimmed = value.strip()
    if not 1 <= len(trimmed) <= 500 or "\x00" in trimmed:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return trimmed


class ReviewService:
    def __init__(
        self,
        repository: AdminRepository,
        *,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self._repository = repository
        self._clock = clock
        self._id_factory = id_factory

    def review(self, *, actor: ActorContext, command: ReviewDraft) -> DraftMutationResult:
        require_role(actor.roles, AdminRole.REVIEWER)
        require_idempotency_key(actor)
        _validate_identifier(command.draft_id)
        _validate_version(command.draft_version)
        if not isinstance(command.decision, ReviewDecision):
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        reason = _reason(command.reason)
        now = self._clock()
        payload = {
            "draftVersion": command.draft_version,
            "decision": command.decision.value,
            "reason": reason,
        }
        with self._repository.begin() as tx:
            attempt = claim_idempotency(
                tx,
                actor=actor,
                operation="REVIEW_DRAFT",
                target=command.draft_id,
                payload=payload,
                now=now,
                id_factory=self._id_factory,
            )
            if attempt.replay is not None:
                return DraftMutationResult.from_response(attempt.replay, operation="REVIEW_DRAFT")
            current = tx.draft(command.draft_id, for_update=True)
            if current is None:
                raise AdminNotFound(code="DRAFT_NOT_FOUND")
            _check_version(current, command.draft_version)
            if current.state not in REVIEW_FROM or current.closure_digest is None:
                raise AdminConflict(code="DRAFT_STATE_CONFLICT")
            if tx.review(current.id, current.draft_version) is not None:
                raise AdminConflict(code="DRAFT_REVIEW_CONFLICT")
            review_id = self._id_factory("review")
            review = ReviewRecord(
                id=review_id,
                draft_id=current.id,
                draft_version=current.draft_version,
                decision=command.decision,
                actor_id=actor.actor_id,
                artifact_sha256=current.artifact_sha256,
                closure_digest=current.closure_digest,
                reason=reason,
                created_at=now,
            )
            state = (
                DraftState.APPROVED
                if command.decision is ReviewDecision.APPROVED
                else DraftState.REJECTED
            )
            reviewed = replace(current, state=state, updated_at=now)
            audit_id = self._id_factory("audit")
            result = DraftMutationResult(
                draft_id=reviewed.id,
                draft_version=reviewed.draft_version,
                state=reviewed.state,
                artifact_sha256=reviewed.artifact_sha256,
                closure_digest=reviewed.closure_digest,
                audit_id=audit_id,
                review_id=review.id,
                decision=review.decision,
            )
            tx.insert_review(review)
            tx.update_draft(reviewed, expected_version=current.draft_version)
            metadata = _draft_metadata(reviewed) | {
                "reviewId": review.id,
                "decision": review.decision.value,
            }
            tx.append_audit(
                AuditEvent(
                    id=audit_id,
                    actor_id=actor.actor_id,
                    action=(
                        "DRAFT_APPROVED"
                        if review.decision is ReviewDecision.APPROVED
                        else "DRAFT_REJECTED"
                    ),
                    target_type="DRAFT",
                    target_id=reviewed.id,
                    request_id=actor.request_id,
                    idempotency_key=actor.idempotency_key,
                    metadata=metadata,
                    created_at=now,
                )
            )
            complete_idempotency(
                tx,
                attempt=attempt,
                response_body=result.response_body(operation="REVIEW_DRAFT"),
                status_code=200,
                resource_type="REVIEW",
                resource_id=review.id,
                completed_at=now,
            )
            return result

    def approve(self, *, actor: ActorContext, command: ReviewDraft) -> DraftMutationResult:
        if command.decision is not ReviewDecision.APPROVED:
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        return self.review(actor=actor, command=command)

    def reject(self, *, actor: ActorContext, command: ReviewDraft) -> DraftMutationResult:
        if command.decision is not ReviewDecision.REJECTED:
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        return self.review(actor=actor, command=command)


__all__ = ["ReviewDraft", "ReviewService"]
