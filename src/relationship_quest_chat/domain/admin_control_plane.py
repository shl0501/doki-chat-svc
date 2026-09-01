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

_JSON_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_MACHINE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SAFE_JSON_MAX_DEPTH = 4
_SAFE_JSON_MAX_COLLECTION_ITEMS = 128
_SAFE_JSON_MAX_TOTAL_VALUES = 512
_SAFE_JSON_MAX_STRING_LENGTH = 2_000

_CLOSURE_ARRAY_FIELDS = frozenset(
    {
        "chapterUids",
        "relationshipProfileRevisions",
        "chapterDefinitionRevisions",
        "chapterAssetRevisions",
        "splitPromptBundleRevisions",
        "modelConfigRevisions",
        "activityRevisions",
    }
)
_CLOSURE_FIELDS = _CLOSURE_ARRAY_FIELDS | {
    "schemaVersion",
    "characterUid",
    "questRevision",
    "personaRevision",
    "promptFrameRevision",
    "definitionDigests",
    "closureDigest",
}

_DRAFT_FIELDS = frozenset({"draftId", "draftVersion", "artifactSha256", "closureDigest"})
_AUDIT_SCHEMAS: dict[str, frozenset[str]] = {
    "DRAFT_CREATED": _DRAFT_FIELDS,
    "DRAFT_UPDATED": _DRAFT_FIELDS,
    "DRAFT_VALIDATED": _DRAFT_FIELDS,
    "DRAFT_SUBMITTED": _DRAFT_FIELDS,
    "DRAFT_APPROVED": _DRAFT_FIELDS | {"reviewId", "decision"},
    "DRAFT_REJECTED": _DRAFT_FIELDS | {"reviewId", "decision"},
    "ROLE_GRANTED": frozenset({"actorId", "role"}),
    "ROLE_REVOKED": frozenset({"actorId", "role"}),
    "PRINCIPAL_ACTIVATED": frozenset({"actorId", "status"}),
    "PRINCIPAL_DEACTIVATED": frozenset({"actorId", "status"}),
    "PROMOTION_INTENT": frozenset(
        {
            "promotionId",
            "draftId",
            "draftVersion",
            "reviewId",
            "artifactSha256",
            "closureDigest",
            "environment",
            "expectedReleaseId",
            "sourceEnvironment",
            "sourceReleaseId",
        }
    ),
    "PROMOTION_PUBLICATION_STARTED": frozenset({"promotionId", "expectedReleaseId"}),
    "PROMOTION_PUBLISHED": frozenset({"promotionId", "targetReleaseId", "verifyStatus"}),
    "PROMOTION_FAILED": frozenset({"promotionId", "targetReleaseId", "errorCode"}),
    "PROMOTION_CONFLICTED": frozenset(
        {"promotionId", "expectedReleaseId", "targetReleaseId", "errorCode"}
    ),
}

_DRAFT_RESULT_FIELDS = _DRAFT_FIELDS | {"state"}
_IDEMPOTENCY_SCHEMAS: dict[str, frozenset[str]] = {
    "CREATE_DRAFT": _DRAFT_RESULT_FIELDS,
    "UPDATE_DRAFT": _DRAFT_RESULT_FIELDS,
    "VALIDATE_DRAFT": _DRAFT_RESULT_FIELDS | {"closureReport"},
    "SUBMIT_DRAFT": _DRAFT_RESULT_FIELDS | {"auditId"},
    "REVIEW_DRAFT": _DRAFT_RESULT_FIELDS | {"reviewId", "decision", "auditId"},
    "CHANGE_ROLE": frozenset({"actorId", "role"}),
    "CHANGE_PRINCIPAL_STATUS": frozenset({"actorId", "status"}),
    "PROMOTE_DRAFT": frozenset(
        {
            "promotionId",
            "state",
            "environment",
            "sourceEnvironment",
            "sourceReleaseId",
            "targetReleaseId",
            "artifactSha256",
            "closureDigest",
            "verifyStatus",
            "errorCode",
        }
    ),
}
_ERROR_METADATA_SCHEMAS: dict[str, frozenset[str]] = {
    "CONTENT_RELEASE_HEAD_CONFLICT": frozenset({"expectedReleaseId", "currentReleaseId"}),
    "DRAFT_VERSION_CONFLICT": frozenset({"expectedDraftVersion", "currentDraftVersion"}),
    "ARTIFACT_DIGEST_CONFLICT": frozenset({"expectedArtifactSha256", "currentArtifactSha256"}),
    "CHARACTER_PACK_INVALID": frozenset({"contract", "revision"}),
}

_IDENTIFIER_FIELDS = frozenset(
    {
        "actorId",
        "auditId",
        "characterUid",
        "contract",
        "draftId",
        "environment",
        "promotionId",
        "reviewId",
        "revision",
        "sourceEnvironment",
    }
)
_DIGEST_FIELDS = frozenset(
    {
        "artifactSha256",
        "closureDigest",
        "currentArtifactSha256",
        "digest",
        "expectedArtifactSha256",
    }
)
_RELEASE_FIELDS = frozenset(
    {"currentReleaseId", "expectedReleaseId", "sourceReleaseId", "targetReleaseId"}
)
_VERSION_FIELDS = frozenset({"draftVersion", "currentDraftVersion", "expectedDraftVersion"})
_NULLABLE_FIELDS = frozenset(
    {
        "closureDigest",
        "currentReleaseId",
        "errorCode",
        "sourceEnvironment",
        "sourceReleaseId",
        "targetReleaseId",
        "verifyStatus",
    }
)
_ENUM_FIELDS = {
    "decision": frozenset({"APPROVED", "REJECTED"}),
    "role": frozenset({"AUTHOR", "REVIEWER", "PROMOTER", "PRODUCTION_PUBLISHER", "OWNER"}),
    "state": frozenset(
        {
            "DRAFT",
            "VALIDATED",
            "SUBMITTED",
            "APPROVED",
            "REJECTED",
            "PENDING",
            "PUBLISHED",
            "CONFLICT",
            "FAILED",
        }
    ),
    "status": frozenset({"ACTIVE", "INACTIVE"}),
    "verifyStatus": frozenset({"PASSED", "FAILED"}),
}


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


def _validate_json_key(key: object) -> str:
    if not isinstance(key, str) or _JSON_KEY.fullmatch(key) is None:
        raise ValueError("safe Admin JSON contains an invalid key")
    return key


def _freeze_safe_json_value(
    *,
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
            raise ValueError("safe Admin JSON contains an invalid integer")
        return value
    if isinstance(value, str):
        if len(value) > _SAFE_JSON_MAX_STRING_LENGTH or "\x00" in value:
            raise ValueError("safe Admin JSON contains an invalid string")
        return value
    if isinstance(value, Mapping):
        frozen = _freeze_safe_json_mapping(value, depth=depth, budget=budget)
        return SafeJsonObject._from_frozen(frozen)
    if type(value) in (list, tuple):
        if len(value) > _SAFE_JSON_MAX_COLLECTION_ITEMS:
            raise ValueError("safe Admin JSON sequence exceeds the item limit")
        return tuple(
            _freeze_safe_json_value(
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
        key = _validate_json_key(key)
        frozen[key] = _freeze_safe_json_value(
            value=value,
            depth=depth + 1,
            budget=budget,
        )
    return frozen


def _mapping(value: object, *, context: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{context} must be an object")
    return value


def _exact_fields(
    values: Mapping[str, object],
    *,
    required: frozenset[str] = frozenset(),
    allowed: frozenset[str],
    context: str,
) -> None:
    keys = frozenset(values)
    if not all(isinstance(key, str) for key in keys):
        raise ValueError(f"{context} contains a non-string field")
    missing = required - keys
    unknown = keys - allowed
    if missing or unknown:
        raise ValueError(f"{context} fields are invalid")


def _bounded_identifier(value: object, *, field: str) -> None:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"invalid bounded identifier: {field}")


def _validate_named_value(field: str, value: object) -> None:
    if value is None and field in _NULLABLE_FIELDS:
        return
    if field in _IDENTIFIER_FIELDS:
        _bounded_identifier(value, field=field)
    elif field in _DIGEST_FIELDS:
        if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
            raise ValueError(f"invalid SHA-256 field: {field}")
    elif field in _RELEASE_FIELDS:
        if not isinstance(value, str) or _RELEASE_ID.fullmatch(value) is None:
            raise ValueError(f"invalid release ID field: {field}")
    elif field in _VERSION_FIELDS:
        if type(value) is not int or not 1 <= value <= 2_147_483_647:
            raise ValueError(f"invalid Draft version field: {field}")
    elif field in {"code", "errorCode"}:
        if not isinstance(value, str) or _MACHINE_CODE.fullmatch(value) is None:
            raise ValueError(f"invalid machine code field: {field}")
    elif field in _ENUM_FIELDS:
        if value not in _ENUM_FIELDS[field]:
            raise ValueError(f"invalid enum field: {field}")
    elif field == "statusCode":
        if type(value) is not int or not 100 <= value <= 599:
            raise ValueError("invalid HTTP status code")
    else:
        raise ValueError(f"unrecognized bounded field: {field}")


def _validate_flat_fields(
    values: Mapping[str, object],
    *,
    allowed: frozenset[str],
    context: str,
) -> None:
    _exact_fields(values, allowed=allowed, context=context)
    for field, value in values.items():
        _validate_named_value(field, value)


def _validate_closure_report(values: Mapping[str, object]) -> None:
    _exact_fields(
        values,
        required=_CLOSURE_FIELDS,
        allowed=_CLOSURE_FIELDS,
        context="closure_report",
    )
    if values["schemaVersion"] != "character-pack-closure-v1":
        raise ValueError("closure_report schemaVersion is invalid")
    for field in (
        "characterUid",
        "questRevision",
        "personaRevision",
        "promptFrameRevision",
    ):
        _bounded_identifier(values[field], field=field)
    for field in _CLOSURE_ARRAY_FIELDS:
        sequence = values[field]
        if type(sequence) not in (list, tuple) or len(sequence) > _SAFE_JSON_MAX_COLLECTION_ITEMS:
            raise ValueError(f"closure_report array is invalid: {field}")
        for item in sequence:
            _bounded_identifier(item, field=field)
    pins = values["definitionDigests"]
    if type(pins) not in (list, tuple) or len(pins) > _SAFE_JSON_MAX_COLLECTION_ITEMS:
        raise ValueError("closure_report definitionDigests is invalid")
    for pin in pins:
        pin = _mapping(pin, context="closure_report definition digest")
        _exact_fields(
            pin,
            required=frozenset({"kind", "revision", "digest"}),
            allowed=frozenset({"kind", "revision", "digest"}),
            context="closure_report definition digest",
        )
        _bounded_identifier(pin["kind"], field="kind")
        _bounded_identifier(pin["revision"], field="revision")
        _validate_named_value("digest", pin["digest"])
    _validate_named_value("closureDigest", values["closureDigest"])


def _validate_audit_metadata(action: str, values: Mapping[str, object]) -> None:
    allowed = _AUDIT_SCHEMAS.get(action)
    if allowed is None:
        raise ValueError(f"unsupported audit action: {action}")
    _validate_flat_fields(values, allowed=allowed, context=f"audit metadata for {action}")


def _validate_error_response(values: Mapping[str, object], *, operation: str) -> None:
    _exact_fields(
        values,
        required=frozenset({"error", "statusCode"}),
        allowed=frozenset({"error", "statusCode"}),
        context=f"idempotency response for {operation}",
    )
    _validate_named_value("statusCode", values["statusCode"])
    error = _mapping(values["error"], context="idempotency error")
    _exact_fields(
        error,
        required=frozenset({"code"}),
        allowed=frozenset({"code", "metadata"}),
        context="idempotency error",
    )
    code = error["code"]
    _validate_named_value("code", code)
    if "metadata" in error:
        metadata = _mapping(error["metadata"], context="idempotency error metadata")
        allowed_metadata = _ERROR_METADATA_SCHEMAS.get(code, frozenset())
        _validate_flat_fields(
            metadata,
            allowed=allowed_metadata,
            context="idempotency error metadata",
        )


def _validate_idempotency_response(operation: str, values: Mapping[str, object]) -> None:
    allowed = _IDEMPOTENCY_SCHEMAS.get(operation)
    if allowed is None:
        raise ValueError(f"unsupported idempotency operation: {operation}")
    if "error" in values:
        _validate_error_response(values, operation=operation)
        return
    context = f"idempotency response for {operation}"
    _exact_fields(values, allowed=allowed, context=context)
    for field, value in values.items():
        if operation == "VALIDATE_DRAFT" and field == "closureReport":
            _validate_closure_report(_mapping(value, context="closure_report"))
        else:
            _validate_named_value(field, value)


def freeze_safe_json_object(
    values: Mapping[str, object] | SafeJsonObject,
) -> SafeJsonObject:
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
            _validate_closure_report(_mapping(self.closure_report, context="closure_report"))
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
        _validate_audit_metadata(
            self.action,
            _mapping(self.metadata, context="audit metadata"),
        )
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
            _validate_idempotency_response(
                self.operation,
                _mapping(self.response_body, context="idempotency response"),
            )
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
