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
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.postgres import admin_schema
from relationship_quest_chat.adapters.storage.postgres.admin_repository import (
    PostgresAdminRepository,
)
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.application.admin.assembly import assemble_admin_application
from relationship_quest_chat.content_cli.publish import publish
from tests.support.character_pack_template import DATA
from tests.support.content_artifacts import write_complete_character_artifact
from tests.test_content_publish_expected_head import content_state
from tests.test_poc_live_generation import ScriptedPipeline, ScriptedPipelineFactory

pytestmark = pytest.mark.pg

TOKEN = "task10-private-admin-token"
OWNER = "task10-owner"
AUTHOR = "task10-author"
REVIEWER = "task10-reviewer"
PUBLISHER = "task10-production-publisher"
OLD_RUN_ID = "run_task10_before_promotion"
SOURCE_RELEASE_ID = f"release-{'c' * 32}"

EXPECTED_OLD_RUN_PINS = {
    "quest": "han-seoyun-quest-v9",
    "persona": "han-seoyun-musical-r6",
    "relationship_profile": "han-seoyun-first-meeting-r2",
    "chapter_definition": "first-meeting-cafe-han-musical-v7",
    "chapter_asset": "first-meeting-cafe-context-v2",
    "scene_activity": "musical-v1",
    "terminal_activity": "musical-v1",
    "prerequisite_activity": "musical-v1",
    "split_prompt_bundle": "first-meeting-generic-r5-v8",
    "dialogue_model_config": "dialogue-gemini-3-6-flash-minimal-v1",
    "assessor_model_config": "assessor-gemini-3-6-flash-low-v1",
    "final_model_config": "final-dialogue-gemini-3-6-flash-minimal-v1",
    "prompt_frame": "split-frame-r5-v8",
}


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


def _runtime_store(engine: sa.Engine, source: PostgresContentSource) -> RunStore:
    return RunStore(
        pipeline_factory=ScriptedPipelineFactory(ScriptedPipeline()),
        repository=PostgresChapterRunRepository(engine, content_source=source),
        content_source=source,
    )


def test_production_character_pack_promotion_is_atomic_idempotent_and_preserves_old_run_pins(
    pg_content_clean: sa.Engine,
    pg_admin_clean: sa.Engine,
    pg_clean: sa.Engine,
    tmp_path: Path,
) -> None:
    assert pg_content_clean is pg_admin_clean is pg_clean
    engine = pg_clean

    # 1. Publish the baseline and create a runtime run pinned to that release.
    baseline = publish(data_dir=DATA, engine=engine)
    baseline_state = content_state(engine)
    baseline_source = PostgresContentSource(engine)
    old_store = _runtime_store(engine, baseline_source)
    created_run = old_store.create(
        character_id="han-seoyun",
        chapter_id="FIRST_MEETING_CAFE",
        run_id=OLD_RUN_ID,
    )
    old_repository = PostgresChapterRunRepository(engine, content_source=baseline_source)
    old_run_before = old_repository.load_run(created_run["runId"])
    assert old_run_before.content_release_id == baseline.release_id
    assert dict(old_run_before.content_revisions) == EXPECTED_OLD_RUN_PINS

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
            assert closure["characterId"] == artifact.ids.character_id
            assert closure["questRevision"] == artifact.ids.quest_revision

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
            assert new_source.pointer_with_release("quest", artifact.ids.character_id) == (
                artifact.ids.quest_revision,
                target_release_id,
            )
            catalog = _runtime_store(engine, new_source).character_catalog(
                artifact.ids.character_id
            )
            assert catalog["characterId"] == artifact.ids.character_id
            assert [chapter["chapterId"] for chapter in catalog["chapters"]] == list(
                artifact.ids.chapter_ids
            )

            # 8. The pre-promotion run retains its release and every exact revision pin.
            old_run_after = PostgresChapterRunRepository(
                engine,
                content_source=new_source,
            ).load_run(OLD_RUN_ID)
            assert old_run_after.content_release_id == baseline.release_id
            assert old_run_after.content_release_id != target_release_id
            assert dict(old_run_after.content_revisions) == EXPECTED_OLD_RUN_PINS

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
