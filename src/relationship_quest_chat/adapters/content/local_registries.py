"""File-backed `Local*` registries over the git `data/` tree (evaluation·tests·legacy).

These are the versioned-asset loaders the evaluation runners, Langfuse mirrors and the
legacy combined runtime use to read `data/personas`, `data/prompts`,
`data/relationship_profiles` and `data/models` directly. Serving never uses them — it
resolves the same kinds through `ContentDefinitionSource` (`adapters/content/file_source.py`
or `pg_source.py`) and the storage-neutral parsers that stay in domain
(`parse_persona`, `parse_relationship_profile`, `parse_model_config`).

Each registry pins the sha256 of the first read per revision and raises
`ImmutableAssetChanged` / `ImmutableModelConfigChanged` if the same revision is read with
different bytes later in the process — the file-path counterpart of the DB path's
append-only `content_definitions` + publish hash check.

Moved out of `domain/` in hex alignment D (`domain` keeps parsers only, no file IO).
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
from relationship_quest_chat.domain.prompting.models import PersonaSpec, PromptBundle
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


def _require_exact_fields(payload: dict[str, Any], expected: frozenset[str]) -> None:
    actual = frozenset(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise ValueError(f"asset fields differ; missing={missing}, unknown={unknown}")


class LocalPromptRegistry:
    """Combined-runtime prompt bundle files (`data/prompts/<bundleVersion>.json`)."""

    _FIELDS = frozenset(
        {
            "bundleVersion",
            "authorFrameVersion",
            "serviceContractVersion",
            "personaRevision",
            "relationshipPolicyVersion",
            "responseSchemaVersion",
            "compilerVersion",
            "modelConfigVersion",
            "ruleSetVersion",
        }
    )

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._digests: dict[str, str] = {}

    def resolve(self, version: str) -> PromptBundle:
        path = self._directory / f"{version}.json"
        payload, digest = _load_json(path)
        _require_exact_fields(payload, self._FIELDS)
        if payload["bundleVersion"] != version:
            raise ValueError("bundle file name and bundleVersion differ")
        previous_digest = self._digests.setdefault(version, digest)
        if previous_digest != digest:
            raise ImmutableAssetChanged(f"prompt bundle {version} changed after it was pinned")
        return PromptBundle(
            bundle_version=payload["bundleVersion"],
            author_frame_version=payload["authorFrameVersion"],
            service_contract_version=payload["serviceContractVersion"],
            persona_revision=payload["personaRevision"],
            relationship_policy_version=payload["relationshipPolicyVersion"],
            response_schema_version=payload["responseSchemaVersion"],
            compiler_version=payload["compilerVersion"],
            model_config_version=payload["modelConfigVersion"],
            rule_set_version=payload["ruleSetVersion"],
            source_digest=digest,
        )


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
        """in-process 불변 가드는 IO 래퍼가 소유한다(설계 §8.1) — DB 경로에는 append-only
        `content_definitions`와 publish의 hash 강제(§7.2-4a)가 같은 역할을 한다."""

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
    "LocalPromptRegistry",
    "LocalRelationshipProfileRegistry",
]
