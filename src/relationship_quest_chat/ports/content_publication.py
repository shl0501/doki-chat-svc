"""Bounded publication and recovery boundary for an environment's content store."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class PublicationResult:
    release_id: str


@dataclass(frozen=True, slots=True)
class VerificationFinding:
    kind: str
    key: str
    reason: str


@dataclass(frozen=True, slots=True)
class ReconciledRelease:
    release_id: str
    is_current: bool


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
