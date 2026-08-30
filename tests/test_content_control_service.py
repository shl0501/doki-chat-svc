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
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
    PublishResult,
    ReconcileResult,
    ValidateResult,
)
from relationship_quest_chat.application.content_control.validation import ArtifactValidator
from relationship_quest_chat.ports.content_publication import (
    PublicationHeadConflict,
    PublicationResult,
    ReconciledRelease,
    VerificationFinding,
)
from tests.support.content_artifacts import write_complete_character_artifact

RELEASE_A = f"release-{'a' * 32}"
RELEASE_B = f"release-{'b' * 32}"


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


class FakeGateway:
    def __init__(self) -> None:
        self.head_value: str | None = RELEASE_A
        self.publish_result: PublicationResult | Exception = PublicationResult(
            release_id=RELEASE_B
        )
        self.verify_findings: tuple[VerificationFinding, ...] = ()
        self.reconciled: ReconciledRelease | None = None
        self.publish_calls: list[dict[str, object]] = []
        self.verify_calls: list[Path] = []

    def current_head(self) -> str | None:
        return self.head_value

    def publish(self, *, data_dir, expected_release_id):
        self.publish_calls.append(
            {"data_dir": data_dir, "expected_release_id": expected_release_id}
        )
        if isinstance(self.publish_result, Exception):
            raise self.publish_result
        return self.publish_result

    def verify(self, *, data_dir):
        self.verify_calls.append(data_dir)
        return self.verify_findings

    def reconcile_successor(self, *, loaded_tree, expected_release_id):
        return self.reconciled


def _service(tmp_path: Path, gateway: FakeGateway) -> tuple[ContentControlService, object]:
    artifact = write_complete_character_artifact(tmp_path)
    validator = ArtifactValidator(
        FileContentArtifactStore(artifact.archive_path.parent),
        source_factory=FileContentSource,
    )
    return ContentControlService(validator, gateway), artifact


def _args(artifact) -> dict[str, str]:
    return {
        "artifact_uri": f"artifact://{artifact.archive_path.name}",
        "artifact_sha256": artifact.artifact_sha256,
        "quest_revision": artifact.ids.quest_revision,
    }


def test_head_returns_the_current_release(tmp_path: Path) -> None:
    gateway = FakeGateway()
    service, _ = _service(tmp_path, gateway)

    assert service.head() == RELEASE_A


def test_validate_returns_the_closure_report(tmp_path: Path) -> None:
    service, artifact = _service(tmp_path, FakeGateway())

    result = service.validate(**_args(artifact))

    assert isinstance(result, ValidateResult)
    assert result.closure_report["closureDigest"] == result.closure_digest
    assert result.closure_report["questRevision"] == artifact.ids.quest_revision


def test_publish_passes_the_exact_expected_release_id(tmp_path: Path) -> None:
    gateway = FakeGateway()
    service, artifact = _service(tmp_path, gateway)

    result = service.publish(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == PublishResult(
        target_release_id=RELEASE_B, verify_status="PASSED", error_code=None
    )
    assert gateway.publish_calls[0]["expected_release_id"] == RELEASE_A
    assert len(gateway.verify_calls) == 1


def test_publish_reports_verify_failure_without_hiding_the_release(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.verify_findings = (
        VerificationFinding(kind="quest", key="k1", reason="hash_mismatch"),
    )
    service, artifact = _service(tmp_path, gateway)

    result = service.publish(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == PublishResult(
        target_release_id=RELEASE_B,
        verify_status="FAILED",
        error_code="CONTENT_VERIFY_FAILED",
    )


def test_publish_translates_a_head_conflict(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.publish_result = PublicationHeadConflict(
        expected_release_id=RELEASE_A, current_release_id=RELEASE_B
    )
    service, artifact = _service(tmp_path, gateway)

    with pytest.raises(ContentControlConflict) as raised:
        service.publish(**_args(artifact), expected_release_id=RELEASE_A)
    assert raised.value.code == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert raised.value.metadata["expectedReleaseId"] == RELEASE_A
    assert raised.value.metadata["currentReleaseId"] == RELEASE_B


def test_reconcile_head_unchanged(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = RELEASE_A
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="HEAD_UNCHANGED",
        target_release_id=None,
        verify_status=None,
        current_release_id=RELEASE_A,
    )
    assert gateway.verify_calls == []


def test_reconcile_successor_current_runs_verify(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = RELEASE_B
    gateway.reconciled = ReconciledRelease(release_id=RELEASE_B, is_current=True)
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="SUCCESSOR_CURRENT",
        target_release_id=RELEASE_B,
        verify_status="PASSED",
        current_release_id=RELEASE_B,
    )
    assert len(gateway.verify_calls) == 1


def test_reconcile_successor_superseded_does_not_verify(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = f"release-{'c' * 32}"
    gateway.reconciled = ReconciledRelease(release_id=RELEASE_B, is_current=False)
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="SUCCESSOR_SUPERSEDED",
        target_release_id=RELEASE_B,
        verify_status=None,
        current_release_id=f"release-{'c' * 32}",
    )
    assert gateway.verify_calls == []


def test_reconcile_no_safe_successor(tmp_path: Path) -> None:
    gateway = FakeGateway()
    gateway.head_value = f"release-{'c' * 32}"
    gateway.reconciled = None
    service, artifact = _service(tmp_path, gateway)

    result = service.reconcile(**_args(artifact), expected_release_id=RELEASE_A)

    assert result == ReconcileResult(
        outcome="NO_SAFE_SUCCESSOR",
        target_release_id=None,
        verify_status=None,
        current_release_id=f"release-{'c' * 32}",
    )
    assert gateway.verify_calls == []
