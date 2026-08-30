"""Use cases behind the internal content-control API."""

from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.application.content_control.errors import (
    ContentControlConflict,
)
from relationship_quest_chat.application.content_control.validation import (
    ArtifactValidator,
)
from relationship_quest_chat.ports.content_publication import (
    ContentPublicationGateway,
    PublicationHeadConflict,
)

OUTCOME_HEAD_UNCHANGED = "HEAD_UNCHANGED"
OUTCOME_SUCCESSOR_CURRENT = "SUCCESSOR_CURRENT"
OUTCOME_SUCCESSOR_SUPERSEDED = "SUCCESSOR_SUPERSEDED"
OUTCOME_NO_SAFE_SUCCESSOR = "NO_SAFE_SUCCESSOR"

VERIFY_PASSED = "PASSED"
VERIFY_FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class ValidateResult:
    closure_digest: str
    closure_report: dict[str, object]


@dataclass(frozen=True, slots=True)
class PublishResult:
    target_release_id: str
    verify_status: str
    error_code: str | None


@dataclass(frozen=True, slots=True)
class ReconcileResult:
    outcome: str
    target_release_id: str | None
    verify_status: str | None
    current_release_id: str | None


class ContentControlService:
    def __init__(
        self,
        validator: ArtifactValidator,
        gateway: ContentPublicationGateway,
    ) -> None:
        self._validator = validator
        self._gateway = gateway

    def head(self) -> str | None:
        return self._gateway.current_head()

    def validate(
        self,
        *,
        artifact_uri: str,
        artifact_sha256: str,
        quest_revision: str,
    ) -> ValidateResult:
        with self._validator.validate(
            reference=artifact_uri,
            expected_sha256=artifact_sha256,
            quest_revision=quest_revision,
        ) as validated:
            return ValidateResult(
                closure_digest=validated.closure.closure_digest,
                closure_report=validated.closure.as_dict(),
            )

    def publish(
        self,
        *,
        artifact_uri: str,
        artifact_sha256: str,
        quest_revision: str,
        expected_release_id: str,
    ) -> PublishResult:
        with self._validator.validate(
            reference=artifact_uri,
            expected_sha256=artifact_sha256,
            quest_revision=quest_revision,
        ) as validated:
            try:
                published = self._gateway.publish(
                    data_dir=validated.data_dir,
                    expected_release_id=expected_release_id,
                )
            except PublicationHeadConflict as conflict:
                raise ContentControlConflict(
                    code="CONTENT_RELEASE_HEAD_CONFLICT",
                    metadata={
                        "expectedReleaseId": conflict.expected_release_id,
                        "currentReleaseId": conflict.current_release_id,
                    },
                ) from None
            findings = self._gateway.verify(data_dir=validated.data_dir)
            return PublishResult(
                target_release_id=published.release_id,
                verify_status=VERIFY_FAILED if findings else VERIFY_PASSED,
                error_code="CONTENT_VERIFY_FAILED" if findings else None,
            )

    def reconcile(
        self,
        *,
        artifact_uri: str,
        artifact_sha256: str,
        quest_revision: str,
        expected_release_id: str,
    ) -> ReconcileResult:
        with self._validator.validate(
            reference=artifact_uri,
            expected_sha256=artifact_sha256,
            quest_revision=quest_revision,
        ) as validated:
            head = self._gateway.current_head()
            if head == expected_release_id:
                return ReconcileResult(
                    outcome=OUTCOME_HEAD_UNCHANGED,
                    target_release_id=None,
                    verify_status=None,
                    current_release_id=head,
                )
            reconciled = self._gateway.reconcile_successor(
                loaded_tree=validated.loaded_tree,
                expected_release_id=expected_release_id,
            )
            if reconciled is None:
                return ReconcileResult(
                    outcome=OUTCOME_NO_SAFE_SUCCESSOR,
                    target_release_id=None,
                    verify_status=None,
                    current_release_id=head,
                )
            if not reconciled.is_current:
                return ReconcileResult(
                    outcome=OUTCOME_SUCCESSOR_SUPERSEDED,
                    target_release_id=reconciled.release_id,
                    verify_status=None,
                    current_release_id=head,
                )
            findings = self._gateway.verify(data_dir=validated.data_dir)
            return ReconcileResult(
                outcome=OUTCOME_SUCCESSOR_CURRENT,
                target_release_id=reconciled.release_id,
                verify_status=VERIFY_FAILED if findings else VERIFY_PASSED,
                current_release_id=head,
            )


__all__ = [
    "ContentControlService",
    "OUTCOME_HEAD_UNCHANGED",
    "OUTCOME_NO_SAFE_SUCCESSOR",
    "OUTCOME_SUCCESSOR_CURRENT",
    "OUTCOME_SUCCESSOR_SUPERSEDED",
    "PublishResult",
    "ReconcileResult",
    "ValidateResult",
    "VERIFY_FAILED",
    "VERIFY_PASSED",
]
