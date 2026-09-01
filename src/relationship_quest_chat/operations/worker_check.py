"""Shared non-mutating dependency checks for both durable workers."""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.content.pg_source import PostgresContentSource
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_release_head,
)
from relationship_quest_chat.adapters.storage.postgres.engine import check_database
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_model_config,
    resolve_quest_chapter,
)


def check_worker_dependencies(
    engine: sa.Engine,
    *,
    content_source: PostgresContentSource,
) -> None:
    """Validate DB, migration, published content, and reachable credentials."""

    check_database(engine)
    expected_head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    with engine.connect() as connection:
        current = connection.execute(
            sa.text("SELECT version_num FROM alembic_version")
        ).scalar_one()
        release = connection.execute(
            sa.select(content_release_head.c.release_id).where(
                content_release_head.c.singleton == 1
            )
        ).scalar_one_or_none()
    if current != expected_head:
        raise RuntimeError(
            f"database migration mismatch: current={current!r}, expected={expected_head!r}"
        )
    if release is None:
        raise RuntimeError("content release head is missing")
    quests = list_quests(content_source)
    if not quests:
        raise RuntimeError("published quest catalog is empty")
    model_revisions: set[str] = set()
    for quest in quests:
        for binding in quest.chapters:
            if binding.chapter_uid is None:
                raise RuntimeError("published quest chapter is missing chapterUid")
            resolved = resolve_quest_chapter(content_source, quest, binding.chapter_uid)
            model_revisions.update(
                (
                    resolved.prompt_bundle.dialogue.model_config_revision,
                    resolved.prompt_bundle.assessment.model_config_revision,
                    resolved.prompt_bundle.final_dialogue.model_config_revision,
                )
            )
    for revision in model_revisions:
        config = resolve_model_config(content_source, revision)
        if not os.getenv(config.api_key_env):
            raise RuntimeError("a provider credential is not configured")


__all__ = ["check_worker_dependencies"]
