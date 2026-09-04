"""Publish compiled aggregate versions and immutable release snapshots."""

from __future__ import annotations

import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    chapter_versions,
    chapters,
    character_versions,
    characters,
    content_release_head,
    content_releases,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.placeholders import placeholder_chapter_uids
from relationship_quest_chat.domain.content.aggregates import (
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
)


@dataclass(frozen=True, slots=True)
class PublishReport:
    release_id: str
    release_created: bool
    versions_created: int
    versions_reused: int
    characters: int
    chapters: int


@dataclass(frozen=True, slots=True)
class DriftFinding:
    aggregate: str
    owner: str
    reason: Literal["head_missing", "version_missing", "hash_mismatch", "membership_mismatch"]


class ContentPublishError(RuntimeError):
    """A compiled release could not be published."""


class ImmutableContentChanged(ContentPublishError):
    """A version key was reused with different immutable content."""


class PlaceholderChapterUid(ContentPublishError):
    """The release still binds a chapterUid the api-svc ledger never issued."""

    def __init__(self, uids: tuple[UUID, ...]) -> None:
        self.uids = uids
        super().__init__(
            "release contains placeholder chapterUid(s) not issued by the api-svc ledger: "
            + ", ".join(str(uid) for uid in uids)
            + " ; replace them before publishing (or pass --allow-placeholder-uids)"
        )


class ContentReleaseHeadConflict(ContentPublishError):
    def __init__(self, *, expected_release_id: str, current_release_id: str | None) -> None:
        self.expected_release_id = expected_release_id
        self.current_release_id = current_release_id
        super().__init__(
            "content release head conflict: "
            f"expected={expected_release_id!r}, current={current_release_id!r}"
        )


def _compile(
    data_dir: Path, model_configs: GenerationModelConfigSelection | None
) -> CompiledRelease:
    return AggregateCompiler(data_dir).compile(
        load_data_tree(data_dir),
        model_configs or GenerationModelConfigSelection.application_policy(),
    )


def _reuse_or_insert_version(
    conn: sa.Connection,
    *,
    table: sa.Table,
    key: Mapping[str, object],
    values: Mapping[str, object],
    payload_hash: str,
) -> tuple[int, bool]:
    """Return (version_id, created); reject a same key with a different hash."""
    predicate = sa.and_(*(table.c[name] == value for name, value in key.items()))
    existing = conn.execute(
        sa.select(table.c.id, table.c.payload_hash).where(predicate)
    ).one_or_none()
    if existing is not None:
        if existing.payload_hash != payload_hash:
            identity = ", ".join(f"{name}={value}" for name, value in key.items())
            raise ImmutableContentChanged(f"immutable {table.name} changed: {identity}")
        return int(existing.id), False
    version_id = conn.execute(
        sa.insert(table).values(**key, **values, payload_hash=payload_hash).returning(table.c.id)
    ).scalar_one()
    return int(version_id), True


def publish(
    *,
    data_dir: Path,
    engine: sa.Engine,
    expected_release_id: str | None = None,
    model_configs: GenerationModelConfigSelection | None = None,
    allow_placeholder_uids: bool = False,
) -> PublishReport:
    compiled = _compile(data_dir, model_configs)
    if not allow_placeholder_uids:
        # Before any DB write: a placeholder UID must never reach a published release.
        placeholders = placeholder_chapter_uids(compiled)
        if placeholders:
            raise PlaceholderChapterUid(placeholders)
    created = 0
    character_ids: dict[tuple[object, str], int] = {}
    chapter_ids: dict[tuple[object, str], int] = {}
    generation_ids: dict[str, int] = {}
    with engine.begin() as conn:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('relationship-quest-content-publish'))")
        )
        head = conn.execute(
            sa.select(content_release_head.c.release_id, content_releases.c.manifest_hash)
            .select_from(
                content_release_head.join(
                    content_releases, content_releases.c.id == content_release_head.c.release_id
                )
            )
            .where(content_release_head.c.singleton == 1)
            .with_for_update()
        ).one_or_none()
        current_release_id = head.release_id if head is not None else None
        if expected_release_id is not None and expected_release_id != current_release_id:
            raise ContentReleaseHeadConflict(
                expected_release_id=expected_release_id, current_release_id=current_release_id
            )
        if compiled.characters:
            conn.execute(
                pg_insert(characters)
                .values([{"character_uid": i.character_uid} for i in compiled.characters])
                .on_conflict_do_nothing(index_elements=["character_uid"])
            )
        if compiled.chapters:
            conn.execute(
                pg_insert(chapters)
                .values(
                    [
                        {"chapter_uid": i.chapter_uid, "character_uid": i.character_uid}
                        for i in compiled.chapters
                    ]
                )
                .on_conflict_do_nothing(index_elements=["chapter_uid"])
            )
            persisted_owners = {
                row.chapter_uid: row.character_uid
                for row in conn.execute(
                    sa.select(chapters.c.chapter_uid, chapters.c.character_uid).where(
                        chapters.c.chapter_uid.in_([item.chapter_uid for item in compiled.chapters])
                    )
                )
            }
            for item in compiled.chapters:
                if persisted_owners[item.chapter_uid] != item.character_uid:
                    raise ImmutableContentChanged(
                        f"immutable chapter owner changed: chapter_uid={item.chapter_uid}"
                    )
        for item in compiled.characters:
            version_id, fresh = _reuse_or_insert_version(
                conn,
                table=character_versions,
                key={"character_uid": item.character_uid, "revision": item.revision},
                values={
                    "slug": item.character_slug,
                    "name": item.name,
                    "tagline": item.tagline,
                    "display_order": item.display_order,
                    "persona": item.persona,
                },
                payload_hash=item.payload_hash,
            )
            character_ids[item.character_uid, item.revision] = version_id
            created += fresh
        for item in compiled.chapters:
            version_id, fresh = _reuse_or_insert_version(
                conn,
                table=chapter_versions,
                key={"chapter_uid": item.chapter_uid, "revision": item.revision},
                values={
                    "source_chapter_revision": item.source_chapter_revision,
                    "slug": item.chapter_slug,
                    "number": item.number,
                    "title": item.title,
                    "goal": item.goal,
                    "turn_limit": item.turn_limit,
                    "entry_stage": item.entry_stage,
                    "kernel_ready": item.kernel_ready,
                    "payload": item.payload,
                },
                payload_hash=item.payload_hash,
            )
            chapter_ids[item.chapter_uid, item.revision] = version_id
            created += fresh
        for item in compiled.generation_profiles:
            version_id, fresh = _reuse_or_insert_version(
                conn,
                table=generation_profile_versions,
                key={"revision": item.revision},
                values={"payload": item.payload},
                payload_hash=item.payload_hash,
            )
            generation_ids[item.revision] = version_id
            created += fresh
        total = (
            len(compiled.characters) + len(compiled.chapters) + len(compiled.generation_profiles)
        )
        if head is not None and head.manifest_hash == compiled.manifest_hash:
            return PublishReport(
                head.release_id,
                False,
                created,
                total - created,
                len(compiled.characters),
                len(compiled.chapters),
            )
        release_id = f"release-{uuid.uuid4().hex}"
        conn.execute(
            sa.insert(content_releases).values(
                id=release_id,
                previous_release_id=current_release_id,
                source_commit=os.environ.get("RQC_CONTENT_SOURCE_COMMIT"),
                manifest_hash=compiled.manifest_hash,
                published_by=os.environ.get("RQC_CONTENT_PUBLISHED_BY"),
            )
        )
        character_rows, chapter_rows = [], []
        for membership in compiled.memberships:
            if isinstance(membership, CompiledReleaseCharacter):
                character_rows.append(
                    {
                        "release_id": release_id,
                        "character_uid": membership.character_uid,
                        "character_version_id": character_ids[
                            membership.character_uid, membership.character_revision
                        ],
                        "display_order": membership.display_order,
                    }
                )
            elif isinstance(membership, CompiledReleaseChapter):
                chapter_rows.append(
                    {
                        "release_id": release_id,
                        "character_uid": membership.character_uid,
                        "chapter_uid": membership.chapter_uid,
                        "chapter_version_id": chapter_ids[
                            membership.chapter_uid, membership.chapter_revision
                        ],
                        "generation_profile_version_id": generation_ids[
                            membership.generation_profile_revision
                        ],
                        "number": membership.number,
                    }
                )
        conn.execute(sa.insert(release_characters), character_rows)
        conn.execute(sa.insert(release_chapters), chapter_rows)
        conn.execute(
            pg_insert(content_release_head)
            .values(singleton=1, release_id=release_id)
            .on_conflict_do_update(index_elements=["singleton"], set_={"release_id": release_id})
        )
    return PublishReport(
        release_id, True, created, total - created, len(compiled.characters), len(compiled.chapters)
    )


def verify(
    *,
    data_dir: Path,
    engine: sa.Engine,
    model_configs: GenerationModelConfigSelection | None = None,
) -> tuple[DriftFinding, ...]:
    compiled = _compile(data_dir, model_configs)
    findings: list[DriftFinding] = []
    with engine.connect() as conn:
        head = conn.execute(sa.select(content_release_head.c.release_id)).scalar_one_or_none()
        if head is None:
            return (DriftFinding("release", "head", "head_missing"),)
        character_hashes = {
            (r.character_uid, r.revision): r.payload_hash
            for r in conn.execute(
                sa.select(
                    character_versions.c.character_uid,
                    character_versions.c.revision,
                    character_versions.c.payload_hash,
                )
            )
        }
        actual_characters = {
            (r.character_uid, r.revision): r.display_order
            for r in conn.execute(
                sa.select(
                    character_versions.c.character_uid,
                    character_versions.c.revision,
                    release_characters.c.display_order,
                ).join(
                    release_characters,
                    sa.and_(
                        release_characters.c.character_version_id == character_versions.c.id,
                        release_characters.c.release_id == head,
                    ),
                )
            )
        }
        chapter_hashes = {
            (r.chapter_uid, r.revision): r.payload_hash
            for r in conn.execute(
                sa.select(
                    chapter_versions.c.chapter_uid,
                    chapter_versions.c.revision,
                    chapter_versions.c.payload_hash,
                )
            )
        }
        actual_chapters = {
            (r.chapter_uid, r.revision): (
                r.character_uid,
                r.number,
                r.generation_revision,
            )
            for r in conn.execute(
                sa.select(
                    chapter_versions.c.chapter_uid,
                    chapter_versions.c.revision,
                    release_chapters.c.character_uid,
                    release_chapters.c.number,
                    generation_profile_versions.c.revision.label("generation_revision"),
                )
                .join(
                    release_chapters,
                    sa.and_(
                        release_chapters.c.chapter_version_id == chapter_versions.c.id,
                        release_chapters.c.release_id == head,
                    ),
                )
                .join(
                    generation_profile_versions,
                    generation_profile_versions.c.id
                    == release_chapters.c.generation_profile_version_id,
                )
            )
        }
        generation_hashes = {
            row.revision: row.payload_hash
            for row in conn.execute(
                sa.select(
                    generation_profile_versions.c.revision,
                    generation_profile_versions.c.payload_hash,
                )
            )
        }
        release_generations = {
            row.revision: row.payload_hash
            for row in conn.execute(
                sa.select(
                    generation_profile_versions.c.revision,
                    generation_profile_versions.c.payload_hash,
                )
                .join(
                    release_chapters,
                    release_chapters.c.generation_profile_version_id
                    == generation_profile_versions.c.id,
                )
                .where(release_chapters.c.release_id == head)
                .distinct()
            )
        }
    character_memberships = {
        (i.character_uid, i.character_revision): i
        for i in compiled.memberships
        if isinstance(i, CompiledReleaseCharacter)
    }
    chapter_memberships = {
        (i.chapter_uid, i.chapter_revision): i
        for i in compiled.memberships
        if isinstance(i, CompiledReleaseChapter)
    }
    expected_character_keys = set(character_memberships)
    expected_chapter_keys = set(chapter_memberships)
    for item in compiled.characters:
        key = (item.character_uid, item.revision)
        actual_hash = character_hashes.get(key)
        actual_membership = actual_characters.get(key)
        owner = str(item.character_uid)
        if actual_hash is None:
            findings.append(DriftFinding("character", owner, "version_missing"))
        elif actual_hash != item.payload_hash:
            findings.append(DriftFinding("character", owner, "hash_mismatch"))
        elif (
            actual_membership
            != character_memberships[item.character_uid, item.revision].display_order
        ):
            findings.append(DriftFinding("character", owner, "membership_mismatch"))
    for item in compiled.chapters:
        key = (item.chapter_uid, item.revision)
        actual_hash = chapter_hashes.get(key)
        actual_membership = actual_chapters.get(key)
        owner = str(item.chapter_uid)
        membership = chapter_memberships[item.chapter_uid, item.revision]
        if actual_hash is None:
            findings.append(DriftFinding("chapter", owner, "version_missing"))
        elif actual_hash != item.payload_hash:
            findings.append(DriftFinding("chapter", owner, "hash_mismatch"))
        elif actual_membership != (
            membership.character_uid,
            membership.number,
            membership.generation_profile_revision,
        ):
            findings.append(DriftFinding("chapter", owner, "membership_mismatch"))
    for item in compiled.generation_profiles:
        actual_hash = generation_hashes.get(item.revision)
        if actual_hash is None:
            findings.append(DriftFinding("generation_profile", item.revision, "version_missing"))
        elif actual_hash != item.payload_hash:
            findings.append(DriftFinding("generation_profile", item.revision, "hash_mismatch"))
        elif item.revision not in release_generations:
            findings.append(
                DriftFinding("generation_profile", item.revision, "membership_mismatch")
            )
    for character_uid, _revision in sorted(
        set(actual_characters) - expected_character_keys,
        key=lambda key: (str(key[0]), key[1]),
    ):
        findings.append(DriftFinding("character", str(character_uid), "membership_mismatch"))
    for chapter_uid, _revision in sorted(
        set(actual_chapters) - expected_chapter_keys,
        key=lambda key: (str(key[0]), key[1]),
    ):
        findings.append(DriftFinding("chapter", str(chapter_uid), "membership_mismatch"))
    return tuple(findings)


__all__ = [
    "ContentPublishError",
    "ContentReleaseHeadConflict",
    "DriftFinding",
    "ImmutableContentChanged",
    "PlaceholderChapterUid",
    "PublishReport",
    "_reuse_or_insert_version",
    "publish",
    "verify",
]
