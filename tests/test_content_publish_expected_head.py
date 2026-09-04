from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from threading import Barrier

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    chapter_versions,
    character_versions,
    content_release_head,
    content_releases,
    generation_profile_versions,
)
from relationship_quest_chat.content_cli.publish import (
    ContentReleaseHeadConflict,
    PublishReport,
    publish,
)
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection

pytestmark = pytest.mark.pg
DATA = Path(__file__).parents[1] / "data"


def current_head(engine: sa.Engine) -> str:
    with engine.connect() as conn:
        return conn.execute(sa.select(content_release_head.c.release_id)).scalar_one()


def release_count(engine: sa.Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.select(sa.func.count()).select_from(content_releases)).scalar_one()


@dataclass(frozen=True)
class ContentState:
    head: str | None
    release_count: int
    character_versions: int
    chapter_versions: int
    generation_profiles: int


def content_state(engine: sa.Engine) -> ContentState:
    with engine.connect() as conn:
        return ContentState(
            conn.execute(sa.select(content_release_head.c.release_id)).scalar_one_or_none(),
            conn.execute(sa.select(sa.func.count()).select_from(content_releases)).scalar_one(),
            conn.execute(sa.select(sa.func.count()).select_from(character_versions)).scalar_one(),
            conn.execute(sa.select(sa.func.count()).select_from(chapter_versions)).scalar_one(),
            conn.execute(
                sa.select(sa.func.count()).select_from(generation_profile_versions)
            ).scalar_one(),
        )


def _alternate_selection() -> GenerationModelConfigSelection:
    return GenerationModelConfigSelection(
        dialogue_revision="dialogue-gemini-3-6-flash-low-v1",
        assessor_revision="assessor-gemini-3-6-flash-medium-v1",
        final_revision="final-dialogue-gemini-3-6-flash-low-v1",
        user_final_revision="dialogue-gemini-3-6-flash-low-v1",
    )


def test_stale_expected_head_changes_nothing(pg_content_clean) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    second = publish(
        data_dir=DATA,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
        model_configs=_alternate_selection(),
        allow_placeholder_uids=True,
    )
    before = content_state(pg_content_clean)

    with pytest.raises(ContentReleaseHeadConflict) as raised:
        publish(
            data_dir=DATA,
            engine=pg_content_clean,
            expected_release_id=first.release_id,
            allow_placeholder_uids=True,
        )

    assert raised.value.current_release_id == second.release_id
    assert content_state(pg_content_clean) == before


def test_first_publish_concurrency_creates_one_release(pg_content_clean) -> None:
    barrier = Barrier(2)

    def run() -> PublishReport:
        barrier.wait()
        return publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(pool.map(lambda _: run(), range(2)))

    assert reports[0].release_id == reports[1].release_id
    assert sorted(r.release_created for r in reports) == [False, True]
    assert release_count(pg_content_clean) == 1


def test_subsequent_concurrency_allows_one_matching_expected_head_publish(
    pg_content_clean,
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    barrier = Barrier(2)

    def run() -> PublishReport | ContentReleaseHeadConflict:
        barrier.wait()
        try:
            return publish(
                data_dir=DATA,
                engine=pg_content_clean,
                expected_release_id=first.release_id,
                model_configs=_alternate_selection(),
                allow_placeholder_uids=True,
            )
        except ContentReleaseHeadConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))

    reports = [item for item in results if isinstance(item, PublishReport)]
    conflicts = [item for item in results if isinstance(item, ContentReleaseHeadConflict)]
    assert len(reports) == 1
    assert len(conflicts) == 1
    assert current_head(pg_content_clean) == reports[0].release_id
    assert release_count(pg_content_clean) == 2
