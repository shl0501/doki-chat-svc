from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.content.aggregate_repository import (
    PostgresContentRepository,
)
from relationship_quest_chat.adapters.storage.postgres import schema
from relationship_quest_chat.adapters.storage.postgres.repository import (
    PostgresChapterRunRepository,
)
from relationship_quest_chat.content_cli.publish import publish
from relationship_quest_chat.ports.chapter_run_repository import ChapterRepositoryError
from tests.support.content_artifacts import materialize_repository_contract_content
from tests.test_aggregate_content_repository import DATA
from tests.test_split_run_repository_contract import (
    CHAPTER_UID,
    CHARACTER_UID,
    OTHER_CHAPTER_UID,
    OTHER_CHARACTER_UID,
    _new_run,
    _start,
)

pytestmark = pytest.mark.pg


@pytest.fixture
def published_contract(pg_clean):
    with TemporaryDirectory(prefix="rqc-run-snapshot-") as temporary:
        data_dir = materialize_repository_contract_content(Path(temporary))
        release_id = publish(
            data_dir=data_dir,
            engine=pg_clean,
            allow_placeholder_uids=True,
        ).release_id
    content_repository = PostgresContentRepository(pg_clean)
    return (
        PostgresChapterRunRepository(pg_clean),
        content_repository,
        release_id,
    )


def _run_with_content(content_repository, release_id: str, *, run_id: str = "run_snapshot01"):
    content = content_repository.run_content(
        character_uid=CHARACTER_UID,
        chapter_uid=CHAPTER_UID,
        release_id=release_id,
    )
    return replace(_new_run(run_id), content=content)


def _runtime_counts(engine) -> tuple[int, int, int, int]:
    with engine.connect() as connection:
        return tuple(
            connection.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
            for table in (
                schema.quest_playthroughs,
                schema.chapter_runs,
                schema.run_content_snapshots,
                schema.chapter_run_aggregate,
            )
        )


def test_create_run_writes_one_exact_aggregate_snapshot(published_contract, pg_clean) -> None:
    repository, content_repository, release_id = published_contract
    new_run = _run_with_content(content_repository, release_id)
    _, snapshot = _start(new_run.run_id, "FIRST_MEETING_CAFE")

    repository.create_run(new_run, initial_snapshot=snapshot)

    with pg_clean.connect() as connection:
        row = connection.execute(
            sa.select(schema.run_content_snapshots).where(
                schema.run_content_snapshots.c.run_id == new_run.run_id
            )
        ).one()
    assert row.release_id == new_run.content.ref.release_id
    assert row.character_uid == new_run.character_uid
    assert row.chapter_uid == new_run.chapter_uid
    assert row.character_version_id == new_run.content.ref.character_version_id
    assert row.chapter_version_id == new_run.content.ref.chapter_version_id
    assert (
        row.generation_profile_version_id
        == new_run.content.ref.generation_profile_version_id
    )
    assert _runtime_counts(pg_clean) == (1, 1, 1, 1)


@pytest.mark.parametrize("mismatch", ["release", "character_version", "chapter_owner"])
def test_create_run_revalidates_exact_release_membership_and_rolls_back(
    published_contract, pg_clean, mismatch: str
) -> None:
    repository, content_repository, release_id = published_contract
    new_run = _run_with_content(content_repository, release_id, run_id=f"run_bad_{mismatch}")
    original = new_run.content
    other = content_repository.run_content(
        character_uid=OTHER_CHARACTER_UID,
        chapter_uid=OTHER_CHAPTER_UID,
        release_id=release_id,
    )
    if mismatch == "release":
        other_release = publish(
            data_dir=DATA,
            engine=pg_clean,
            allow_placeholder_uids=True,
        ).release_id
        foreign = content_repository.run_content(
            character_uid=content_repository.list_characters(limit=1).items[0].character_uid,
            chapter_uid=content_repository.character_detail(
                content_repository.list_characters(limit=1).items[0].character_uid,
                release_id=other_release,
            ).chapters[0].chapter_uid,
            release_id=other_release,
        )
        bad_ref = replace(original.ref, chapter_version_id=foreign.ref.chapter_version_id)
        mixed = replace(
            original,
            ref=bad_ref,
            chapter=replace(
                original.chapter,
                version_id=foreign.ref.chapter_version_id,
            ),
        )
    elif mismatch == "character_version":
        bad_ref = replace(original.ref, character_version_id=other.ref.character_version_id)
        mixed = replace(
            original,
            ref=bad_ref,
            character=replace(
                original.character,
                version_id=other.ref.character_version_id,
            ),
        )
    else:
        bad_ref = replace(
            original.ref,
            chapter_version_id=other.ref.chapter_version_id,
            generation_profile_version_id=other.ref.generation_profile_version_id,
        )
        mixed = replace(
            original,
            ref=bad_ref,
            chapter=other.chapter,
            generation=other.generation,
        )
        new_run = replace(new_run, chapter_uid=OTHER_CHAPTER_UID)
    new_run = replace(new_run, content=mixed)
    _, snapshot = _start(new_run.run_id, "FIRST_MEETING_CAFE")

    with pytest.raises(ChapterRepositoryError, match="exact release selection"):
        repository.create_run(new_run, initial_snapshot=snapshot)

    assert _runtime_counts(pg_clean) == (0, 0, 0, 0)


def test_run_remains_pinned_when_release_head_changes(published_contract, pg_clean) -> None:
    repository, content_repository, release_id = published_contract
    new_run = _run_with_content(content_repository, release_id, run_id="run_head_race")
    _, snapshot = _start(new_run.run_id, "FIRST_MEETING_CAFE")
    publish(data_dir=DATA, engine=pg_clean, allow_placeholder_uids=True)

    repository.create_run(new_run, initial_snapshot=snapshot)

    assert repository.load_run(new_run.run_id).content == new_run.content
