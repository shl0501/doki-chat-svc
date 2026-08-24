"""Stable Admin application failures with bounded, immutable metadata."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

SafeMetadataValue = str | int | bool | None


class AdminError(Exception):
    def __init__(
        self,
        *,
        code: str,
        detail: str | None = None,
        metadata: Mapping[str, SafeMetadataValue] | None = None,
    ) -> None:
        self.code = code
        self.detail = detail
        self.metadata = MappingProxyType(dict(metadata or {}))
        super().__init__(detail or code)


class AdminAuthenticationFailed(AdminError):
    """The trusted caller token or active principal check failed."""


class AdminForbidden(AdminError):
    """The principal lacks an explicit role or violates separation of duties."""

    def __init__(
        self,
        *,
        code: str,
        detail: str | None = None,
        metadata: Mapping[str, SafeMetadataValue] | None = None,
    ) -> None:
        super().__init__(code=code, detail=detail, metadata=metadata)
        message = f"{code}: role or separation policy denied"
        if detail is not None:
            message = f"{message}: {detail}"
        self.args = (message,)


class AdminNotFound(AdminError):
    """An allowlisted Admin resource does not exist."""


class AdminConflict(AdminError):
    """A state, version, idempotency, artifact, or release precondition failed."""


class AdminInputInvalid(AdminError):
    """A bounded Admin request field is invalid."""


class CharacterPackInvalid(AdminError):
    """Deterministic Character Pack validation failed."""


class AdminDependencyUnavailable(AdminError):
    """An Admin persistence or artifact dependency is unavailable."""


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
