from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.content_control.errors import (
    ContentControlConflict,
    ContentControlInputInvalid,
    ContentPackInvalid,
)
from relationship_quest_chat.application.content_control.validation import ArtifactValidator
from tests.support.content_artifacts import write_complete_character_artifact


class ArtifactStoreBomb:
    @contextmanager
    def materialize(
        self,
        reference: str,
        *,
        expected_sha256: str,
    ) -> Any:
        raise AssertionError("malformed quest revision must not materialize an artifact")
        yield


def test_validator_yields_closure_for_a_complete_artifact(tmp_path: Path) -> None:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )

    with validator.validate(
        reference=f"artifact://{artifact.archive_path.name}",
        expected_sha256=artifact.artifact_sha256,
        quest_revision=artifact.ids.quest_revision,
    ) as validated:
        assert validated.artifact_sha256 == artifact.artifact_sha256
        assert validated.closure.quest_revision == artifact.ids.quest_revision
        assert validated.data_dir.is_dir()


def test_validator_rejects_a_digest_mismatch_as_conflict(tmp_path: Path) -> None:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )

    with pytest.raises(ContentControlConflict) as raised:
        with validator.validate(
            reference=f"artifact://{artifact.archive_path.name}",
            expected_sha256="0" * 64,
            quest_revision=artifact.ids.quest_revision,
        ):
            raise AssertionError("digest mismatch must not yield")
    assert raised.value.code == "ARTIFACT_DIGEST_MISMATCH"
    assert raised.value.metadata["expectedArtifactSha256"] == "0" * 64


def test_validator_rejects_a_malformed_quest_revision_before_materialization() -> None:
    validator = ArtifactValidator(
        ArtifactStoreBomb(),
        source_factory=FileContentSource,
    )

    with pytest.raises(ContentControlInputInvalid) as raised:
        with validator.validate(
            reference="artifact://must-not-materialize.tar",
            expected_sha256="0" * 64,
            quest_revision="bad revision/../x",
        ):
            raise AssertionError("malformed quest revision must not yield")
    assert raised.value.code == "CONTENT_INPUT_INVALID"


def test_validator_rejects_an_unknown_quest_revision_as_pack_invalid(tmp_path: Path) -> None:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )

    with pytest.raises(ContentPackInvalid) as raised:
        with validator.validate(
            reference=f"artifact://{artifact.archive_path.name}",
            expected_sha256=artifact.artifact_sha256,
            quest_revision="missing-quest-r1",
        ):
            raise AssertionError("invalid pack must not yield")
    assert raised.value.code == "CHARACTER_PACK_INVALID"
    assert raised.value.metadata["revision"] == "missing-quest-r1"
