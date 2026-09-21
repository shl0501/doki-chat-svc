"""Bounded publication and recovery boundary for an environment's content store."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_RELEASE_ID = re.compile(r"release-[0-9a-f]{32}")
_FINDING_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_VERIFICATION_KINDS = frozenset(
    {
        "release",
        "character",
        "chapter",
        "generation_profile",
        "quest",
    }
)
_VERIFICATION_REASONS = frozenset(
    {
        "hash_mismatch",
        "head_missing",
        "version_missing",
        "membership_mismatch",
    }
)


def _validate_release_id(release_id: str) -> None:
    if _RELEASE_ID.fullmatch(release_id) is None:
        raise ValueError("content release ID is invalid")


@dataclass(frozen=True, slots=True)
class PublicationResult:
    release_id: str

    def __post_init__(self) -> None:
        _validate_release_id(self.release_id)


@dataclass(frozen=True, slots=True, init=False)
class VerificationFinding:
    aggregate: str
    owner: str
    reason: str

    def __init__(
        self,
        aggregate: str | None = None,
        owner: str | None = None,
        reason: str = "",
        *,
        kind: str | None = None,
        key: str | None = None,
    ) -> None:
        object.__setattr__(self, "aggregate", aggregate or kind or "")
        object.__setattr__(self, "owner", owner or key or "")
        object.__setattr__(self, "reason", reason)
        self.__post_init__()

    @property
    def kind(self) -> str:
        return self.aggregate

    @property
    def key(self) -> str:
        return self.owner

    def __post_init__(self) -> None:
        if self.aggregate not in _VERIFICATION_KINDS:
            raise ValueError("verification finding aggregate is invalid")
        if _FINDING_KEY.fullmatch(self.owner) is None:
            raise ValueError("verification finding owner is invalid")
        if self.reason not in _VERIFICATION_REASONS:
            raise ValueError("verification finding reason is invalid")


@dataclass(frozen=True, slots=True)
class ReconciledRelease:
    release_id: str
    is_current: bool

    def __post_init__(self) -> None:
        _validate_release_id(self.release_id)


class PublicationHeadConflict(RuntimeError):
    """Bounded expected-head failure translated by a concrete publication adapter."""

    def __init__(self, *, expected_release_id: str, current_release_id: str | None) -> None:
        _validate_release_id(expected_release_id)
        if current_release_id is not None:
            _validate_release_id(current_release_id)
        self.expected_release_id = expected_release_id
        self.current_release_id = current_release_id
        super().__init__("content release head conflict")


class LoadedDefinitionSnapshot(Protocol):
    kind: str
    revision: str
    content_hash: str


class LoadedContentTree(Protocol):
    definitions: tuple[LoadedDefinitionSnapshot, ...]
    pointers: tuple[tuple[str, str, str, str], ...]  # (kind, key, locale, revision)
    retired_pointers: tuple[tuple[str, str, str], ...]  # (kind, key, locale)


class ContentPublicationGateway(Protocol):
    def current_head(self) -> str | None: ...
    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult: ...
    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]: ...
    def reconcile_successor(
        self,
        *,
        loaded_tree: LoadedContentTree,
        expected_release_id: str,
    ) -> ReconciledRelease | None: ...


__all__ = [
    "ContentPublicationGateway",
    "LoadedContentTree",
    "LoadedDefinitionSnapshot",
    "PublicationHeadConflict",
    "PublicationResult",
    "ReconciledRelease",
    "VerificationFinding",
]
