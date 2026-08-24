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
        "activity",
        "chapter_asset",
        "chapter_definition",
        "model_config",
        "persona",
        "prompt_frame",
        "quest",
        "relationship_profile",
        "split_prompt_bundle",
    }
)
_VERIFICATION_REASONS = frozenset(
    {
        "hash_mismatch",
        "missing_in_db",
        "pointer_mismatch",
        "undeclared_active_pointer",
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


@dataclass(frozen=True, slots=True)
class VerificationFinding:
    kind: str
    key: str
    reason: str

    def __post_init__(self) -> None:
        if self.kind not in _VERIFICATION_KINDS:
            raise ValueError("verification finding kind is invalid")
        if _FINDING_KEY.fullmatch(self.key) is None:
            raise ValueError("verification finding key is invalid")
        if self.reason not in _VERIFICATION_REASONS:
            raise ValueError("verification finding reason is invalid")


@dataclass(frozen=True, slots=True)
class ReconciledRelease:
    release_id: str
    is_current: bool

    def __post_init__(self) -> None:
        _validate_release_id(self.release_id)


class ContentPublicationGateway(Protocol):
    def current_head(self) -> str | None: ...
    def publish(self, *, data_dir: Path, expected_release_id: str) -> PublicationResult: ...
    def verify(self, *, data_dir: Path) -> tuple[VerificationFinding, ...]: ...
    def reconcile_successor(
        self,
        *,
        data_dir: Path,
        expected_release_id: str,
    ) -> ReconciledRelease | None: ...


__all__ = [
    "ContentPublicationGateway",
    "PublicationResult",
    "ReconciledRelease",
    "VerificationFinding",
]
