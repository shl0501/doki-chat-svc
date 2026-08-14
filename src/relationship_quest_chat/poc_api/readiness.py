from __future__ import annotations

import json
import os
from collections.abc import Callable

import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_pointers,
)


def assert_ready(
    engine: sa.Engine,
    *,
    getenv: Callable[[str], str | None] = os.getenv,
) -> None:
    with engine.connect() as connection:
        connection.execute(sa.text("SELECT 1"))
        database_revision = connection.execute(
            sa.text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    if database_revision != script.get_current_head():
        raise RuntimeError("database migration revision is not at the application head")

    with engine.connect() as connection:
        quest_count = connection.execute(
            sa.select(sa.func.count())
            .select_from(content_pointers)
            .where(
                content_pointers.c.kind == "quest",
                content_pointers.c.state == "ACTIVE",
            )
        ).scalar_one()
        if quest_count == 0:
            raise RuntimeError("no active quest pointer")
        env_names = _reachable_api_key_envs(connection)
    for name in env_names:
        if not getenv(name):
            raise RuntimeError("a provider credential is not configured")


def _reachable_api_key_envs(connection: sa.Connection) -> set[str]:
    quest_revisions = connection.execute(
        sa.select(content_pointers.c.revision).where(
            content_pointers.c.kind == "quest",
            content_pointers.c.state == "ACTIVE",
            content_pointers.c.revision.is_not(None),
        )
    ).scalars()
    model_revisions: set[str] = set()
    for quest_revision in quest_revisions:
        quest = _payload(connection, "quest", quest_revision)
        for binding in quest.get("chapters") or ():
            chapter_revision = binding.get("chapterRevision")
            if not isinstance(chapter_revision, str):
                continue
            chapter = _payload(connection, "chapter_definition", chapter_revision)
            bundle_revision = chapter.get("splitPromptBundleRevision")
            if not isinstance(bundle_revision, str):
                continue
            bundle = _payload(connection, "split_prompt_bundle", bundle_revision)
            for role in ("dialogue", "assessment", "finalDialogue"):
                revision = (bundle.get(role) or {}).get("modelConfigRevision")
                if isinstance(revision, str):
                    model_revisions.add(revision)
    names: set[str] = set()
    for revision in model_revisions:
        payload = _payload(connection, "model_config", revision)
        env_name = payload.get("apiKeyEnv")
        if isinstance(env_name, str) and env_name:
            names.add(env_name)
    return names


def _payload(connection: sa.Connection, kind: str, revision: str) -> dict:
    text = connection.execute(
        sa.select(content_definitions.c.content).where(
            content_definitions.c.kind == kind,
            content_definitions.c.revision == revision,
        )
    ).scalar_one()
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise RuntimeError("content definition is not an object")
    return payload
