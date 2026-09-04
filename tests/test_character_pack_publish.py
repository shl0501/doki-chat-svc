from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    characters,
    content_releases,
    release_characters,
)
from relationship_quest_chat.content_cli.publish import publish, verify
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
    chapter_ids=("FIXTURE_Z_FIRST_MEETING", "FIXTURE_Z_FIRST_DATE", "FIXTURE_Z_SOME_DATE"),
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
    character_uid=UUID("30000000-0000-4000-8000-000000000001"),
    chapter_uids=(
        UUID("30000000-0000-4000-8000-000000000101"),
        UUID("30000000-0000-4000-8000-000000000102"),
        UUID("30000000-0000-4000-8000-000000000103"),
    ),
)


def test_character_pack_publish_adds_uid_owned_aggregate_membership(
    pg_content_clean, tmp_path: Path
) -> None:
    first = publish(data_dir=DATA, engine=pg_content_clean, allow_placeholder_uids=True)
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)

    second = publish(
        data_dir=expanded,
        engine=pg_content_clean,
        expected_release_id=first.release_id,
        allow_placeholder_uids=True,
    )

    assert second.release_created is True
    # 박세라 FREE_CHAT 영상통화 챕터가 4번째로 붙어 기존 챕터가 15→16이다.
    assert (second.characters, second.chapters) == (6, 19)
    assert verify(data_dir=expanded, engine=pg_content_clean) == ()
    with pg_content_clean.connect() as conn:
        assert (
            conn.execute(
                sa.select(sa.func.count())
                .select_from(characters)
                .where(characters.c.character_uid == THIRD_CHARACTER_IDS.character_uid)
            ).scalar_one()
            == 1
        )
        assert (
            conn.execute(
                sa.select(sa.func.count())
                .select_from(release_characters)
                .where(
                    release_characters.c.release_id == second.release_id,
                    release_characters.c.character_uid == THIRD_CHARACTER_IDS.character_uid,
                )
            ).scalar_one()
            == 1
        )


def test_character_pack_republish_is_idempotent(pg_content_clean, tmp_path: Path) -> None:
    expanded = materialize_character_pack_template(tmp_path, ids=THIRD_CHARACTER_IDS)
    first = publish(data_dir=expanded, engine=pg_content_clean, allow_placeholder_uids=True)

    repeat = publish(data_dir=expanded, engine=pg_content_clean, allow_placeholder_uids=True)

    assert repeat.release_id == first.release_id
    assert repeat.release_created is False
    with pg_content_clean.connect() as conn:
        assert (
            conn.execute(sa.select(sa.func.count()).select_from(content_releases)).scalar_one() == 1
        )
