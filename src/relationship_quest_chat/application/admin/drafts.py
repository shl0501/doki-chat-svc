"""Transactional Draft creation, editing, and submission use cases."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from relationship_quest_chat.application.admin.artifacts import CharacterPackArtifactValidator
from relationship_quest_chat.application.admin.authorization import require_role
from relationship_quest_chat.application.admin.errors import (
    AdminConflict,
    AdminDependencyUnavailable,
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
    DraftRecord,
    DraftState,
    ReviewDecision,
    SafeJsonObject,
)
from relationship_quest_chat.ports.admin_control_plane import AdminRepository

Clock = Callable[[], datetime]

VALIDATE_FROM = frozenset({DraftState.DRAFT, DraftState.VALIDATED})
SUBMIT_FROM = frozenset({DraftState.VALIDATED})
REVIEW_FROM = frozenset({DraftState.SUBMITTED})

_SHA256 = re.compile(r"[0-9a-f]{64}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_MAX_DRAFT_VERSION = 2_147_483_647


def _clock() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


@dataclass(frozen=True, slots=True)
class CreateDraft:
    artifact_uri: str
    artifact_sha256: str
    quest_revision: str
    release_notes: str | None = None


@dataclass(frozen=True, slots=True)
class UpdateDraft:
    draft_id: str
    expected_draft_version: int
    artifact_uri: str
    artifact_sha256: str
    quest_revision: str
    release_notes: str | None = None


@dataclass(frozen=True, slots=True)
class SubmitDraft:
    draft_id: str
    draft_version: int


@dataclass(frozen=True, slots=True)
class ValidateDraft:
    draft_id: str
    expected_draft_version: int


class _RollbackValidationPreflight(Exception):
    def __init__(self, snapshot: DraftRecord) -> None:
        self.snapshot = snapshot
        super().__init__()


@dataclass(frozen=True, slots=True)
class DraftMutationResult:
    draft_id: str
    draft_version: int
    state: DraftState
    artifact_sha256: str
    closure_digest: str | None
    audit_id: str | None = None
    review_id: str | None = None
    decision: ReviewDecision | None = None
    closure_report: SafeJsonObject | None = None

    @classmethod
    def from_response(
        cls,
        response: Mapping[str, object],
        *,
        operation: str,
    ) -> DraftMutationResult:
        return cls(
            draft_id=str(response["draftId"]),
            draft_version=int(response["draftVersion"]),
            state=DraftState(str(response["state"])),
            artifact_sha256=str(response["artifactSha256"]),
            closure_digest=(
                str(response["closureDigest"])
                if response.get("closureDigest") is not None
                else None
            ),
            audit_id=(str(response["auditId"]) if "auditId" in response else None),
            review_id=(str(response["reviewId"]) if "reviewId" in response else None),
            decision=(
                ReviewDecision(str(response["decision"])) if "decision" in response else None
            ),
            closure_report=(
                response["closureReport"]
                if operation == "VALIDATE_DRAFT"
                and isinstance(response.get("closureReport"), SafeJsonObject)
                else None
            ),
        )

    def response_body(self, *, operation: str) -> dict[str, object]:
        body: dict[str, object] = {
            "draftId": self.draft_id,
            "draftVersion": self.draft_version,
            "state": self.state.value,
            "artifactSha256": self.artifact_sha256,
            "closureDigest": self.closure_digest,
        }
        if operation in {"SUBMIT_DRAFT", "REVIEW_DRAFT"}:
            body["auditId"] = self.audit_id
        if operation == "REVIEW_DRAFT":
            body["reviewId"] = self.review_id
            body["decision"] = self.decision.value if self.decision is not None else None
        if operation == "VALIDATE_DRAFT":
            body["closureReport"] = self.closure_report
        return body


def _validate_identifier(value: object) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return value


def _validate_version(value: object) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_DRAFT_VERSION:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    return value


def _validate_draft_fields(
    *,
    artifact_uri: object,
    artifact_sha256: object,
    quest_revision: object,
    release_notes: object,
) -> None:
    if (
        not isinstance(artifact_uri, str)
        or not 1 <= len(artifact_uri) <= 500
        or "\x00" in artifact_uri
    ):
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    if not isinstance(artifact_sha256, str) or _SHA256.fullmatch(artifact_sha256) is None:
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")
    _validate_identifier(quest_revision)
    if release_notes is not None and (
        not isinstance(release_notes, str) or len(release_notes) > 2_000 or "\x00" in release_notes
    ):
        raise AdminInputInvalid(code="ADMIN_INPUT_INVALID")


def _draft_metadata(draft: DraftRecord) -> dict[str, object]:
    return {
        "draftId": draft.id,
        "draftVersion": draft.draft_version,
        "artifactSha256": draft.artifact_sha256,
        "closureDigest": draft.closure_digest,
    }


def _result(draft: DraftRecord, *, audit_id: str | None = None) -> DraftMutationResult:
    return DraftMutationResult(
        draft_id=draft.id,
        draft_version=draft.draft_version,
        state=draft.state,
        artifact_sha256=draft.artifact_sha256,
        closure_digest=draft.closure_digest,
        audit_id=audit_id,
        closure_report=draft.closure_report,
    )


def _check_version(draft: DraftRecord, expected: int) -> None:
    if draft.draft_version != expected:
        raise AdminConflict(
            code="DRAFT_VERSION_CONFLICT",
            metadata={
                "expectedDraftVersion": expected,
                "currentDraftVersion": draft.draft_version,
            },
        )


class DraftService:
    def __init__(
        self,
        repository: AdminRepository,
        *,
        artifact_validator: CharacterPackArtifactValidator | None = None,
        clock: Clock = _clock,
        id_factory: IdFactory = _id,
    ) -> None:
        self._repository = repository
        self._artifact_validator = artifact_validator
        self._clock = clock
        self._id_factory = id_factory

    def create(self, *, actor: ActorContext, command: CreateDraft) -> DraftMutationResult:
        require_role(actor.roles, AdminRole.AUTHOR)
        require_idempotency_key(actor)
        _validate_draft_fields(
            artifact_uri=command.artifact_uri,
            artifact_sha256=command.artifact_sha256,
            quest_revision=command.quest_revision,
            release_notes=command.release_notes,
        )
        now = self._clock()
        payload = {
            "artifactUri": command.artifact_uri,
            "artifactSha256": command.artifact_sha256,
            "questRevision": command.quest_revision,
            "releaseNotes": command.release_notes,
        }
        with self._repository.begin() as tx:
            attempt = claim_idempotency(
                tx,
                actor=actor,
                operation="CREATE_DRAFT",
                target="drafts",
                payload=payload,
                now=now,
                id_factory=self._id_factory,
            )
            if attempt.replay is not None:
                return DraftMutationResult.from_response(attempt.replay, operation="CREATE_DRAFT")
            draft = DraftRecord(
                id=self._id_factory("draft"),
                state=DraftState.DRAFT,
                draft_version=1,
                artifact_uri=command.artifact_uri,
                artifact_sha256=command.artifact_sha256,
                quest_revision=command.quest_revision,
                release_notes=command.release_notes,
                created_by=actor.actor_id,
                created_at=now,
                updated_at=now,
            )
            result = _result(draft)
            tx.insert_draft(draft)
            tx.append_audit(
                AuditEvent(
                    id=self._id_factory("audit"),
                    actor_id=actor.actor_id,
                    action="DRAFT_CREATED",
                    target_type="DRAFT",
                    target_id=draft.id,
                    request_id=actor.request_id,
                    idempotency_key=actor.idempotency_key,
                    metadata=_draft_metadata(draft),
                    created_at=now,
                )
            )
            complete_idempotency(
                tx,
                attempt=attempt,
                response_body=result.response_body(operation="CREATE_DRAFT"),
                status_code=201,
                resource_type="DRAFT",
                resource_id=draft.id,
                completed_at=now,
            )
            return result

    def update(self, *, actor: ActorContext, command: UpdateDraft) -> DraftMutationResult:
        require_role(actor.roles, AdminRole.AUTHOR)
        require_idempotency_key(actor)
        _validate_identifier(command.draft_id)
        _validate_version(command.expected_draft_version)
        _validate_draft_fields(
            artifact_uri=command.artifact_uri,
            artifact_sha256=command.artifact_sha256,
            quest_revision=command.quest_revision,
            release_notes=command.release_notes,
        )
        now = self._clock()
        payload = {
            "expectedDraftVersion": command.expected_draft_version,
            "artifactUri": command.artifact_uri,
            "artifactSha256": command.artifact_sha256,
            "questRevision": command.quest_revision,
            "releaseNotes": command.release_notes,
        }
        with self._repository.begin() as tx:
            attempt = claim_idempotency(
                tx,
                actor=actor,
                operation="UPDATE_DRAFT",
                target=command.draft_id,
                payload=payload,
                now=now,
                id_factory=self._id_factory,
            )
            if attempt.replay is not None:
                return DraftMutationResult.from_response(attempt.replay, operation="UPDATE_DRAFT")
            current = tx.draft(command.draft_id, for_update=True)
            if current is None:
                raise AdminNotFound(code="DRAFT_NOT_FOUND")
            _check_version(current, command.expected_draft_version)
            if current.draft_version == _MAX_DRAFT_VERSION:
                raise AdminConflict(code="DRAFT_VERSION_EXHAUSTED")
            updated = replace(
                current,
                state=DraftState.DRAFT,
                draft_version=current.draft_version + 1,
                artifact_uri=command.artifact_uri,
                artifact_sha256=command.artifact_sha256,
                quest_revision=command.quest_revision,
                release_notes=command.release_notes,
                closure_digest=None,
                closure_report=None,
                submitted_by=None,
                validated_at=None,
                submitted_at=None,
                updated_at=now,
            )
            result = _result(updated)
            tx.update_draft(updated, expected_version=current.draft_version)
            tx.append_audit(
                AuditEvent(
                    id=self._id_factory("audit"),
                    actor_id=actor.actor_id,
                    action="DRAFT_UPDATED",
                    target_type="DRAFT",
                    target_id=updated.id,
                    request_id=actor.request_id,
                    idempotency_key=actor.idempotency_key,
                    metadata=_draft_metadata(updated),
                    created_at=now,
                )
            )
            complete_idempotency(
                tx,
                attempt=attempt,
                response_body=result.response_body(operation="UPDATE_DRAFT"),
                status_code=200,
                resource_type="DRAFT",
                resource_id=updated.id,
                completed_at=now,
            )
            return result

    def validate(
        self,
        *,
        actor: ActorContext,
        command: ValidateDraft,
    ) -> DraftMutationResult:
        require_role(actor.roles, AdminRole.AUTHOR)
        require_idempotency_key(actor)
        _validate_identifier(command.draft_id)
        _validate_version(command.expected_draft_version)
        validator = self._artifact_validator
        if validator is None:
            raise AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE")

        payload = {"expectedDraftVersion": command.expected_draft_version}
        try:
            with self._repository.begin() as tx:
                preflight_attempt = claim_idempotency(
                    tx,
                    actor=actor,
                    operation="VALIDATE_DRAFT",
                    target=command.draft_id,
                    payload=payload,
                    now=self._clock(),
                    id_factory=self._id_factory,
                )
                if preflight_attempt.replay is not None:
                    return DraftMutationResult.from_response(
                        preflight_attempt.replay,
                        operation="VALIDATE_DRAFT",
                    )
                candidate = tx.draft(command.draft_id)
                if candidate is None:
                    raise AdminNotFound(code="DRAFT_NOT_FOUND")
                _check_version(candidate, command.expected_draft_version)
                if candidate.state not in VALIDATE_FROM:
                    raise AdminConflict(code="DRAFT_STATE_CONFLICT")
                raise _RollbackValidationPreflight(candidate)
        except _RollbackValidationPreflight as rollback:
            snapshot = rollback.snapshot

        fingerprint = (
            snapshot.state,
            snapshot.draft_version,
            snapshot.artifact_uri,
            snapshot.artifact_sha256,
            snapshot.quest_revision,
        )

        with validator.validate(
            reference=snapshot.artifact_uri,
            expected_sha256=snapshot.artifact_sha256,
            quest_revision=snapshot.quest_revision,
        ) as validated_artifact:
            closure = validated_artifact.closure
            closure_report = closure.as_dict()

        now = self._clock()
        with self._repository.begin() as tx:
            attempt = claim_idempotency(
                tx,
                actor=actor,
                operation="VALIDATE_DRAFT",
                target=command.draft_id,
                payload=payload,
                now=now,
                id_factory=self._id_factory,
            )
            if attempt.replay is not None:
                return DraftMutationResult.from_response(
                    attempt.replay,
                    operation="VALIDATE_DRAFT",
                )
            current = tx.draft(command.draft_id, for_update=True)
            if current is None:
                raise AdminNotFound(code="DRAFT_NOT_FOUND")
            _check_version(current, command.expected_draft_version)
            current_fingerprint = (
                current.state,
                current.draft_version,
                current.artifact_uri,
                current.artifact_sha256,
                current.quest_revision,
            )
            if current.state not in VALIDATE_FROM or current_fingerprint != fingerprint:
                raise AdminConflict(code="DRAFT_STATE_CONFLICT")
            if validated_artifact.artifact_sha256 != current.artifact_sha256:
                raise AdminConflict(
                    code="ARTIFACT_DIGEST_CONFLICT",
                    metadata={
                        "expectedArtifactSha256": current.artifact_sha256,
                        "currentArtifactSha256": validated_artifact.artifact_sha256,
                    },
                )
            validated = replace(
                current,
                state=DraftState.VALIDATED,
                closure_digest=closure.closure_digest,
                closure_report=closure_report,
                validated_at=now,
                updated_at=now,
            )
            result = _result(validated)
            tx.update_draft(validated, expected_version=current.draft_version)
            tx.append_audit(
                AuditEvent(
                    id=self._id_factory("audit"),
                    actor_id=actor.actor_id,
                    action="DRAFT_VALIDATED",
                    target_type="DRAFT",
                    target_id=validated.id,
                    request_id=actor.request_id,
                    idempotency_key=actor.idempotency_key,
                    metadata=_draft_metadata(validated),
                    created_at=now,
                )
            )
            complete_idempotency(
                tx,
                attempt=attempt,
                response_body=result.response_body(operation="VALIDATE_DRAFT"),
                status_code=200,
                resource_type="DRAFT",
                resource_id=validated.id,
                completed_at=now,
            )
            return result

    def submit(self, *, actor: ActorContext, command: SubmitDraft) -> DraftMutationResult:
        require_role(actor.roles, AdminRole.AUTHOR)
        require_idempotency_key(actor)
        _validate_identifier(command.draft_id)
        _validate_version(command.draft_version)
        now = self._clock()
        payload = {"draftVersion": command.draft_version}
        with self._repository.begin() as tx:
            attempt = claim_idempotency(
                tx,
                actor=actor,
                operation="SUBMIT_DRAFT",
                target=command.draft_id,
                payload=payload,
                now=now,
                id_factory=self._id_factory,
            )
            if attempt.replay is not None:
                return DraftMutationResult.from_response(attempt.replay, operation="SUBMIT_DRAFT")
            current = tx.draft(command.draft_id, for_update=True)
            if current is None:
                raise AdminNotFound(code="DRAFT_NOT_FOUND")
            _check_version(current, command.draft_version)
            if current.state not in SUBMIT_FROM or current.closure_digest is None:
                raise AdminConflict(code="DRAFT_STATE_CONFLICT")
            submitted = replace(
                current,
                state=DraftState.SUBMITTED,
                submitted_by=actor.actor_id,
                submitted_at=now,
                updated_at=now,
            )
            audit_id = self._id_factory("audit")
            result = _result(submitted, audit_id=audit_id)
            tx.update_draft(submitted, expected_version=current.draft_version)
            tx.append_audit(
                AuditEvent(
                    id=audit_id,
                    actor_id=actor.actor_id,
                    action="DRAFT_SUBMITTED",
                    target_type="DRAFT",
                    target_id=submitted.id,
                    request_id=actor.request_id,
                    idempotency_key=actor.idempotency_key,
                    metadata=_draft_metadata(submitted),
                    created_at=now,
                )
            )
            complete_idempotency(
                tx,
                attempt=attempt,
                response_body=result.response_body(operation="SUBMIT_DRAFT"),
                status_code=200,
                resource_type="DRAFT",
                resource_id=submitted.id,
                completed_at=now,
            )
            return result


__all__ = [
    "CreateDraft",
    "DraftMutationResult",
    "DraftService",
    "REVIEW_FROM",
    "SUBMIT_FROM",
    "SubmitDraft",
    "UpdateDraft",
    "ValidateDraft",
    "VALIDATE_FROM",
]
