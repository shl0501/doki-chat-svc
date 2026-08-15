from __future__ import annotations

import hashlib
import json

import pytest
import sqlalchemy as sa

from relationship_quest_chat.adapters.http.readiness import assert_ready
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    content_definitions,
    content_kinds,
    content_pointer_kinds,
    content_pointers,
    content_release_head,
    content_releases,
)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _seed_kind(conn, kind: str) -> None:
    conn.execute(content_kinds.insert().values(kind=kind, description=kind))


def _insert_definition(conn, kind: str, revision: str, payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    conn.execute(
        content_definitions.insert().values(
            kind=kind,
            revision=revision,
            content=text,
            content_hash=_hash(text),
        )
    )


def _seed_active_pack(
    engine: sa.Engine,
    *,
    character_id: str,
    quest_revision: str,
    bundle_models: tuple[str, ...],
    model_api_key_env: str,
) -> None:
    """Minimal ACTIVE quest closure for readiness: quest → chapter → bundle → model."""

    chapter_revision = "fix-ch-v1"
    bundle_revision = "fix-bundle-v1"
    release_id = "fixture-ready-release"
    roles = ("dialogue", "assessment", "finalDialogue")
    bundle: dict[str, dict[str, str]] = {}
    for role, model_revision in zip(roles, bundle_models, strict=False):
        bundle[role] = {"modelConfigRevision": model_revision}

    with engine.begin() as conn:
        # Kinds are migration-seeded; only insert if a test DB is missing one.
        for kind in ("quest", "chapter_definition", "split_prompt_bundle", "model_config"):
            exists = conn.execute(
                sa.select(content_kinds.c.kind).where(content_kinds.c.kind == kind)
            ).scalar_one_or_none()
            if exists is None:
                _seed_kind(conn, kind)
            if kind in {"quest", "chapter_asset"}:
                pointer_exists = conn.execute(
                    sa.select(content_pointer_kinds.c.kind).where(
                        content_pointer_kinds.c.kind == kind
                    )
                ).scalar_one_or_none()
                if pointer_exists is None:
                    conn.execute(content_pointer_kinds.insert().values(kind=kind))

        conn.execute(
            content_releases.insert().values(
                id=release_id,
                manifest_hash=_hash(release_id),
                published_by="test",
            )
        )
        conn.execute(
            content_release_head.insert().values(singleton=1, release_id=release_id)
        )
        _insert_definition(
            conn,
            "quest",
            quest_revision,
            {"chapters": [{"chapterRevision": chapter_revision}]},
        )
        _insert_definition(
            conn,
            "chapter_definition",
            chapter_revision,
            {"splitPromptBundleRevision": bundle_revision},
        )
        _insert_definition(conn, "split_prompt_bundle", bundle_revision, bundle)
        for model_revision in bundle_models:
            _insert_definition(
                conn,
                "model_config",
                model_revision,
                {"apiKeyEnv": model_api_key_env},
            )
        conn.execute(
            content_pointers.insert().values(
                kind="quest",
                key=character_id,
                state="ACTIVE",
                revision=quest_revision,
                updated_by_release_id=release_id,
            )
        )


@pytest.mark.pg
def test_ready_fails_when_no_active_quest_pointer(pg_content_clean) -> None:
    with pytest.raises(RuntimeError, match="quest"):
        assert_ready(pg_content_clean, getenv=lambda _name: "set")


@pytest.mark.pg
def test_ready_does_not_require_han_seoyun(pg_content_clean) -> None:
    env = {"GEMINI_API_KEY": "x"}
    _seed_active_pack(
        pg_content_clean,
        character_id="wang-dagyeong",
        quest_revision="fixture-ready-quest-v1",
        bundle_models=("dialogue-gemini-3-6-flash-minimal-v1",),
        model_api_key_env="GEMINI_API_KEY",
    )
    assert_ready(pg_content_clean, getenv=env.get)


@pytest.mark.pg
def test_ready_fails_when_reachable_model_key_missing(pg_content_clean) -> None:
    _seed_active_pack(
        pg_content_clean,
        character_id="wang-dagyeong",
        quest_revision="fixture-ready-quest-v1",
        bundle_models=("dialogue-gemini-3-6-flash-minimal-v1",),
        model_api_key_env="GEMINI_API_KEY",
    )
    with pytest.raises(RuntimeError, match="credential"):
        assert_ready(pg_content_clean, getenv=lambda _name: None)
