from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.http.readiness import assert_ready
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_release_head,
    content_releases,
    generation_profile_versions,
)
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.operations.worker_check import check_worker_dependencies

DATA = Path(__file__).parents[1] / "data"


@pytest.mark.pg
def test_ready_fails_when_release_head_is_missing(pg_content_clean) -> None:
    with pytest.raises(RuntimeError, match="release head"):
        assert_ready(pg_content_clean)


@pytest.mark.pg
def test_ready_accepts_non_empty_aggregate_release_without_credentials(
    pg_content_clean,
) -> None:
    publish(data_dir=DATA, engine=pg_content_clean)

    assert_ready(pg_content_clean, getenv=lambda _name: None)


@pytest.mark.pg
def test_ready_rejects_a_head_without_character_or_chapter_membership(
    pg_content_clean,
) -> None:
    empty_release = "release-empty"
    with pg_content_clean.begin() as connection:
        connection.execute(
            content_releases.insert().values(
                id=empty_release,
                manifest_hash=hashlib.sha256(empty_release.encode()).hexdigest(),
                published_by="test",
            )
        )
        connection.execute(
            content_release_head.insert().values(singleton=1, release_id=empty_release)
        )

    with pytest.raises(RuntimeError, match="character membership"):
        assert_ready(pg_content_clean)


@pytest.mark.pg
def test_ready_does_not_load_generation_profile_payloads(pg_content_clean) -> None:
    publish(data_dir=DATA, engine=pg_content_clean)
    with pg_content_clean.begin() as connection:
        connection.execute(generation_profile_versions.update().values(payload={}))

    assert_ready(pg_content_clean)


@pytest.mark.pg
def test_worker_check_uses_api_key_env_from_every_head_generation_profile(
    pg_content_clean,
) -> None:
    publish(data_dir=DATA, engine=pg_content_clean)

    with pytest.raises(RuntimeError, match="credential"):
        check_worker_dependencies(pg_content_clean, getenv=lambda _name: None)

    check_worker_dependencies(
        pg_content_clean,
        getenv=lambda name: "configured" if name == "GEMINI_API_KEY" else None,
    )


@pytest.mark.pg
def test_worker_check_skips_credentials_for_a_worker_that_calls_no_provider(
    pg_content_clean,
) -> None:
    """terminal-delivery는 프로바이더를 호출하지 않는다 — 없는 자격으로 배포를 막지 않는다."""

    publish(data_dir=DATA, engine=pg_content_clean)

    check_worker_dependencies(
        pg_content_clean,
        getenv=lambda _name: None,
        require_provider_credentials=False,
    )
