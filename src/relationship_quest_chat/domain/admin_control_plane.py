"""Pure Admin control-plane vocabulary and immutable records."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType

type SafeJsonScalar = str | int | bool | None
type SafeJsonValue = SafeJsonScalar | tuple[SafeJsonValue, ...] | SafeJsonObject

_SAFE_JSON_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_SAFE_JSON_STRING = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_SAFE_JSON_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_SAFE_JSON_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SAFE_JSON_SHA256 = re.compile(r"[0-9a-f]{64}")
_SAFE_JSON_MAX_DEPTH = 4
_SAFE_JSON_MAX_COLLECTION_ITEMS = 128
_SAFE_JSON_MAX_TOTAL_VALUES = 512
_UNSAFE_JSON_KEY_PARTS = (
    "apikey",
    "body",
    "content",
    "credential",
    "dsn",
    "idempotencykey",
    "message",
    "note",
    "password",
    "prompt",
    "raw",
    "reason",
    "scenario",
    "secret",
    "text",
    "token",
    "transcript",
    "uri",
)


@dataclass(frozen=True, slots=True, init=False)
class SafeJsonObject(Mapping[str, SafeJsonValue]):
    """Deeply immutable, bounded identifiers/digests/codes for Admin persistence."""

    _values: Mapping[str, SafeJsonValue]

    def __init__(self, values: Mapping[str, object]) -> None:
        budget = [_SAFE_JSON_MAX_TOTAL_VALUES]
        frozen = _freeze_safe_json_mapping(values, depth=0, budget=budget)
        object.__setattr__(self, "_values", MappingProxyType(frozen))

    @classmethod
    def _from_frozen(cls, values: dict[str, SafeJsonValue]) -> SafeJsonObject:
        instance = object.__new__(cls)
        object.__setattr__(instance, "_values", MappingProxyType(values))
        return instance

    def __getitem__(self, key: str) -> SafeJsonValue:
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _consume_safe_json_budget(budget: list[int]) -> None:
    budget[0] -= 1
    if budget[0] < 0:
        raise ValueError("safe Admin JSON exceeds the total value limit")


def _validate_safe_json_key(key: object) -> str:
    if not isinstance(key, str) or _SAFE_JSON_KEY.fullmatch(key) is None:
        raise ValueError("safe Admin JSON contains an invalid key")
    normalized = key.replace("_", "").lower()
    if any(part in normalized for part in _UNSAFE_JSON_KEY_PARTS):
        raise ValueError(f"safe Admin JSON key is not allowed: {key}")
    return normalized


def _freeze_safe_json_string(*, key: str, normalized_key: str, value: str) -> str:
    pattern = _SAFE_JSON_STRING
    if normalized_key == "code" or normalized_key.endswith("errorcode"):
        pattern = _SAFE_JSON_CODE
    elif normalized_key.endswith("releaseid"):
        pattern = _SAFE_JSON_RELEASE_ID
    elif normalized_key == "digest" or normalized_key.endswith("sha256") or normalized_key.endswith(
        "closuredigest"
    ):
        pattern = _SAFE_JSON_SHA256
    if pattern.fullmatch(value) is None:
        raise ValueError(f"safe Admin JSON contains an invalid bounded value for {key}")
    return value


def _freeze_safe_json_value(
    *,
    key: str,
    normalized_key: str,
    value: object,
    depth: int,
    budget: list[int],
) -> SafeJsonValue:
    if depth > _SAFE_JSON_MAX_DEPTH:
        raise ValueError("safe Admin JSON exceeds the nesting limit")
    _consume_safe_json_budget(budget)
    if value is None or type(value) is bool:
        return value
    if type(value) is int:
        if not 0 <= value <= 2_147_483_647:
            raise ValueError(f"safe Admin JSON contains an invalid integer for {key}")
        return value
    if isinstance(value, str):
        return _freeze_safe_json_string(
            key=key,
            normalized_key=normalized_key,
            value=value,
        )
    if isinstance(value, SafeJsonObject):
        return value
    if isinstance(value, Mapping):
        frozen = _freeze_safe_json_mapping(value, depth=depth, budget=budget)
        return SafeJsonObject._from_frozen(frozen)
    if type(value) in (list, tuple):
        if len(value) > _SAFE_JSON_MAX_COLLECTION_ITEMS:
            raise ValueError("safe Admin JSON sequence exceeds the item limit")
        return tuple(
            _freeze_safe_json_value(
                key=key,
                normalized_key=normalized_key,
                value=item,
                depth=depth + 1,
                budget=budget,
            )
            for item in value
        )
    raise TypeError("safe Admin JSON values must be scalar, mapping, list, or tuple")


def _freeze_safe_json_mapping(
    values: Mapping[object, object],
    *,
    depth: int,
    budget: list[int],
) -> dict[str, SafeJsonValue]:
    if depth > _SAFE_JSON_MAX_DEPTH:
        raise ValueError("safe Admin JSON exceeds the nesting limit")
    if len(values) > _SAFE_JSON_MAX_COLLECTION_ITEMS:
        raise ValueError("safe Admin JSON object exceeds the item limit")
    frozen: dict[str, SafeJsonValue] = {}
    for key, value in values.items():
        normalized_key = _validate_safe_json_key(key)
        frozen[key] = _freeze_safe_json_value(
            key=key,
            normalized_key=normalized_key,
            value=value,
            depth=depth + 1,
            budget=budget,
        )
    return frozen


def freeze_safe_json_object(
    values: Mapping[str, object] | SafeJsonObject,
) -> SafeJsonObject:
    if isinstance(values, SafeJsonObject):
        return values
    if not isinstance(values, Mapping):
        raise TypeError("safe Admin JSON root must be a mapping")
    return SafeJsonObject(values)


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
    closure_report: SafeJsonObject | None = None
    release_notes: str | None = None
    submitted_by: str | None = None
    validated_at: datetime | None = None
    submitted_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.closure_report is not None:
            object.__setattr__(
                self,
                "closure_report",
                freeze_safe_json_object(self.closure_report),
            )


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
    metadata: SafeJsonObject
    created_at: datetime
    request_id: str | None = None
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", freeze_safe_json_object(self.metadata))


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
    response_body: SafeJsonObject | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.response_body is not None:
            object.__setattr__(
                self,
                "response_body",
                freeze_safe_json_object(self.response_body),
            )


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
    "SafeJsonObject",
    "SafeJsonScalar",
    "SafeJsonValue",
    "VerifyStatus",
    "freeze_safe_json_object",
]
