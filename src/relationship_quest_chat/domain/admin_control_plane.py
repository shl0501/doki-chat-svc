"""Pure Admin control-plane vocabulary and immutable records."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class AdminRole(StrEnum):
    AUTHOR = "AUTHOR"
    REVIEWER = "REVIEWER"
    PROMOTER = "PROMOTER"
    PRODUCTION_PUBLISHER = "PRODUCTION_PUBLISHER"
    OWNER = "OWNER"


class PrincipalStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class DraftState(StrEnum):
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ReviewDecision(StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class PromotionState(StrEnum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    CONFLICT = "CONFLICT"
    FAILED = "FAILED"


class VerifyStatus(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class ActorContext:
    actor_id: str
    roles: frozenset[AdminRole]
    request_id: str
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class Principal:
    actor_id: str
    status: PrincipalStatus
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RoleBinding:
    id: str
    actor_id: str
    role: AdminRole
    granted_by: str
    granted_at: datetime
    revoked_by: str | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class DraftRecord:
    id: str
    state: DraftState
    draft_version: int
    artifact_uri: str
    artifact_sha256: str
    quest_revision: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    closure_digest: str | None = None
    closure_report: Mapping[str, object] | None = None
    release_notes: str | None = None
    submitted_by: str | None = None
    validated_at: datetime | None = None
    submitted_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ReviewRecord:
    id: str
    draft_id: str
    draft_version: int
    decision: ReviewDecision
    actor_id: str
    artifact_sha256: str
    closure_digest: str
    reason: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PromotionRecord:
    id: str
    draft_id: str
    draft_version: int
    environment: str
    state: PromotionState
    actor_id: str
    review_id: str
    artifact_sha256: str
    closure_digest: str
    expected_release_id: str
    created_at: datetime
    source_environment: str | None = None
    source_release_id: str | None = None
    target_release_id: str | None = None
    verify_status: VerifyStatus | None = None
    error_code: str | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AuditEvent:
    id: str
    actor_id: str
    action: str
    target_type: str
    target_id: str
    metadata: Mapping[str, object]
    created_at: datetime
    request_id: str | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class AuditFilters:
    actor_id: str | None = None
    action: str | None = None
    target_type: str | None = None
    target_id: str | None = None


@dataclass(frozen=True, slots=True)
class IdempotencyRecord:
    id: str
    actor_id: str
    operation: str
    idempotency_key: str
    request_hash: str
    state: str
    created_at: datetime
    status_code: int | None = None
    response_body: Mapping[str, object] | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    completed_at: datetime | None = None


__all__ = [
    "ActorContext",
    "AdminRole",
    "AuditEvent",
    "AuditFilters",
    "DraftRecord",
    "DraftState",
    "IdempotencyRecord",
    "Principal",
    "PrincipalStatus",
    "PromotionRecord",
    "PromotionState",
    "ReviewDecision",
    "ReviewRecord",
    "RoleBinding",
    "VerifyStatus",
]
