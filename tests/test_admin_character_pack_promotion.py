from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from relationship_quest_chat.adapters.content.admin_publication import (
    PostgresContentPublicationGateway,
)
from relationship_quest_chat.adapters.content.artifact_store import FileContentArtifactStore
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.http.admin_app import create_admin_app
from relationship_quest_chat.adapters.http.admin_main import bootstrap_admin
from relationship_quest_chat.adapters.storage.postgres import admin_schema
from relationship_quest_chat.adapters.storage.postgres.admin_repository import (
    PostgresAdminRepository,
)
from relationship_quest_chat.application.admin.assembly import assemble_admin_application
from relationship_quest_chat.content_cli.publish import publish
from tests.support.character_pack_template import DATA
from tests.support.content_artifacts import write_complete_character_artifact
from tests.test_content_publish_expected_head import content_state

pytestmark = pytest.mark.pg

TOKEN = "task10-private-admin-token"
OWNER = "task10-owner"
AUTHOR = "task10-author"
REVIEWER = "task10-reviewer"
PUBLISHER = "task10-production-publisher"
SOURCE_RELEASE_ID = f"release-{'c' * 32}"

def _headers(actor_id: str, operation: str) -> dict[str, str]:
    return {
        "X-RQC-Admin-Token": TOKEN,
        "X-Actor-Id": actor_id,
        "X-Request-Id": f"request-{operation}",
        "Idempotency-Key": f"idem-{operation}",
    }


def _assert_status(response, expected: int) -> dict[str, object]:
    assert response.status_code == expected, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


def _audit_identity(
    engine: sa.Engine,
    *,
    action: str,
) -> tuple[str, str | None, str | None, Mapping[str, object]]:
    with engine.connect() as connection:
        row = connection.execute(
            sa.select(
                admin_schema.audit_events.c.actor_id,
                admin_schema.audit_events.c.request_id,
                admin_schema.audit_events.c.idempotency_key,
                admin_schema.audit_events.c.metadata,
            ).where(admin_schema.audit_events.c.action == action)
        ).one()
    return row.actor_id, row.request_id, row.idempotency_key, row.metadata


def _audit_count(engine: sa.Engine, action: str) -> int:
    with engine.connect() as connection:
        return connection.execute(
            sa.select(sa.func.count())
            .select_from(admin_schema.audit_events)
            .where(admin_schema.audit_events.c.action == action)
        ).scalar_one()


def test_production_character_pack_promotion_is_atomic_idempotent_and_uid_addressed(
    pg_content_clean: sa.Engine,
    pg_admin_clean: sa.Engine,
    pg_clean: sa.Engine,
    tmp_path: Path,
) -> None:
    assert pg_content_clean is pg_admin_clean is pg_clean
    engine = pg_clean

    # 1. Publish the baseline and pin the release-head state used by promotion.
    baseline = publish(data_dir=DATA, engine=engine)
    baseline_state = content_state(engine)

    # 2. Build one immutable complete Character Pack archive with the full manifest.
    artifact = write_complete_character_artifact(tmp_path)
    artifact.archive_path.chmod(0o444)
    repository = PostgresAdminRepository(engine)
    try:
        # 3. Bootstrap the owner and grant distinct workflow identities.
        bootstrap_admin(repository, owner_id=OWNER)
        application = assemble_admin_application(
            repository=repository,
            artifact_store=FileContentArtifactStore(artifact.archive_path.parent),
            publication_gateway=PostgresContentPublicationGateway(engine),
            source_factory=FileContentSource,
            environment="production",
        )
        with TestClient(
            create_admin_app(application, TOKEN, actor_repository=repository),
            raise_server_exceptions=False,
        ) as client:
            for actor_id, role in (
                (AUTHOR, "AUTHOR"),
                (REVIEWER, "REVIEWER"),
                (PUBLISHER, "PRODUCTION_PUBLISHER"),
            ):
                granted = client.post(
                    f"/admin/v1/rbac/principals/{actor_id}/roles",
                    headers=_headers(OWNER, f"grant-{role.lower()}"),
                    json={"role": role, "reason": "Task 10 production proof"},
                )
                assert _assert_status(granted, 200) == {
                    "actorId": actor_id,
                    "role": role,
                }

            # 4. Drive Draft create, deterministic validation, submit, and approval.
            created = _assert_status(
                client.post(
                    "/admin/v1/drafts",
                    headers=_headers(AUTHOR, "create-draft"),
                    json={
                        "artifactUri": f"artifact://{artifact.archive_path.name}",
                        "artifactSha256": artifact.artifact_sha256,
                        "questRevision": artifact.ids.quest_revision,
                        "releaseNotes": "Task 10 production promotion proof",
                    },
                ),
                201,
            )
            draft_id = str(created["draftId"])
            assert created["state"] == "DRAFT"
            assert created["draftVersion"] == 1

            validated = _assert_status(
                client.post(
                    f"/admin/v1/drafts/{draft_id}/validate",
                    headers=_headers(AUTHOR, "validate-draft"),
                    json={"expectedDraftVersion": 1},
                ),
                200,
            )
            assert validated["state"] == "VALIDATED"
            closure = validated["closureReport"]
            assert isinstance(closure, dict)
            assert closure["characterUid"] == str(artifact.ids.character_uid)
            assert closure["questRevision"] == artifact.ids.quest_revision
            assert closure["chapterUids"] == [
                str(chapter_uid) for chapter_uid in artifact.ids.chapter_uids
            ]

            submitted = _assert_status(
                client.post(
                    f"/admin/v1/drafts/{draft_id}/submit",
                    headers=_headers(AUTHOR, "submit-draft"),
                    json={"draftVersion": 1},
                ),
                200,
            )
            assert submitted["state"] == "SUBMITTED"

            approved = _assert_status(
                client.post(
                    f"/admin/v1/drafts/{draft_id}/approve",
                    headers=_headers(REVIEWER, "approve-draft"),
                    json={
                        "draftVersion": 1,
                        "reason": "Exact immutable artifact and closure approved",
                    },
                ),
                200,
            )
            assert approved["state"] == "APPROVED"
            review_id = str(approved["reviewId"])

            # 5. Production-promote with the exact current head and source lineage.
            promotion_body = {
                "draftVersion": 1,
                "expectedReleaseId": baseline.release_id,
                "sourceEnvironment": "canary",
                "sourceReleaseId": SOURCE_RELEASE_ID,
            }
            promotion_headers = _headers(PUBLISHER, "promote-production")
            promoted = _assert_status(
                client.post(
                    f"/admin/v1/drafts/{draft_id}/promotions",
                    headers=promotion_headers,
                    json=promotion_body,
                ),
                200,
            )

            # 6. Prove PUBLISHED/PASSED, audit identity, and exactly one new release.
            assert promoted["state"] == "PUBLISHED"
            assert promoted["verifyStatus"] == "PASSED"
            assert promoted["environment"] == "production"
            assert promoted["sourceEnvironment"] == "canary"
            assert promoted["sourceReleaseId"] == SOURCE_RELEASE_ID
            target_release_id = str(promoted["targetReleaseId"])
            assert target_release_id != baseline.release_id

            published_state = content_state(engine)
            assert published_state.head == target_release_id
            assert published_state.release_count == baseline_state.release_count + 1

            assert _audit_identity(engine, action="DRAFT_CREATED")[:3] == (
                AUTHOR,
                "request-create-draft",
                "idem-create-draft",
            )
            assert _audit_identity(engine, action="DRAFT_VALIDATED")[:3] == (
                AUTHOR,
                "request-validate-draft",
                "idem-validate-draft",
            )
            assert _audit_identity(engine, action="DRAFT_SUBMITTED")[:3] == (
                AUTHOR,
                "request-submit-draft",
                "idem-submit-draft",
            )
            approved_audit = _audit_identity(engine, action="DRAFT_APPROVED")
            assert approved_audit[:3] == (
                REVIEWER,
                "request-approve-draft",
                "idem-approve-draft",
            )
            assert approved_audit[3]["reviewId"] == review_id
            for action in (
                "PROMOTION_INTENT",
                "PROMOTION_PUBLICATION_STARTED",
                "PROMOTION_PUBLISHED",
            ):
                assert _audit_identity(engine, action=action)[:3] == (
                    PUBLISHER,
                    "request-promote-production",
                    "idem-promote-production",
                )

            # 7. Resolve the newly promoted character from the new release head.
            new_source = PostgresContentSource(engine)
            assert new_source.pointer_with_release(
                "quest", str(artifact.ids.character_uid)
            ) == (
                artifact.ids.quest_revision,
                target_release_id,
            )

            # 9. Same-key replay creates neither a release nor another promotion intent.
            intent_count = _audit_count(engine, "PROMOTION_INTENT")
            replay_state = content_state(engine)
            replayed = _assert_status(
                client.post(
                    f"/admin/v1/drafts/{draft_id}/promotions",
                    headers=promotion_headers,
                    json=promotion_body,
                ),
                200,
            )
            assert replayed == promoted
            assert content_state(engine) == replay_state
            assert _audit_count(engine, "PROMOTION_INTENT") == intent_count == 1

            # 10. A new stale key conflicts with complete content state unchanged.
            before_stale = content_state(engine)
            stale = _assert_status(
                client.post(
                    f"/admin/v1/drafts/{draft_id}/promotions",
                    headers=_headers(PUBLISHER, "promote-stale-head"),
                    json=promotion_body,
                ),
                409,
            )
            assert stale == {
                "error": {
                    "code": "CONTENT_RELEASE_HEAD_CONFLICT",
                    "message": "admin conflict",
                    "metadata": {
                        "expectedReleaseId": baseline.release_id,
                        "currentReleaseId": target_release_id,
                    },
                }
            }
            assert content_state(engine) == before_stale
    finally:
        repository.dispose()
