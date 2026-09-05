from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.storage.postgres import content_schema, schema
from relationship_quest_chat.operations.snapshot import read_operational_snapshot

pytestmark = pytest.mark.pg

CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
CHAPTER_UID = UUID("21111111-1111-4111-8111-111111111111")


def test_postgres_snapshot_returns_only_aggregate_queue_counts_and_ages(
    pg_content_clean,
    pg_clean,
) -> None:
    del pg_content_clean
    release_id = "release-operations-snapshot"
    observed_near = datetime.now(UTC)
    generation_oldest = observed_near - timedelta(seconds=120)
    assessment_oldest = observed_near - timedelta(seconds=75)

    with pg_clean.begin() as connection:
        connection.execute(
            content_schema.content_releases.insert().values(
                id=release_id,
                manifest_hash="0" * 64,
                published_by="snapshot-test",
            )
        )
        connection.execute(
            content_schema.content_release_head.insert().values(
                singleton=1,
                release_id=release_id,
            )
        )
        for number in range(1, 5):
            connection.execute(
                schema.quest_playthroughs.insert().values(
                    id=f"playthrough-ops-{number}",
                    user_id=f"user-ops-{number}",
                    character_uid=CHARACTER_UID,
                    content_release_id=release_id,
                )
            )
            connection.execute(
                schema.chapter_runs.insert().values(
                    id=f"run-ops-{number}",
                    playthrough_id=f"playthrough-ops-{number}",
                    # 소유자는 run 이 직접 든다(0004).
                    user_id=f"user-ops-{number}",
                    character_uid=CHARACTER_UID,
                    content_release_id=release_id,
                    chapter_uid=CHAPTER_UID,
                )
            )
        connection.execute(
            schema.generation_jobs.insert(),
            [
                {
                    "job_id": "job-ops-pending-oldest",
                    "run_id": "run-ops-1",
                    "turn_no": 1,
                    "client_message_id": "message-ops-1",
                    "user_text": "must never be returned",
                    "status": "PENDING",
                    "created_at": generation_oldest,
                },
                {
                    "job_id": "job-ops-pending-newer",
                    "run_id": "run-ops-2",
                    "turn_no": 1,
                    "client_message_id": "message-ops-2",
                    "user_text": "must never be returned either",
                    "status": "PENDING",
                    "created_at": observed_near - timedelta(seconds=20),
                },
                {
                    "job_id": "job-ops-failed",
                    "run_id": "run-ops-3",
                    "turn_no": 1,
                    "client_message_id": "message-ops-3",
                    "user_text": "failed secret body",
                    "status": "FAILED",
                    "created_at": observed_near - timedelta(seconds=600),
                },
                {
                    "job_id": "job-ops-ready",
                    "run_id": "run-ops-4",
                    "turn_no": 1,
                    "client_message_id": "message-ops-4",
                    "user_text": "completed secret body",
                    "status": "READY",
                    "created_at": observed_near - timedelta(seconds=900),
                },
            ],
        )
        connection.execute(
            schema.assessment_jobs.insert(),
            [
                {
                    "run_id": "run-ops-1",
                    "turn_no": 1,
                    "status": "PENDING",
                    "created_at": assessment_oldest,
                },
                {
                    "run_id": "run-ops-2",
                    "turn_no": 1,
                    "status": "FAILED",
                    "created_at": observed_near - timedelta(seconds=500),
                },
                {
                    "run_id": "run-ops-3",
                    "turn_no": 1,
                    "status": "DONE",
                    "created_at": observed_near - timedelta(seconds=800),
                },
            ],
        )

    snapshot = read_operational_snapshot(pg_clean)

    assert snapshot.content_release_id == release_id
    assert snapshot.migration_head
    assert snapshot.generation.pending == 2
    assert snapshot.generation.failed == 1
    assert snapshot.generation.oldest_pending_seconds == pytest.approx(120, abs=5)
    assert snapshot.assessment.pending == 1
    assert snapshot.assessment.failed == 1
    assert snapshot.assessment.oldest_pending_seconds == pytest.approx(75, abs=5)
    assert 0.0 <= snapshot.postgres_notification_queue_usage <= 1.0
    assert observed_near <= snapshot.observed_at <= datetime.now(UTC)
