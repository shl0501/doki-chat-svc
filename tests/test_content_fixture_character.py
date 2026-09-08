"""Published authored characters are queryable through the typed aggregate port."""

from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.adapters.content.aggregate_repository import (
    PostgresContentRepository,
)
from relationship_quest_chat.content_cli.publish import publish
from tests.support.active_content import active_chapter_revisions

DATA = Path(__file__).parents[1] / "data"
LEE_SEOYEON_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")


@pytest.mark.pg
def test_published_authored_character_is_materialized_without_a_code_registry(
    pg_content_clean,
) -> None:
    publish(data_dir=DATA, engine=pg_content_clean)

    detail = PostgresContentRepository(pg_content_clean).character_detail(LEE_SEOYEON_UID)

    assert detail.name == "이서연"
    assert detail.character_slug == "lee-seoyeon"
    assert [chapter.number for chapter in detail.chapters] == [1, 2, 3, 4]
    assert detail.chapters[0].source_chapter_revision == (
        active_chapter_revisions(LEE_SEOYEON_UID)[0]
    )
