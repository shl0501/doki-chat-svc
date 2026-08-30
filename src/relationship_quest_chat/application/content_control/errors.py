"""Bounded failures for the internal content-control API."""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

SafeMetadataValue = str | int | bool | None

_MACHINE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_BOUNDED_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

_METADATA_KEYS_BY_CODE: dict[str, frozenset[str]] = {
    "CONTENT_RELEASE_HEAD_CONFLICT": frozenset({"expectedReleaseId", "currentReleaseId"}),
    "ARTIFACT_DIGEST_MISMATCH": frozenset({"expectedArtifactSha256", "currentArtifactSha256"}),
    "CHARACTER_PACK_INVALID": frozenset({"contract", "revision"}),
}


def _validate_metadata_value(key: str, value: SafeMetadataValue) -> None:
    if value is not None and type(value) not in (str, int, bool):
        raise TypeError("content-control error metadata values must be scalar")
    if key in {"expectedReleaseId", "currentReleaseId"}:
        if value is None and key == "currentReleaseId":
            return
        if not isinstance(value, str) or _RELEASE_ID.fullmatch(value) is None:
            raise ValueError(f"invalid content-control error metadata: {key}")
        return
    if key in {"expectedArtifactSha256", "currentArtifactSha256"}:
        if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
            raise ValueError(f"invalid content-control error metadata: {key}")
        return
    if key in {"contract", "revision"} and (
        not isinstance(value, str) or _BOUNDED_IDENTIFIER.fullmatch(value) is None
    ):
        raise ValueError(f"invalid content-control error metadata: {key}")


def _validated_metadata(
    code: str,
    metadata: Mapping[str, SafeMetadataValue] | None,
) -> Mapping[str, SafeMetadataValue]:
    copied = dict(metadata or {})
    allowed = _METADATA_KEYS_BY_CODE.get(code, frozenset())
    if copied.keys() - allowed:
        raise ValueError(f"content-control error metadata keys are not allowed for {code}")
    for key, value in copied.items():
        _validate_metadata_value(key, value)
    return MappingProxyType(copied)


class ContentControlError(Exception):
    safe_summary = "content control operation failed"

    def __init__(
        self,
        *,
        code: str,
        metadata: Mapping[str, SafeMetadataValue] | None = None,
    ) -> None:
        if _MACHINE_CODE.fullmatch(code) is None:
            raise ValueError("content-control error code must be a valid machine code")
        self.code = code
        self.metadata = _validated_metadata(code, metadata)
        super().__init__(f"{code}: {self.safe_summary}")


class ContentControlAuthFailed(ContentControlError):
    safe_summary = "content control authentication failed"


class ContentControlConflict(ContentControlError):
    safe_summary = "content control conflict"


class ContentControlInputInvalid(ContentControlError):
    safe_summary = "content control input invalid"


class ContentPackInvalid(ContentControlError):
    safe_summary = "character pack invalid"


class ContentControlDependencyUnavailable(ContentControlError):
    safe_summary = "content control dependency unavailable"


__all__ = [
    "ContentControlAuthFailed",
    "ContentControlConflict",
    "ContentControlDependencyUnavailable",
    "ContentControlError",
    "ContentControlInputInvalid",
    "ContentPackInvalid",
    "SafeMetadataValue",
]
