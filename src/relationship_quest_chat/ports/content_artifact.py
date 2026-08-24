"""Boundary for securely materializing immutable content artifacts."""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class MaterializedArtifact:
    data_dir: Path
    artifact_sha256: str
    source_commit: str | None = None


class ContentArtifactStore(Protocol):
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> AbstractContextManager[MaterializedArtifact]: ...


__all__ = ["ContentArtifactStore", "MaterializedArtifact"]
