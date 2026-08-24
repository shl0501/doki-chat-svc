"""Authorized content promotion, verification, and PENDING reconciliation."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from relationship_quest_chat.application.admin.artifacts import (
    CharacterPackArtifactValidator,
    ValidatedCharacterPackArtifact,
)
from relationship_quest_chat.application.admin.authorization import authorize_promotion
from relationship_quest_chat.application.admin.drafts import (
    Clock,
    _check_version,
    _clock,
    _id,
    _validate_identifier,
    _validate_version,
)
from relationship_quest_chat.application.admin.errors import (
    AdminAuthenticationFailed,
    AdminConflict,
    AdminDependencyUnavailable,
    AdminError,
    AdminForbidden,
    AdminInputInvalid,
    AdminNotFound,
    CharacterPackInvalid,
)
from relationship_quest_chat.application.admin.idempotency import (
    IdempotencyAttempt,
    IdFactory,
    complete_idempotency,
    request_fingerprint,
    require_idempotency_key,
)
from relationship_quest_chat.domain.admin_control_plane import (
    ActorContext,
    AdminRole,
    AuditEvent,
    DraftRecord,
    DraftState,
    IdempotencyRecord,
    PrincipalStatus,
    PromotionRecord,
    PromotionState,
    ReviewDecision,
    ReviewRecord,
    SafeJsonObject,
    VerifyStatus,
)
from relationship_quest_chat.ports.admin_control_plane import (
    AdminPublicationSession,
    AdminRepository,
    AdminTransaction,
)
from relationship_quest_chat.ports.content_publication import (
    ContentPublicationGateway,
    PublicationHeadConflict,
    VerificationFinding,
)

_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")

# Mutable PostgreSQL row-lock order for every promotion transaction:
#
#   authorization (principal/role, then Draft/review) -> idempotency -> promotion
#
# Transactions that do not need authorization may start at the idempotency suffix. No transaction
# may return to an earlier class after acquiring a later one; same-key retry/fence concurrency
# depends on this order.


@dataclass(frozen=True, slots=True)
class PromoteDraft:
    draft_id: str
    draft_version: int
    expected_release_id: str
    source_environment: str | None
    source_release_id: str | None


@dataclass(frozen=True, slots=True)
class _PromotionAttempt:
    idempotency: IdempotencyRecord
    promotion: PromotionRecord
    artifact_uri: str
    quest_revision: str
    request_id: str
    recovering: bool


@dataclass(frozen=True, slots=True)
class _PublicationFence:
    promotion: PromotionRecord
    terminal: bool
    recovering_publication: bool = False
    error: AdminError | None = None


class _RollbackPromotionReplayPreflight(Exception):
    """Rollback a read/claim preflight that found no replayable terminal result."""


def _release_id(value: object) -> str:
    if not isinstance(value, str) or _RELEASE_ID.fullmatch(value) is None:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return value


def _validate_lineage(*, environment: str, command: PromoteDraft) -> None:
    source_environment = command.source_environment
    source_release_id = command.source_release_id
    if environment == "production":
        if (
            not isinstance(source_environment, str)
            or source_environment == "production"
            or source_environment != source_environment.strip()
        ):
            raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
        _validate_identifier(source_environment)
        _release_id(source_release_id)
        return
    if source_environment is not None or source_release_id is not None:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")


def _payload(command: PromoteDraft) -> dict[str, object]:
    return {
        "draftVersion": command.draft_version,
        "expectedReleaseId": command.expected_release_id,
        "sourceEnvironment": command.source_environment,
        "sourceReleaseId": command.source_release_id,
    }


def _required_publisher_role(environment: str) -> AdminRole:
    return AdminRole.PRODUCTION_PUBLISHER if environment == "production" else AdminRole.PROMOTER


def _lock_active_role(
    tx: AdminTransaction,
    *,
    actor_id: str,
    role: AdminRole,
) -> None:
    principal = tx.principal(actor_id, for_update=True)
    if principal is None or principal.status is not PrincipalStatus.ACTIVE:
        raise AdminAuthenticationFailed(code="ADMIN_AUTHENTICATION_FAILED")
    if tx.active_role_binding(actor_id, role, for_update=True) is None:
        raise AdminForbidden(code="ADMIN_FORBIDDEN")


def _locked_approval(
    tx: AdminTransaction,
    *,
    draft_id: str,
    draft_version: int,
) -> tuple[DraftRecord, ReviewRecord]:
    draft = tx.draft(draft_id, for_update=True)
    if draft is None:
        raise AdminNotFound(code="DRAFT_NOT_FOUND")
    _check_version(draft, draft_version)
    if draft.state is not DraftState.APPROVED or draft.closure_digest is None:
        raise AdminConflict(code="DRAFT_STATE_CONFLICT")
    review = tx.review(draft.id, draft.draft_version)
    if review is None or review.decision is not ReviewDecision.APPROVED:
        raise AdminConflict(code="DRAFT_REVIEW_CONFLICT")
    if (
        review.artifact_sha256 != draft.artifact_sha256
        or review.closure_digest != draft.closure_digest
    ):
        raise AdminConflict(code="APPROVED_FINGERPRINT_CONFLICT")
    return draft, review


def _authorize_locked_approval(
    tx: AdminTransaction,
    *,
    actor: ActorContext,
    environment: str,
    draft_id: str,
    draft_version: int,
) -> tuple[DraftRecord, ReviewRecord]:
    role = _required_publisher_role(environment)
    _lock_active_role(tx, actor_id=actor.actor_id, role=role)
    draft, review = _locked_approval(
        tx,
        draft_id=draft_id,
        draft_version=draft_version,
    )
    _lock_active_role(tx, actor_id=review.actor_id, role=AdminRole.REVIEWER)
    authorize_promotion(
        roles=frozenset({role}),
        environment=environment,
        actor_id=actor.actor_id,
        review_actor_id=review.actor_id,
    )
    return draft, review


def _promotion_response(promotion: PromotionRecord) -> dict[str, object]:
    return {
        "promotionId": promotion.id,
        "state": promotion.state.value,
        "environment": promotion.environment,
        "sourceEnvironment": promotion.source_environment,
        "sourceReleaseId": promotion.source_release_id,
        "targetReleaseId": promotion.target_release_id,
        "artifactSha256": promotion.artifact_sha256,
        "closureDigest": promotion.closure_digest,
        "verifyStatus": (
            promotion.verify_status.value if promotion.verify_status is not None else None
        ),
        "errorCode": promotion.error_code,
    }


def _error_status(error: AdminError) -> int:
    if isinstance(error, AdminAuthenticationFailed):
        return 401
    if isinstance(error, AdminForbidden):
        return 403
    if isinstance(error, AdminNotFound):
        return 404
    if isinstance(error, AdminConflict):
        return 409
    if isinstance(error, AdminInputInvalid | CharacterPackInvalid):
        return 422
    return 503


def _error_response(error: AdminError) -> dict[str, object]:
    bounded: dict[str, object] = {"code": error.code}
    if error.metadata:
        bounded["metadata"] = dict(error.metadata)
    return {"error": bounded, "statusCode": _error_status(error)}


def _replayed_error(response: SafeJsonObject) -> AdminError | None:
    raw_error = response.get("error")
    if not isinstance(raw_error, Mapping):
        return None
    code = str(raw_error["code"])
    raw_metadata = raw_error.get("metadata")
    metadata = dict(raw_metadata) if isinstance(raw_metadata, Mapping) else None
    status = response.get("statusCode")
    error_type: type[AdminError]
    if status == 401:
        error_type = AdminAuthenticationFailed
    elif status == 403:
        error_type = AdminForbidden
    elif status == 404:
        error_type = AdminNotFound
    elif status == 409:
        error_type = AdminConflict
    elif status == 422 and code == "CHARACTER_PACK_INVALID":
        error_type = CharacterPackInvalid
    elif status == 422:
        error_type = AdminInputInvalid
    else:
        error_type = AdminDependencyUnavailable
    return error_type(code=code, metadata=metadata)


class PromotionService:
    def __init__(
        self,
        repository: AdminRepository,
        artifact_validator: CharacterPackArtifactValidator,
        publication_gateway: ContentPublicationGateway,
        *,
        environment: str,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self._repository = repository
        self._artifact_validator = artifact_validator
        self._publication_gateway = publication_gateway
        self._environment = environment
        self._clock = clock
        self._id_factory = id_factory

    def promote(self, *, actor: ActorContext, command: PromoteDraft) -> PromotionRecord:
        require_idempotency_key(actor)
        _validate_identifier(command.draft_id)
        _validate_version(command.draft_version)
        _release_id(command.expected_release_id)
        _validate_identifier(self._environment)
        _validate_lineage(environment=self._environment, command=command)

        attempt = self._claim_or_replay(actor=actor, command=command)
        if isinstance(attempt, PromotionRecord):
            return attempt
        promotion = attempt.promotion
        try:
            with self._repository.publication_session(promotion.id) as publication:
                ownership = self._reload_publication_state(
                    publication=publication,
                    attempt=attempt,
                )
                if ownership.terminal:
                    return ownership.promotion
                publication_started = ownership.recovering_publication
                try:
                    with self._artifact_validator.validate(
                        reference=attempt.artifact_uri,
                        expected_sha256=promotion.artifact_sha256,
                        quest_revision=attempt.quest_revision,
                    ) as validated:
                        fence = self._publication_fence(
                            publication=publication,
                            actor=actor,
                            attempt=attempt,
                            validated=validated,
                        )
                        if fence.terminal:
                            terminal, error = fence.promotion, fence.error
                        elif fence.error is None:
                            (
                                target_release_id,
                                findings,
                                superseded,
                                external_error,
                                may_finalize_error,
                            ) = self._publish_or_reconcile(
                                recovering_publication=fence.recovering_publication,
                                promotion=fence.promotion,
                                validated=validated,
                            )
                            terminal, error = self._finalize_external_result(
                                publication=publication,
                                attempt=attempt,
                                fenced=fence.promotion,
                                target_release_id=target_release_id,
                                findings=findings,
                                superseded=superseded,
                                error=external_error,
                                may_finalize_error=may_finalize_error,
                            )
                        else:
                            terminal, error = fence.promotion, fence.error
                except AdminError as error:
                    if not publication_started:
                        self._terminalize_error(
                            publication=publication,
                            attempt=attempt,
                            error=error,
                        )
                    raise
                except Exception:
                    error = AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE")
                    if not publication_started:
                        self._terminalize_error(
                            publication=publication,
                            attempt=attempt,
                            error=error,
                        )
                    raise error from None
        except AdminError:
            raise
        except Exception:
            raise AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE") from None
        if error is not None:
            raise error
        return terminal

    def _claim_or_replay(
        self,
        *,
        actor: ActorContext,
        command: PromoteDraft,
    ) -> _PromotionAttempt | PromotionRecord:
        now = self._clock()
        key = require_idempotency_key(actor)
        promotion_id = self._id_factory("promotion")
        candidate = IdempotencyRecord(
            id=self._id_factory("idem"),
            actor_id=actor.actor_id,
            operation="PROMOTE_DRAFT",
            idempotency_key=key,
            request_hash=request_fingerprint(
                "PROMOTE_DRAFT",
                actor.actor_id,
                command.draft_id,
                _payload(command),
            ),
            state="IN_PROGRESS",
            resource_type="PROMOTION",
            resource_id=promotion_id,
            created_at=now,
        )
        try:
            with self._repository.begin() as tx:
                principal = tx.principal(actor.actor_id, for_update=True)
                if principal is None or principal.status is not PrincipalStatus.ACTIVE:
                    raise AdminAuthenticationFailed(code="ADMIN_AUTHENTICATION_FAILED")
                completed = tx.claim_idempotency(candidate)
                if (
                    completed is None
                    or completed.request_hash != candidate.request_hash
                    or completed.state != "COMPLETED"
                    or completed.response_body is None
                    or completed.resource_type != "PROMOTION"
                    or completed.resource_id is None
                ):
                    raise _RollbackPromotionReplayPreflight
                promotion = tx.promotion(completed.resource_id, for_update=True)
                if promotion is None:
                    raise _RollbackPromotionReplayPreflight
                replayed_error = _replayed_error(completed.response_body)
                if replayed_error is not None:
                    raise replayed_error
                return promotion
        except _RollbackPromotionReplayPreflight:
            pass

        with self._repository.begin() as tx:
            draft, review = _authorize_locked_approval(
                tx,
                actor=actor,
                environment=self._environment,
                draft_id=command.draft_id,
                draft_version=command.draft_version,
            )
            existing = tx.claim_idempotency(candidate)
            if existing is not None:
                if existing.request_hash != candidate.request_hash:
                    raise AdminConflict(code="IDEMPOTENCY_KEY_REUSED")
                if existing.resource_id is None:
                    raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
                promotion = tx.promotion(existing.resource_id, for_update=True)
                if promotion is None:
                    raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
                if existing.state == "COMPLETED" and existing.response_body is not None:
                    replayed_error = _replayed_error(existing.response_body)
                    if replayed_error is not None:
                        raise replayed_error
                    return promotion
                if existing.state != "IN_PROGRESS" or promotion.state is not PromotionState.PENDING:
                    raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
                self._check_request_intent(
                    promotion=promotion,
                    actor=actor,
                    command=command,
                )
                self._check_intent(promotion=promotion, draft=draft, review=review)
                return _PromotionAttempt(
                    idempotency=existing,
                    promotion=promotion,
                    artifact_uri=draft.artifact_uri,
                    quest_revision=draft.quest_revision,
                    request_id=actor.request_id,
                    recovering=True,
                )

            promotion = PromotionRecord(
                id=promotion_id,
                draft_id=draft.id,
                draft_version=draft.draft_version,
                environment=self._environment,
                state=PromotionState.PENDING,
                actor_id=actor.actor_id,
                review_id=review.id,
                artifact_sha256=draft.artifact_sha256,
                closure_digest=draft.closure_digest or "",
                expected_release_id=command.expected_release_id,
                source_environment=command.source_environment,
                source_release_id=command.source_release_id,
                created_at=now,
            )
            tx.insert_promotion(promotion)
            tx.append_audit(
                AuditEvent(
                    id=self._id_factory("audit"),
                    actor_id=actor.actor_id,
                    action="PROMOTION_INTENT",
                    target_type="PROMOTION",
                    target_id=promotion.id,
                    request_id=actor.request_id,
                    idempotency_key=key,
                    metadata={
                        "promotionId": promotion.id,
                        "draftId": promotion.draft_id,
                        "draftVersion": promotion.draft_version,
                        "reviewId": promotion.review_id,
                        "artifactSha256": promotion.artifact_sha256,
                        "closureDigest": promotion.closure_digest,
                        "environment": promotion.environment,
                        "expectedReleaseId": promotion.expected_release_id,
                        "sourceEnvironment": promotion.source_environment,
                        "sourceReleaseId": promotion.source_release_id,
                    },
                    created_at=now,
                )
            )
            return _PromotionAttempt(
                idempotency=candidate,
                promotion=promotion,
                artifact_uri=draft.artifact_uri,
                quest_revision=draft.quest_revision,
                request_id=actor.request_id,
                recovering=False,
            )

    @staticmethod
    def _check_intent(
        *,
        promotion: PromotionRecord,
        draft: DraftRecord,
        review: ReviewRecord,
        expected_promotion: PromotionRecord | None = None,
    ) -> None:
        if expected_promotion is not None:
            PromotionService._check_promotion_snapshot(
                promotion=promotion,
                expected_promotion=expected_promotion,
            )
        if (
            promotion.draft_id != draft.id
            or promotion.draft_version != draft.draft_version
            or promotion.review_id != review.id
            or promotion.artifact_sha256 != draft.artifact_sha256
            or promotion.closure_digest != draft.closure_digest
        ):
            raise AdminConflict(code="APPROVED_FINGERPRINT_CONFLICT")

    @staticmethod
    def _check_promotion_snapshot(
        *,
        promotion: PromotionRecord,
        expected_promotion: PromotionRecord,
    ) -> None:
        if (
            promotion.id,
            promotion.draft_id,
            promotion.draft_version,
            promotion.environment,
            promotion.actor_id,
            promotion.review_id,
            promotion.artifact_sha256,
            promotion.closure_digest,
            promotion.expected_release_id,
            promotion.source_environment,
            promotion.source_release_id,
        ) != (
            expected_promotion.id,
            expected_promotion.draft_id,
            expected_promotion.draft_version,
            expected_promotion.environment,
            expected_promotion.actor_id,
            expected_promotion.review_id,
            expected_promotion.artifact_sha256,
            expected_promotion.closure_digest,
            expected_promotion.expected_release_id,
            expected_promotion.source_environment,
            expected_promotion.source_release_id,
        ):
            raise AdminConflict(code="PROMOTION_INTENT_CONFLICT")

    def _check_request_intent(
        self,
        *,
        promotion: PromotionRecord,
        actor: ActorContext,
        command: PromoteDraft,
    ) -> None:
        if (
            promotion.environment != self._environment
            or promotion.actor_id != actor.actor_id
            or promotion.draft_id != command.draft_id
            or promotion.draft_version != command.draft_version
            or promotion.expected_release_id != command.expected_release_id
            or promotion.source_environment != command.source_environment
            or promotion.source_release_id != command.source_release_id
        ):
            raise AdminConflict(code="PROMOTION_INTENT_CONFLICT")

    def _locked_attempt_idempotency(
        self,
        tx: AdminTransaction,
        *,
        attempt: _PromotionAttempt,
        promotion_id: str,
    ) -> IdempotencyRecord:
        existing = tx.claim_idempotency(attempt.idempotency)
        if existing is None:
            raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
        if (
            existing.id != attempt.idempotency.id
            or existing.request_hash != attempt.idempotency.request_hash
            or existing.resource_type != "PROMOTION"
            or existing.resource_id != promotion_id
        ):
            raise AdminConflict(code="PROMOTION_INTENT_CONFLICT")
        return existing

    @staticmethod
    def _replay_terminal(
        *,
        idempotency: IdempotencyRecord,
        promotion: PromotionRecord,
    ) -> PromotionRecord:
        if idempotency.state != "COMPLETED" or idempotency.response_body is None:
            raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
        replayed_error = _replayed_error(idempotency.response_body)
        if replayed_error is not None:
            raise replayed_error
        return promotion

    def _reload_publication_state(
        self,
        *,
        publication: AdminPublicationSession,
        attempt: _PromotionAttempt,
    ) -> _PublicationFence:
        with publication.begin() as tx:
            idempotency = self._locked_attempt_idempotency(
                tx,
                attempt=attempt,
                promotion_id=attempt.promotion.id,
            )
            current = tx.promotion(attempt.promotion.id, for_update=True)
            if current is None:
                raise AdminNotFound(code="PROMOTION_NOT_FOUND")
            if current.state is not PromotionState.PENDING:
                return _PublicationFence(
                    promotion=self._replay_terminal(
                        idempotency=idempotency,
                        promotion=current,
                    ),
                    terminal=True,
                )
            if idempotency.state != "IN_PROGRESS":
                raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
            return _PublicationFence(
                promotion=current,
                terminal=False,
                recovering_publication=tx.promotion_publication_started(current.id),
            )

    def _publication_fence(
        self,
        *,
        publication: AdminPublicationSession,
        actor: ActorContext,
        attempt: _PromotionAttempt,
        validated: ValidatedCharacterPackArtifact,
    ) -> _PublicationFence:
        with publication.begin() as tx:
            draft: DraftRecord | None = None
            review: ReviewRecord | None = None
            authorization_error: AdminError | None = None
            try:
                draft, review = _authorize_locked_approval(
                    tx,
                    actor=actor,
                    environment=self._environment,
                    draft_id=attempt.promotion.draft_id,
                    draft_version=attempt.promotion.draft_version,
                )
            except AdminError as error:
                authorization_error = error
            idempotency = self._locked_attempt_idempotency(
                tx,
                attempt=attempt,
                promotion_id=attempt.promotion.id,
            )
            current = tx.promotion(attempt.promotion.id, for_update=True)
            if current is None:
                raise AdminNotFound(code="PROMOTION_NOT_FOUND")
            if current.state is not PromotionState.PENDING:
                return _PublicationFence(
                    promotion=self._replay_terminal(
                        idempotency=idempotency,
                        promotion=current,
                    ),
                    terminal=True,
                )
            if idempotency.state != "IN_PROGRESS":
                raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
            if authorization_error is not None:
                terminal, bounded_error = self._complete_error(
                    tx,
                    attempt=attempt,
                    promotion=current,
                    error=authorization_error,
                )
                return _PublicationFence(
                    promotion=terminal,
                    terminal=True,
                    error=bounded_error,
                )
            try:
                assert draft is not None
                assert review is not None
                self._check_intent(
                    promotion=current,
                    draft=draft,
                    review=review,
                    expected_promotion=attempt.promotion,
                )
                if validated.artifact_sha256 != current.artifact_sha256:
                    raise AdminConflict(
                        code="ARTIFACT_DIGEST_CONFLICT",
                        metadata={
                            "expectedArtifactSha256": current.artifact_sha256,
                            "currentArtifactSha256": validated.artifact_sha256,
                        },
                    )
                if validated.closure.closure_digest != current.closure_digest:
                    raise AdminConflict(code="APPROVED_FINGERPRINT_CONFLICT")
            except AdminError as error:
                terminal, bounded_error = self._complete_error(
                    tx,
                    attempt=attempt,
                    promotion=current,
                    error=error,
                )
                return _PublicationFence(
                    promotion=terminal,
                    terminal=True,
                    error=bounded_error,
                )
            recovering_publication = tx.promotion_publication_started(current.id)
            if not recovering_publication:
                tx.append_audit(
                    AuditEvent(
                        id=self._id_factory("audit"),
                        actor_id=current.actor_id,
                        action="PROMOTION_PUBLICATION_STARTED",
                        target_type="PROMOTION",
                        target_id=current.id,
                        request_id=attempt.request_id,
                        idempotency_key=attempt.idempotency.idempotency_key,
                        metadata={
                            "promotionId": current.id,
                            "expectedReleaseId": current.expected_release_id,
                        },
                        created_at=self._clock(),
                    )
                )
            return _PublicationFence(
                promotion=current,
                terminal=False,
                recovering_publication=recovering_publication,
            )

    def _publish_or_reconcile(
        self,
        *,
        recovering_publication: bool,
        promotion: PromotionRecord,
        validated: ValidatedCharacterPackArtifact,
    ) -> tuple[
        str | None,
        tuple[VerificationFinding, ...],
        bool,
        AdminError | None,
        bool,
    ]:
        target_release_id: str | None = None
        try:
            if recovering_publication:
                head = self._publication_gateway.current_head()
                if head != promotion.expected_release_id:
                    reconciled = self._publication_gateway.reconcile_successor(
                        loaded_tree=validated.loaded_tree,
                        expected_release_id=promotion.expected_release_id,
                    )
                    if reconciled is None:
                        return (
                            None,
                            (),
                            False,
                            AdminConflict(
                                code="CONTENT_RELEASE_HEAD_CONFLICT",
                                metadata={
                                    "expectedReleaseId": promotion.expected_release_id,
                                    "currentReleaseId": head,
                                },
                            ),
                            True,
                        )
                    if not reconciled.is_current:
                        return reconciled.release_id, (), True, None, True
                    target_release_id = reconciled.release_id
                else:
                    target_release_id = self._publication_gateway.publish(
                        data_dir=validated.data_dir,
                        expected_release_id=promotion.expected_release_id,
                    ).release_id
            else:
                target_release_id = self._publication_gateway.publish(
                    data_dir=validated.data_dir,
                    expected_release_id=promotion.expected_release_id,
                ).release_id

            try:
                findings = self._publication_gateway.verify(data_dir=validated.data_dir)
            except Exception:
                return (
                    target_release_id,
                    (),
                    False,
                    AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE"),
                    False,
                )
            if (
                recovering_publication
                and self._publication_gateway.current_head() != target_release_id
            ):
                return target_release_id, findings, True, None, True
            return target_release_id, findings, False, None, True
        except PublicationHeadConflict as conflict:
            if not recovering_publication:
                return (
                    None,
                    (),
                    False,
                    AdminConflict(
                        code="CONTENT_RELEASE_HEAD_CONFLICT",
                        metadata={
                            "expectedReleaseId": conflict.expected_release_id,
                            "currentReleaseId": conflict.current_release_id,
                        },
                    ),
                    True,
                )
            try:
                reconciled = self._publication_gateway.reconcile_successor(
                    loaded_tree=validated.loaded_tree,
                    expected_release_id=promotion.expected_release_id,
                )
                if reconciled is None:
                    return (
                        None,
                        (),
                        False,
                        AdminConflict(
                            code="CONTENT_RELEASE_HEAD_CONFLICT",
                            metadata={
                                "expectedReleaseId": conflict.expected_release_id,
                                "currentReleaseId": conflict.current_release_id,
                            },
                        ),
                        True,
                    )
                if not reconciled.is_current:
                    return reconciled.release_id, (), True, None, True
                target_release_id = reconciled.release_id
                findings = self._publication_gateway.verify(data_dir=validated.data_dir)
                if self._publication_gateway.current_head() != target_release_id:
                    return target_release_id, findings, True, None, True
                return target_release_id, findings, False, None, True
            except Exception:
                return (
                    target_release_id,
                    (),
                    False,
                    AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE"),
                    False,
                )
        except Exception:
            return (
                target_release_id,
                (),
                False,
                AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE"),
                False,
            )

    def _finalize_external_result(
        self,
        *,
        publication: AdminPublicationSession,
        attempt: _PromotionAttempt,
        fenced: PromotionRecord,
        target_release_id: str | None,
        findings: tuple[VerificationFinding, ...],
        superseded: bool,
        error: AdminError | None,
        may_finalize_error: bool,
    ) -> tuple[PromotionRecord, AdminError | None]:
        with publication.begin() as tx:
            idempotency = self._locked_attempt_idempotency(
                tx,
                attempt=attempt,
                promotion_id=fenced.id,
            )
            current = tx.promotion(fenced.id, for_update=True)
            if current is None:
                raise AdminNotFound(code="PROMOTION_NOT_FOUND")
            if current.state is not PromotionState.PENDING:
                return self._replay_terminal(
                    idempotency=idempotency,
                    promotion=current,
                ), None
            try:
                if idempotency.state != "IN_PROGRESS":
                    raise AdminConflict(code="IDEMPOTENCY_IN_PROGRESS")
                self._check_promotion_snapshot(
                    promotion=current,
                    expected_promotion=fenced,
                )
            except AdminError as fencing_error:
                return self._complete_error(
                    tx,
                    attempt=attempt,
                    promotion=current,
                    error=fencing_error,
                )
            if error is not None:
                if not may_finalize_error:
                    return current, error
                return self._complete_error(
                    tx,
                    attempt=attempt,
                    promotion=current,
                    error=error,
                    target_release_id=target_release_id,
                )
            if superseded:
                terminal = replace(
                    current,
                    state=PromotionState.FAILED,
                    target_release_id=target_release_id,
                    verify_status=VerifyStatus.FAILED,
                    error_code="VERIFY_SUPERSEDED_BEFORE_RECOVERY",
                    completed_at=self._clock(),
                )
                self._complete_success(tx, attempt=attempt, terminal=terminal)
                return terminal, None
            terminal = replace(
                current,
                state=(PromotionState.FAILED if findings else PromotionState.PUBLISHED),
                target_release_id=target_release_id,
                verify_status=(VerifyStatus.FAILED if findings else VerifyStatus.PASSED),
                error_code="CONTENT_VERIFY_FAILED" if findings else None,
                completed_at=self._clock(),
            )
            self._complete_success(tx, attempt=attempt, terminal=terminal)
            return terminal, None

    def _complete_success(
        self,
        tx: AdminTransaction,
        *,
        attempt: _PromotionAttempt,
        terminal: PromotionRecord,
    ) -> None:
        tx.complete_promotion(terminal)
        action = (
            "PROMOTION_PUBLISHED"
            if terminal.state is PromotionState.PUBLISHED
            else "PROMOTION_FAILED"
        )
        metadata: dict[str, object]
        if action == "PROMOTION_PUBLISHED":
            metadata = {
                "promotionId": terminal.id,
                "targetReleaseId": terminal.target_release_id,
                "verifyStatus": terminal.verify_status.value,
            }
        else:
            metadata = {
                "promotionId": terminal.id,
                "targetReleaseId": terminal.target_release_id,
                "errorCode": terminal.error_code,
            }
        tx.append_audit(
            AuditEvent(
                id=self._id_factory("audit"),
                actor_id=terminal.actor_id,
                action=action,
                target_type="PROMOTION",
                target_id=terminal.id,
                request_id=attempt.request_id,
                idempotency_key=attempt.idempotency.idempotency_key,
                metadata=metadata,
                created_at=terminal.completed_at or self._clock(),
            )
        )
        complete_idempotency(
            tx,
            attempt=IdempotencyAttempt(record=attempt.idempotency),
            response_body=_promotion_response(terminal),
            status_code=200,
            resource_type="PROMOTION",
            resource_id=terminal.id,
            completed_at=terminal.completed_at or self._clock(),
        )

    def _complete_error(
        self,
        tx: AdminTransaction,
        *,
        attempt: _PromotionAttempt,
        promotion: PromotionRecord,
        error: AdminError,
        target_release_id: str | None = None,
    ) -> tuple[PromotionRecord, AdminError]:
        state = (
            PromotionState.CONFLICT if isinstance(error, AdminConflict) else PromotionState.FAILED
        )
        terminal = replace(
            promotion,
            state=state,
            target_release_id=target_release_id,
            error_code=error.code,
            completed_at=self._clock(),
        )
        tx.complete_promotion(terminal)
        action = "PROMOTION_CONFLICTED" if state is PromotionState.CONFLICT else "PROMOTION_FAILED"
        metadata = (
            {
                "promotionId": terminal.id,
                "expectedReleaseId": terminal.expected_release_id,
                "targetReleaseId": terminal.target_release_id,
                "errorCode": terminal.error_code,
            }
            if action == "PROMOTION_CONFLICTED"
            else {
                "promotionId": terminal.id,
                "targetReleaseId": terminal.target_release_id,
                "errorCode": terminal.error_code,
            }
        )
        tx.append_audit(
            AuditEvent(
                id=self._id_factory("audit"),
                actor_id=terminal.actor_id,
                action=action,
                target_type="PROMOTION",
                target_id=terminal.id,
                request_id=attempt.request_id,
                idempotency_key=attempt.idempotency.idempotency_key,
                metadata=metadata,
                created_at=terminal.completed_at or self._clock(),
            )
        )
        complete_idempotency(
            tx,
            attempt=IdempotencyAttempt(record=attempt.idempotency),
            response_body=_error_response(error),
            status_code=_error_status(error),
            resource_type="PROMOTION",
            resource_id=terminal.id,
            completed_at=terminal.completed_at or self._clock(),
        )
        return terminal, error

    def _terminalize_error(
        self,
        *,
        publication: AdminPublicationSession,
        attempt: _PromotionAttempt,
        error: AdminError,
    ) -> None:
        try:
            with publication.begin() as tx:
                idempotency = self._locked_attempt_idempotency(
                    tx,
                    attempt=attempt,
                    promotion_id=attempt.promotion.id,
                )
                current = tx.promotion(attempt.promotion.id, for_update=True)
                if (
                    current is None
                    or current.state is not PromotionState.PENDING
                    or idempotency.state != "IN_PROGRESS"
                ):
                    return
                if tx.promotion_publication_started(current.id):
                    return
                try:
                    self._check_promotion_snapshot(
                        promotion=current,
                        expected_promotion=attempt.promotion,
                    )
                except AdminError:
                    return
                self._complete_error(
                    tx,
                    attempt=attempt,
                    promotion=current,
                    error=error,
                )
        except AdminError:
            return


__all__ = ["PromoteDraft", "PromotionService"]
