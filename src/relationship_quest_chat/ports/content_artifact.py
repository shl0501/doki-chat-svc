"""Boundary for securely materializing immutable content artifacts."""

from __future__ import annotations

import re
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_SHA256 = re.compile(r"[0-9a-f]{64}")
_GIT_COMMIT = re.compile(r"[0-9a-f]{7,40}")


@dataclass(frozen=True, slots=True)
class MaterializedArtifact:
    data_dir: Path
    artifact_sha256: str
    source_commit: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.data_dir, Path) or not self.data_dir.is_absolute():
            raise ValueError("materialized artifact data_dir must be absolute")
        if _SHA256.fullmatch(self.artifact_sha256) is None:
            raise ValueError("materialized artifact SHA-256 is invalid")
        if self.source_commit is not None and _GIT_COMMIT.fullmatch(self.source_commit) is None:
            raise ValueError("materialized artifact source commit is invalid")


class ContentArtifactStore(Protocol):
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> AbstractContextManager[MaterializedArtifact]: ...


__all__ = ["ContentArtifactStore", "MaterializedArtifact"]
