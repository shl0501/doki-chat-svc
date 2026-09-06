"""Shared non-mutating dependency checks for durable workers."""

from __future__ import annotations

import os
from collections.abc import Callable

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_release_head,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from relationship_quest_chat.adapters.storage.postgres.engine import check_database


def check_worker_dependencies(
    engine: sa.Engine,
    *,
    getenv: Callable[[str], str | None] = os.getenv,
    require_provider_credentials: bool = True,
) -> None:
    """Validate schema, release membership, and every pinned provider credential.

    ``require_provider_credentials=False`` keeps the content checks and drops only the
    credential requirement — for a worker that never calls a provider, a missing key is
    not its failure to have. 자격을 요구하는 쪽은 그 자격을 쓰는 워커뿐이다.
    """

    check_database(engine)
    expected_head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    with engine.connect() as connection:
        current = connection.execute(
            sa.text("SELECT version_num FROM alembic_version")
        ).scalar_one()
        if current != expected_head:
            raise RuntimeError(
                f"database migration mismatch: current={current!r}, expected={expected_head!r}"
            )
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
        profile_payloads = tuple(
            connection.execute(
                sa.select(generation_profile_versions.c.payload)
                .join(
                    release_chapters,
                    release_chapters.c.generation_profile_version_id
                    == generation_profile_versions.c.id,
                )
                .where(release_chapters.c.release_id == release_id)
                .distinct()
            ).scalars()
        )
    if int(character_count) <= 0:
        raise RuntimeError("content release head has no character membership")
    if int(chapter_count) <= 0:
        raise RuntimeError("content release head has no chapter membership")
    env_names: set[str] = set()
    for payload in profile_payloads:
        configs = payload.get("modelConfigs") if isinstance(payload, dict) else None
        if not isinstance(configs, dict) or not configs:
            raise RuntimeError("head generation profile has no model configs")
        for config in configs.values():
            env_name = config.get("apiKeyEnv") if isinstance(config, dict) else None
            if not isinstance(env_name, str) or not env_name:
                raise RuntimeError("head generation profile has an invalid credential name")
            env_names.add(env_name)
    if not require_provider_credentials:
        return
    for env_name in env_names:
        if not getenv(env_name):
            raise RuntimeError("a provider credential is not configured")


__all__ = ["check_worker_dependencies"]
