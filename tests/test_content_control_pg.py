from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.admin_publication import (
    PostgresContentPublicationGateway,
)
from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.content_control_app import (
    register_content_control,
)
from relationship_quest_chat.application.content_control.service import (
    ContentControlService,
)
from relationship_quest_chat.application.content_control.validation import ArtifactValidator
from relationship_quest_chat.content_cli.publish import publish
from tests.support.character_pack_template import (
    DATA,
    TemplateCharacterIds,
    materialize_character_pack_template,
)
from tests.support.content_artifacts import write_data_archive
from tests.test_content_publish_expected_head import content_state

pytestmark = pytest.mark.pg

TOKEN = "content-control-pg-token"

CC_CHARACTER_IDS = TemplateCharacterIds(
    character_id="fixture-cc-api-character",
    persona_revision="fixture-cc-api-persona-r1",
    quest_revision="fixture-cc-api-quest-r1",
    chapter_ids=(
        "FIXTURE_CC_FIRST_MEETING",
        "FIXTURE_CC_FIRST_DATE",
        "FIXTURE_CC_SOME_DATE",
    ),
    profile_revisions=(
        "fixture-cc-first-meeting-profile-r1",
        "fixture-cc-first-date-profile-r1",
        "fixture-cc-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "fixture-cc-first-meeting-definition-r1",
        "fixture-cc-first-date-definition-r1",
        "fixture-cc-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "fixture-cc-first-meeting-asset-r1",
        "fixture-cc-first-date-asset-r1",
        "fixture-cc-some-date-asset-r1",
    ),
    character_uid=UUID("20000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("20000000-0000-4000-8000-000000000101"),
        UUID("20000000-0000-4000-8000-000000000102"),
        UUID("20000000-0000-4000-8000-000000000103"),
    ),
)


@pytest.fixture()
def cc(pg_content_clean, tmp_path: Path):
    data_dir = materialize_character_pack_template(tmp_path / "authored", ids=CC_CHARACTER_IDS)
    archive_path = tmp_path / "artifacts" / "cc-pack.tar"
    digest = write_data_archive(archive_path, data_dir)
    service = ContentControlService(
        ArtifactValidator(
            FileContentArtifactStore(archive_path.parent),
            source_factory=FileContentSource,
        ),
        PostgresContentPublicationGateway(pg_content_clean, allow_placeholder_uids=True),
    )
    app = FastAPI()
    register_content_control(app, service, TOKEN)
    body = {
        "artifactUri": f"artifact://{archive_path.name}",
        "artifactSha256": digest,
        "questRevision": CC_CHARACTER_IDS.quest_revision,
    }
    return TestClient(app), body, pg_content_clean


def _headers() -> dict[str, str]:
    return {"X-RQC-Content-Control-Token": TOKEN}


def test_head_publish_and_reconcile_round_trip(cc) -> None:
    client, body, engine = cc
    genesis = publish(data_dir=DATA, engine=engine, allow_placeholder_uids=True)

    head = client.get("/internal/content/v1/head", headers=_headers())
    assert head.json() == {"releaseId": genesis.release_id}

    published = client.post(
        "/internal/content/v1/publish",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )
    assert published.status_code == 200, published.text
    payload = published.json()
    assert payload["verifyStatus"] == "PASSED"
    target = payload["targetReleaseId"]

    reconciled = client.post(
        "/internal/content/v1/reconcile",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )
    assert reconciled.status_code == 200
    assert reconciled.json() == {
        "outcome": "SUCCESSOR_CURRENT",
        "targetReleaseId": target,
        "verifyStatus": "PASSED",
        "currentReleaseId": target,
    }


def test_stale_expected_head_conflicts_and_changes_nothing(cc) -> None:
    client, body, engine = cc
    genesis = publish(data_dir=DATA, engine=engine, allow_placeholder_uids=True)
    first = client.post(
        "/internal/content/v1/publish",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )
    assert first.status_code == 200
    before = content_state(engine)

    stale = client.post(
        "/internal/content/v1/publish",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "CONTENT_RELEASE_HEAD_CONFLICT"
    assert content_state(engine) == before


def test_reconcile_head_unchanged_when_no_publication_committed(cc) -> None:
    client, body, engine = cc
    genesis = publish(data_dir=DATA, engine=engine, allow_placeholder_uids=True)

    reconciled = client.post(
        "/internal/content/v1/reconcile",
        headers=_headers(),
        json=body | {"expectedReleaseId": genesis.release_id},
    )

    assert reconciled.json()["outcome"] == "HEAD_UNCHANGED"
    assert reconciled.json()["currentReleaseId"] == genesis.release_id
