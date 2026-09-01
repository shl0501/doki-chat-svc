from __future__ import annotations

from collections.abc import Callable

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_release_head,
    release_chapters,
    release_characters,
)


def assert_ready(
    engine: sa.Engine,
    *,
    getenv: Callable[[str], str | None] | None = None,
) -> None:
    """Verify schema and the minimal published release shape without loading payloads."""

    del getenv  # Retained for callers during the operational cutover.
    with engine.connect() as connection:
        connection.execute(sa.text("SELECT 1"))
        database_revision = connection.execute(
            sa.text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    if database_revision != script.get_current_head():
        raise RuntimeError("database migration revision is not at the application head")
    with engine.connect() as connection:
        release_id = connection.execute(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        ).scalar_one_or_none()
        if release_id is None:
            raise RuntimeError("content release head is missing")
        character_count = connection.execute(
            sa.select(sa.func.count())
            .select_from(release_characters)
            .where(release_characters.c.release_id == release_id)
        ).scalar_one()
        chapter_count = connection.execute(
            sa.select(sa.func.count())
            .select_from(release_chapters)
            .where(release_chapters.c.release_id == release_id)
        ).scalar_one()
    if int(character_count) <= 0:
        raise RuntimeError("content release has no character membership")
    if int(chapter_count) <= 0:
        raise RuntimeError("content release has no chapter membership")
