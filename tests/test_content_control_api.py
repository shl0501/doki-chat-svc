from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.content_control_app import (
    register_content_control,
)
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
)
from relationship_quest_chat.application.content_control.validation import ArtifactValidator
from relationship_quest_chat.ports.content_publication import (
    PublicationHeadConflict,
    PublicationResult,
)
from tests.support.content_artifacts import write_complete_character_artifact

TOKEN = "content-control-test-token"
RELEASE_A = f"release-{'a' * 32}"
RELEASE_B = f"release-{'b' * 32}"


class FakeGateway:
    def __init__(self) -> None:
        self.head_value: str | None | Exception = RELEASE_A
        self.publish_result: PublicationResult | Exception = PublicationResult(
            release_id=RELEASE_B
        )

    def current_head(self):
        if isinstance(self.head_value, Exception):
            raise self.head_value
        return self.head_value

    def publish(self, *, data_dir, expected_release_id):
        if isinstance(self.publish_result, Exception):
            raise self.publish_result
        return self.publish_result

    def verify(self, *, data_dir):
        return ()

    def reconcile_successor(self, *, loaded_tree, expected_release_id):
        return None


@pytest.fixture()
def harness(tmp_path: Path):
    artifact = write_complete_character_artifact(tmp_path)
    gateway = FakeGateway()
    service = ContentControlService(
        ArtifactValidator(
            FileContentArtifactStore(artifact.archive_path.parent),
            source_factory=FileContentSource,
        ),
        gateway,
    )
    app = FastAPI()
    register_content_control(app, service, TOKEN)
    return TestClient(app), artifact, gateway


def _body(artifact) -> dict[str, str]:
    return {
        "artifactUri": f"artifact://{artifact.archive_path.name}",
        "artifactSha256": artifact.artifact_sha256,
        "questRevision": artifact.ids.quest_revision,
    }


def test_missing_token_is_401_with_the_error_envelope(harness) -> None:
    client, _artifact, _gateway = harness
    response = client.get("/internal/content/v1/head")
    assert response.status_code == 401
    payload = response.json()
    assert payload["error"]["code"] == "CONTENT_CONTROL_AUTHENTICATION_FAILED"
    assert "metadata" not in payload["error"]


def test_wrong_token_is_401(harness) -> None:
    client, _artifact, _gateway = harness
    response = client.get(
        "/internal/content/v1/head",
        headers={"X-RQC-Content-Control-Token": "wrong"},
    )
    assert response.status_code == 401


def test_head_returns_the_current_release(harness) -> None:
    client, _artifact, _gateway = harness
    response = client.get(
        "/internal/content/v1/head",
        headers={"X-RQC-Content-Control-Token": TOKEN},
    )
    assert response.status_code == 200
    assert response.json() == {"releaseId": RELEASE_A}


def test_head_dependency_failure_is_503_with_the_bounded_error_envelope(harness) -> None:
    client, _artifact, gateway = harness
    gateway.head_value = sa.exc.OperationalError(
        "SELECT persona FROM content",
        {"persona": "private persona body"},
        RuntimeError("database unavailable"),
    )

    response = TestClient(client.app, raise_server_exceptions=False).get(
        "/internal/content/v1/head",
        headers={"X-RQC-Content-Control-Token": TOKEN},
    )

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "CONTENT_DEPENDENCY_UNAVAILABLE",
            "message": "content control dependency unavailable",
        }
    }


def test_non_content_control_exceptions_are_not_swallowed(harness) -> None:
    client, _artifact, _gateway = harness

    @client.app.get("/public-failure")
    def public_failure() -> None:
        raise RuntimeError("public route failed")

    response = TestClient(client.app, raise_server_exceptions=False).get("/public-failure")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"


def test_validate_returns_the_closure_report(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/validate",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["closureDigest"] == payload["closureReport"]["closureDigest"]
    assert payload["closureReport"]["questRevision"] == artifact.ids.quest_revision


def test_validate_rejects_unknown_fields(harness) -> None:
    client, artifact, _gateway = harness
    body = _body(artifact) | {"unexpected": "x"}
    response = client.post(
        "/internal/content/v1/validate",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=body,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CONTENT_INPUT_INVALID"


def test_publish_succeeds_and_reports_verify(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/publish",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": RELEASE_A},
    )
    assert response.status_code == 200
    assert response.json() == {
        "targetReleaseId": RELEASE_B,
        "verifyStatus": "PASSED",
        "errorCode": None,
    }


def test_publish_head_conflict_is_409_with_bounded_metadata(harness) -> None:
    client, artifact, gateway = harness
    gateway.publish_result = PublicationHeadConflict(
        expected_release_id=RELEASE_A, current_release_id=RELEASE_B
    )
    response = client.post(
        "/internal/content/v1/publish",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": RELEASE_A},
    )
    assert response.status_code == 409
    payload = response.json()
    assert payload["error"]["code"] == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert payload["error"]["metadata"] == {
        "expectedReleaseId": RELEASE_A,
        "currentReleaseId": RELEASE_B,
    }


def test_publish_requires_a_release_id_pattern(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/publish",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": "not-a-release"},
    )
    assert response.status_code == 422


def test_reconcile_reports_head_unchanged(harness) -> None:
    client, artifact, _gateway = harness
    response = client.post(
        "/internal/content/v1/reconcile",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=_body(artifact) | {"expectedReleaseId": RELEASE_A},
    )
    assert response.status_code == 200
    assert response.json() == {
        "outcome": "HEAD_UNCHANGED",
        "targetReleaseId": None,
        "verifyStatus": None,
        "currentReleaseId": RELEASE_A,
    }


def test_digest_mismatch_is_409(harness) -> None:
    client, artifact, _gateway = harness
    body = _body(artifact) | {"artifactSha256": "0" * 64}
    response = client.post(
        "/internal/content/v1/validate",
        headers={"X-RQC-Content-Control-Token": TOKEN},
        json=body,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ARTIFACT_DIGEST_MISMATCH"


def test_public_app_does_not_mount_content_control_without_the_token(monkeypatch) -> None:
    monkeypatch.delenv("RQC_CONTENT_CONTROL_TOKEN", raising=False)
    import importlib

    from relationship_quest_chat.adapters.http import app as app_module

    importlib.reload(app_module)
    paths = {route.path for route in app_module.app.routes}
    assert not any(path.startswith("/internal/content/") for path in paths)
