"""Stable Admin application failures with bounded, immutable metadata."""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

SafeMetadataValue = str | int | bool | None

_MACHINE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_BOUNDED_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_MAX_DRAFT_VERSION = 2_147_483_647

_METADATA_KEYS_BY_CODE: dict[str, frozenset[str]] = {
    "CONTENT_RELEASE_HEAD_CONFLICT": frozenset(
        {"expectedReleaseId", "currentReleaseId"}
    ),
    "DRAFT_VERSION_CONFLICT": frozenset(
        {"expectedDraftVersion", "currentDraftVersion"}
    ),
    "ARTIFACT_DIGEST_CONFLICT": frozenset(
        {"expectedArtifactSha256", "currentArtifactSha256"}
    ),
    "CHARACTER_PACK_INVALID": frozenset({"contract", "revision"}),
}
_DETAILS_BY_CODE: dict[str, frozenset[str]] = {
    "ADMIN_FORBIDDEN": frozenset({"production reviewer and publisher must differ"}),
}


def _validate_metadata_value(key: str, value: SafeMetadataValue) -> None:
    if value is not None and type(value) not in (str, int, bool):
        raise TypeError("admin error metadata values must be scalar")
    if key in {"expectedReleaseId", "currentReleaseId"}:
        if value is None and key == "currentReleaseId":
            return
        if not isinstance(value, str) or _RELEASE_ID.fullmatch(value) is None:
            raise ValueError(f"invalid admin error metadata: {key}")
        return
    if key in {"expectedDraftVersion", "currentDraftVersion"}:
        if type(value) is not int or not 1 <= value <= _MAX_DRAFT_VERSION:
            raise ValueError(f"invalid admin error metadata: {key}")
        return
    if key in {"expectedArtifactSha256", "currentArtifactSha256"}:
        if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
            raise ValueError(f"invalid admin error metadata: {key}")
        return
    if key in {"contract", "revision"} and (
        not isinstance(value, str) or _BOUNDED_IDENTIFIER.fullmatch(value) is None
    ):
        raise ValueError(f"invalid admin error metadata: {key}")


def _validated_metadata(
    code: str,
    metadata: Mapping[str, SafeMetadataValue] | None,
) -> Mapping[str, SafeMetadataValue]:
    copied = dict(metadata or {})
    allowed = _METADATA_KEYS_BY_CODE.get(code, frozenset())
    unknown = copied.keys() - allowed
    if unknown:
        raise ValueError(f"admin error metadata keys are not allowed for {code}")
    for key, value in copied.items():
        _validate_metadata_value(key, value)
    return MappingProxyType(copied)


class AdminError(Exception):
    safe_summary = "admin operation failed"

    def __init__(
        self,
        *,
        code: str,
        detail: str | None = None,
        metadata: Mapping[str, SafeMetadataValue] | None = None,
    ) -> None:
        if _MACHINE_CODE.fullmatch(code) is None:
            raise ValueError("admin error code must be a valid machine code")
        if detail is not None and detail not in _DETAILS_BY_CODE.get(code, frozenset()):
            raise ValueError("admin error detail is not an allowlisted safe detail")
        self.code = code
        self.detail = detail
        self.metadata = _validated_metadata(code, metadata)
        message = f"{code}: {self.safe_summary}"
        if detail is not None:
            message = f"{message}: {detail}"
        super().__init__(message)


class AdminAuthenticationFailed(AdminError):
    """The trusted caller token or active principal check failed."""

    safe_summary = "admin authentication failed"


class AdminForbidden(AdminError):
    """The principal lacks an explicit role or violates separation of duties."""

    safe_summary = "role or separation policy denied"


class AdminNotFound(AdminError):
    """An allowlisted Admin resource does not exist."""

    safe_summary = "admin resource not found"


class AdminConflict(AdminError):
    """A state, version, idempotency, artifact, or release precondition failed."""

    safe_summary = "admin conflict"


class AdminInputInvalid(AdminError):
    """A bounded Admin request field is invalid."""

    safe_summary = "admin input invalid"


class CharacterPackInvalid(AdminError):
    """Deterministic Character Pack validation failed."""

    safe_summary = "character pack invalid"


class AdminDependencyUnavailable(AdminError):
    """An Admin persistence or artifact dependency is unavailable."""

    safe_summary = "admin dependency unavailable"


__all__ = [
    "AdminAuthenticationFailed",
    "AdminConflict",
    "AdminDependencyUnavailable",
    "AdminError",
    "AdminForbidden",
    "AdminInputInvalid",
    "AdminNotFound",
    "CharacterPackInvalid",
    "SafeMetadataValue",
]
