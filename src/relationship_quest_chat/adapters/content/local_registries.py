"""Authoring-only ``Local*`` registries over the Git ``data/`` tree.

These are the versioned-asset loaders the evaluation runners, Langfuse mirrors and the
authoring/compiler tests use to read `data/personas`, `data/relationship_profiles` and
`data/models` directly. Production serving never uses these registries; it consumes typed
Aggregate versions from ``ContentRepository``.

The combined-runtime prompt bundle loader (`LocalPromptRegistry`, `data/prompts/`) lives
in `relationship_quest_eval.legacy.local_prompt_registry` instead — no serving path or
test ever resolves a `PromptBundle`.

Each registry pins the sha256 of the first read per revision and raises
`ImmutableAssetChanged` / `ImmutableModelConfigChanged` if the same revision is read with
different bytes later in the process. The publisher separately enforces immutable
Aggregate version hashes in PostgreSQL.

Lives here, not in `domain/`, because `domain` keeps parsers only, no file IO.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from relationship_quest_chat.domain.model_config import (
    ImmutableModelConfigChanged,
    WriterModelConfig,
    parse_model_config,
)
from relationship_quest_chat.domain.prompting.models import PersonaSpec
from relationship_quest_chat.domain.prompting.modular_models import PersonaSpecV5
from relationship_quest_chat.domain.prompting.registry import (
    ImmutableAssetChanged,
    parse_persona,
)
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
    parse_relationship_profile,
)


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError(f"asset root must be an object: {path}")
    return payload, hashlib.sha256(raw).hexdigest()


class LocalPersonaRegistry:
    """Persona files (`data/personas/<revision>.json`), parsed by domain `parse_persona`."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, revision: str) -> PersonaSpec | PersonaSpecV5:
        payload, digest = _load_json(self._directory / f"{revision}.json")
        spec = parse_persona(revision, payload, digest)
        self._pin_digest(revision, digest)
        return spec

    def _pin_digest(self, revision: str, digest: str) -> None:
        """The authoring IO wrapper owns its in-process immutability guard."""

        previous_digest = self._digests.setdefault(revision, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(f"persona {revision} changed after it was pinned")


class LocalRelationshipProfileRegistry:
    """Relationship profile files (`data/relationship_profiles/<revision>.json`)."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, revision: str) -> ChapterRelationshipProfileSpec:
        payload, digest = _load_json(self._directory / f"{revision}.json")
        spec = parse_relationship_profile(revision, payload, digest)
        previous_digest = self._digests.setdefault(revision, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(
                f"relationship profile {revision} changed after it was pinned"
            )
        return spec


class LocalModelConfigRegistry:
    """Model config files (`data/models/<version>.json`)."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, version: str) -> WriterModelConfig:
        path = self._directory / f"{version}.json"
        payload, digest = _load_json(path)
        config = parse_model_config(version, payload, digest)
        previous = self._digests.setdefault(version, digest)
        if previous != digest:
            raise ImmutableModelConfigChanged(f"model config {version} changed after it was pinned")
        return config


__all__ = [
    "LocalModelConfigRegistry",
    "LocalPersonaRegistry",
    "LocalRelationshipProfileRegistry",
]
