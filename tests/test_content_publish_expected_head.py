from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Barrier
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
    content_release_head,
    content_release_pointers,
    content_releases,
)
from relationship_quest_chat.content_cli.publish import (
    ContentReleaseHeadConflict,
    PublishReport,
    publish,
)
from tests.support.character_pack_template import (
    DATA,
    TemplateCharacterIds,
    materialize_character_pack_template,
)

pytestmark = pytest.mark.pg

THIRD_CHARACTER_IDS = TemplateCharacterIds(
    character_id="fixture-z-post-deployment-character",
    persona_revision="fixture-z-post-deployment-persona-r1",
    quest_revision="fixture-z-post-deployment-quest-r1",
    chapter_ids=(
        "FIXTURE_Z_FIRST_MEETING",
        "FIXTURE_Z_FIRST_DATE",
        "FIXTURE_Z_SOME_DATE",
    ),
    profile_revisions=(
        "fixture-z-first-meeting-profile-r1",
        "fixture-z-first-date-profile-r1",
        "fixture-z-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "fixture-z-first-meeting-definition-r1",
        "fixture-z-first-date-definition-r1",
        "fixture-z-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "fixture-z-first-meeting-asset-r1",
        "fixture-z-first-date-asset-r1",
        "fixture-z-some-date-asset-r1",
    ),
    character_uid=UUID("40000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("40000000-0000-4000-8000-000000000101"),
        UUID("40000000-0000-4000-8000-000000000102"),
        UUID("40000000-0000-4000-8000-000000000103"),
    ),
)

FOURTH_CHARACTER_IDS = TemplateCharacterIds(
    character_id="fixture-y-post-deployment-character",
    persona_revision="fixture-y-post-deployment-persona-r1",
    quest_revision="fixture-y-post-deployment-quest-r1",
    chapter_ids=(
        "FIXTURE_Y_FIRST_MEETING",
        "FIXTURE_Y_FIRST_DATE",
        "FIXTURE_Y_SOME_DATE",
    ),
    profile_revisions=(
        "fixture-y-first-meeting-profile-r1",
        "fixture-y-first-date-profile-r1",
        "fixture-y-some-date-profile-r1",
    ),
    chapter_definition_revisions=(
        "fixture-y-first-meeting-definition-r1",
        "fixture-y-first-date-definition-r1",
        "fixture-y-some-date-definition-r1",
    ),
    chapter_asset_revisions=(
        "fixture-y-first-meeting-asset-r1",
        "fixture-y-first-date-asset-r1",
        "fixture-y-some-date-asset-r1",
    ),
    character_uid=UUID("50000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("50000000-0000-4000-8000-000000000101"),
        UUID("50000000-0000-4000-8000-000000000102"),
        UUID("50000000-0000-4000-8000-000000000103"),
    ),
)


@dataclass(frozen=True, slots=True)
class ContentState:
    head: str | None
    definition_count: int
    release_count: int
    pointers: tuple[tuple[str, str, str, str | None, str, datetime], ...]
    release_pointers: tuple[tuple[str, str, str, str, str | None], ...]


def content_state(engine: sa.Engine) -> ContentState:
    with engine.connect() as conn:
        head = conn.execute(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        ).scalar_one_or_none()
        definition_count = conn.execute(
            sa.select(sa.func.count()).select_from(content_definitions)
        ).scalar_one()
        release_count = conn.execute(
            sa.select(sa.func.count()).select_from(content_releases)
        ).scalar_one()
        pointers = tuple(
            tuple(row)
            for row in conn.execute(
                sa.select(
                    content_pointers.c.kind,
                    content_pointers.c["key"],
                    content_pointers.c.state,
                    content_pointers.c.revision,
                    content_pointers.c.updated_by_release_id,
                    content_pointers.c.updated_at,
                ).order_by(content_pointers.c.kind, content_pointers.c["key"])
            )
        )
        release_pointers = tuple(
            tuple(row)
            for row in conn.execute(
                sa.select(
                    content_release_pointers.c.release_id,
                    content_release_pointers.c.kind,
                    content_release_pointers.c["key"],
                    content_release_pointers.c.state,
                    content_release_pointers.c.revision,
                ).order_by(
                    content_release_pointers.c.release_id,
                    content_release_pointers.c.kind,
                    content_release_pointers.c["key"],
                )
            )
        )
    return ContentState(
        head=head,
        definition_count=definition_count,
        release_count=release_count,
        pointers=pointers,
        release_pointers=release_pointers,
    )


def current_head(engine: sa.Engine) -> str:
    with engine.connect() as conn:
        return conn.execute(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        ).scalar_one()


def release_count(engine: sa.Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.select(sa.func.count()).select_from(content_releases)).scalar_one()


def test_matching_expected_head_publishes(pg_content_clean, tmp_path: Path) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)

    second = publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
    )

    assert second.release_id != first.release_id


def test_stale_expected_head_changes_nothing(pg_content_clean, tmp_path: Path) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
    publish(data_dir=expanded, engine=pg_content_clean, expected_release_id=first.release_id)
    before = content_state(pg_content_clean)

    with pytest.raises(ContentReleaseHeadConflict) as raised:
        publish(
            data_dir=DATA,
            engine=pg_content_clean,
            expected_release_id=first.release_id,
        )

    assert raised.value.expected_release_id == first.release_id
    assert raised.value.current_release_id == before.head
    assert content_state(pg_content_clean) == before


def test_same_manifest_does_not_clean_stale_expected_head(pg_content_clean, tmp_path: Path) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
    second = publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
    )

    with pytest.raises(ContentReleaseHeadConflict):
        publish(
            data_dir=expanded,
            engine=pg_content_clean,
            expected_release_id=first.release_id,
        )

    assert current_head(pg_content_clean) == second.release_id


def test_none_keeps_existing_same_manifest_idempotency(pg_content_clean) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)

    repeat = publish(data_dir=DATA, engine=pg_content_clean)

    assert repeat == PublishReport(
        created=0,
        unchanged=first.created,
        pointers_updated=0,
        release_id=first.release_id,
    )


def test_advisory_lock_allows_only_one_matching_expected_head_publish(
    pg_content_clean, tmp_path: Path
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean)
    tree_a = materialize_character_pack_template(tmp_path / "a", ids=THIRD_CHARACTER_IDS)
    tree_b = materialize_character_pack_template(tmp_path / "b", ids=FOURTH_CHARACTER_IDS)
    before_release_count = release_count(pg_content_clean)
    barrier = Barrier(2)

    def run_publish(tree: Path) -> PublishReport | ContentReleaseHeadConflict:
        barrier.wait()
        try:
            return publish(
                data_dir=tree,
                engine=pg_content_clean,
                expected_release_id=first.release_id,
            )
        except ContentReleaseHeadConflict as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run_publish, (tree_a, tree_b)))

    reports = [result for result in results if isinstance(result, PublishReport)]
    conflicts = [result for result in results if isinstance(result, ContentReleaseHeadConflict)]
    assert len(reports) == 1
    assert len(conflicts) == 1
    assert current_head(pg_content_clean) == reports[0].release_id
    assert conflicts[0].current_release_id == reports[0].release_id
    assert release_count(pg_content_clean) == before_release_count + 1
