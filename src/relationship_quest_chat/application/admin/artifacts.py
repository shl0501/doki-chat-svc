"""Shared deterministic validation of one immutable Character Pack artifact."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import BoundedSemaphore

from relationship_quest_chat.application.admin.errors import (
    AdminConflict,
    AdminDependencyUnavailable,
    AdminError,
    AdminInputInvalid,
    CharacterPackInvalid,
)
from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    LoadedTree,
    load_data_tree,
    validate_tree,
)
from relationship_quest_chat.domain.content.character_pack import (
    CharacterPackClosure,
    CharacterPackValidationError,
    active_shared_prompt_frame_revision,
    resolve_character_pack,
)
from relationship_quest_chat.ports.content_artifact import ContentArtifactStore
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)

ContentSourceFactory = Callable[[Path], ContentDefinitionSource]


@dataclass(frozen=True, slots=True)
class ValidatedCharacterPackArtifact:
    data_dir: Path
    artifact_sha256: str
    loaded_tree: LoadedTree
    closure: CharacterPackClosure


class CharacterPackArtifactValidator:
    """Run the existing P0 content-tree and Character Pack sequence exactly once."""

    def __init__(
        self,
        artifact_store: ContentArtifactStore,
        *,
        source_factory: ContentSourceFactory,
        materialization_gate: BoundedSemaphore | None = None,
    ) -> None:
        self._artifact_store = artifact_store
        self._source_factory = source_factory
        self._materialization_gate = materialization_gate or BoundedSemaphore(1)

    @contextmanager
    def validate(
        self,
        *,
        reference: str,
        expected_sha256: str,
        quest_revision: str,
    ) -> Iterator[ValidatedCharacterPackArtifact]:
        with self._materialization_gate, ExitStack() as stack:
            try:
                artifact = stack.enter_context(
                    self._artifact_store.materialize(
                        reference,
                        expected_sha256=expected_sha256,
                    )
                )
            except AdminError:
                raise
            except ValueError as exc:
                expected = getattr(exc, "expected_sha256", None)
                current = getattr(exc, "current_sha256", None)
                if isinstance(expected, str) and isinstance(current, str):
                    raise AdminConflict(
                        code="ARTIFACT_DIGEST_CONFLICT",
                        metadata={
                            "expectedArtifactSha256": expected,
                            "currentArtifactSha256": current,
                        },
                    ) from None
                raise AdminInputInvalid(code="ADMIN_INPUT_INVALID") from None
            except OSError:
                raise AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE") from None

            try:
                tree = load_data_tree(artifact.data_dir)
                validate_tree(tree)
            except (ContentLoadError, ValueError):
                raise CharacterPackInvalid(
                    code="CHARACTER_PACK_INVALID",
                    metadata={"contract": "content-tree", "revision": quest_revision},
                ) from None
            except OSError:
                raise AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE") from None

            try:
                source = self._source_factory(artifact.data_dir)
                frame = active_shared_prompt_frame_revision(source)
                closure = resolve_character_pack(source, quest_revision, frame)
            except (ContentSourceError, CharacterPackValidationError, ValueError):
                raise CharacterPackInvalid(
                    code="CHARACTER_PACK_INVALID",
                    metadata={
                        "contract": "character-pack-closure-v1",
                        "revision": quest_revision,
                    },
                ) from None
            except OSError:
                raise AdminDependencyUnavailable(code="ADMIN_DEPENDENCY_UNAVAILABLE") from None

            yield ValidatedCharacterPackArtifact(
                data_dir=artifact.data_dir,
                artifact_sha256=artifact.artifact_sha256,
                loaded_tree=tree,
                closure=closure,
            )


__all__ = [
    "CharacterPackArtifactValidator",
    "ContentSourceFactory",
    "ValidatedCharacterPackArtifact",
]
