"""Publish compiled aggregate versions and immutable release snapshots."""

from __future__ import annotations

import os
import uuid
from collections.abc import Collection, Mapping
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
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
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


class ContentReleaseHeadConflict(ContentPublishError):
    def __init__(self, *, expected_release_id: str, current_release_id: str | None) -> None:
        self.expected_release_id = expected_release_id
        self.current_release_id = current_release_id
        super().__init__(
            "content release head conflict: "
            f"expected={expected_release_id!r}, current={current_release_id!r}"
        )


def _compile(
    data_dir: Path,
    model_configs: GenerationModelConfigSelection | None,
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


def locale_incomplete_characters(
    chapters: Collection[CompiledReleaseChapter],
) -> tuple[UUID, ...]:
    """완전성 게이트: 챕터별 locale 집합이 캐릭터 안에서 섞이면 그 캐릭터를 돌려준다.

    한 캐릭터의 모든 챕터(FREE_CHAT 포함)는 같은 locale 집합을 가져야 한다 — 집합이
    챕터마다 2개 이상이면 그 언어의 발행은 부분 발행이라 거절한다. DB를 보지 않는
    순수 함수라서 publish와 테스트가 같은 판정을 쓴다.
    """

    chapter_locales: dict[tuple[UUID, UUID], frozenset[str]] = {}
    for item in chapters:
        key = (item.character_uid, item.chapter_uid)
        chapter_locales[key] = chapter_locales.get(key, frozenset()) | {item.locale}
    locales_by_character: dict[UUID, set[frozenset[str]]] = {}
    for (character_uid, _chapter_uid), locales in chapter_locales.items():
        locales_by_character.setdefault(character_uid, set()).add(locales)
    incomplete = (
        character_uid
        for character_uid, locale_sets in locales_by_character.items()
        if len(locale_sets) > 1
    )
    return tuple(sorted(incomplete, key=str))


def _release_locales(release: CompiledRelease) -> frozenset[str]:
    """릴리스가 실제로 나르는 locale 집합."""

    return frozenset(
        item.locale for item in release.memberships if isinstance(item, CompiledReleaseChapter)
    )


def _chapters_shadowing_the_default_locale(
    release: CompiledRelease, locale: str
) -> tuple[UUID, ...]:
    """요청 locale membership이 기본 언어와 **같은** chapter revision을 쓰는 챕터들.

    매니페스트가 그 언어 pointer를 ko revision에 그대로 걸어도 membership은 생긴다 —
    존재 검사만으로는 ko payload를 그 언어 membership으로 발행하는 사고를 못 막는다.
    그래서 발행 게이트는 존재가 아니라 기본 언어와의 분기를 요구한다. 지금은 챕터
    revision만 본다(설계 §4.2-3의 자산별 동일성 게이트는 후속 작업이다).
    """

    if locale == DEFAULT_CONTENT_LOCALE:
        return ()
    chapters = [
        item for item in release.memberships if isinstance(item, CompiledReleaseChapter)
    ]
    default_revisions = {
        item.chapter_uid: item.chapter_revision
        for item in chapters
        if item.locale == DEFAULT_CONTENT_LOCALE
    }
    return tuple(
        sorted(
            {
                item.chapter_uid
                for item in chapters
                if item.locale == locale
                and default_revisions.get(item.chapter_uid) == item.chapter_revision
            },
            key=str,
        )
    )


def publish(
    *,
    data_dir: Path,
    engine: sa.Engine,
    expected_release_id: str | None = None,
    model_configs: GenerationModelConfigSelection | None = None,
    locale: str = DEFAULT_CONTENT_LOCALE,
) -> PublishReport:
    compiled = _compile(data_dir, model_configs)
    incomplete = locale_incomplete_characters(
        item for item in compiled.memberships if isinstance(item, CompiledReleaseChapter)
    )
    if incomplete:
        raise ContentPublishError(
            "release chapters are missing locales for some characters: "
            + ", ".join(str(uid) for uid in incomplete)
        )
    if locale != DEFAULT_CONTENT_LOCALE:
        shadowed = _chapters_shadowing_the_default_locale(compiled, locale)
        if locale not in _release_locales(compiled) or shadowed:
            detail = (
                " chapters still on the default revision: "
                + ", ".join(str(uid) for uid in shadowed)
                if shadowed
                else ""
            )
            raise ContentPublishError(
                f"the pointer manifest resolves no {locale} content: publishing would stamp "
                f"{DEFAULT_CONTENT_LOCALE} revisions as {locale}; author {locale} revisions "
                f"and wire them into the pointer manifest first.{detail}"
            )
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
                        "locale": membership.locale,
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
                        "locale": membership.locale,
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
    locale: str = DEFAULT_CONTENT_LOCALE,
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
            (r.character_uid, r.revision, r.locale): r.display_order
            for r in conn.execute(
                sa.select(
                    character_versions.c.character_uid,
                    character_versions.c.revision,
                    release_characters.c.locale,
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
        actual_memberships = {
            (r.chapter_uid, r.revision, r.locale): (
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
                    release_chapters.c.locale,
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
        (i.character_uid, i.character_revision, i.locale): i
        for i in compiled.memberships
        if isinstance(i, CompiledReleaseCharacter)
    }
    chapter_memberships = {
        (i.chapter_uid, i.chapter_revision, i.locale): i
        for i in compiled.memberships
        if isinstance(i, CompiledReleaseChapter)
    }
    expected_character_keys = set(character_memberships)
    expected_chapter_keys = set(chapter_memberships)
    hashed_characters: set[tuple[UUID, str]] = set()
    for item in compiled.characters:
        key = (item.character_uid, item.revision)
        actual_hash = character_hashes.get(key)
        owner = str(item.character_uid)
        if actual_hash is None:
            findings.append(DriftFinding("character", owner, "version_missing"))
        elif actual_hash != item.payload_hash:
            findings.append(DriftFinding("character", owner, "hash_mismatch"))
        else:
            hashed_characters.add(key)
    # 캐릭터 membership도 locale 축이라 버전 행과 분리해 (character, revision, locale)
    # 키로 비교한다. 버전이 이미 drift 중이면 같은 원인의 소음이라 건너뛴다.
    for (character_uid, revision, _locale), membership in sorted(
        character_memberships.items(),
        key=lambda kv: (str(kv[0][0]), kv[0][1], kv[0][2]),
    ):
        if (character_uid, revision) not in hashed_characters:
            continue
        if actual_characters.get((character_uid, revision, _locale)) != membership.display_order:
            findings.append(DriftFinding("character", str(character_uid), "membership_mismatch"))
    hashed_chapters: set[tuple[UUID, str]] = set()
    for item in compiled.chapters:
        key = (item.chapter_uid, item.revision)
        actual_hash = chapter_hashes.get(key)
        owner = str(item.chapter_uid)
        if actual_hash is None:
            findings.append(DriftFinding("chapter", owner, "version_missing"))
        elif actual_hash != item.payload_hash:
            findings.append(DriftFinding("chapter", owner, "hash_mismatch"))
        else:
            hashed_chapters.add(key)
    # membership 은 locale 축이라 버전 행과 분리해 (chapter, revision, locale) 키로
    # 비교한다. 버전이 이미 drift 중이면 membership 비교는 같은 원인의 소음이라 건너뛴다.
    for (chapter_uid, revision, locale), membership in sorted(
        chapter_memberships.items(),
        key=lambda kv: (str(kv[0][0]), kv[0][1], kv[0][2]),
    ):
        if (chapter_uid, revision) not in hashed_chapters:
            continue
        actual_membership = actual_memberships.get((chapter_uid, revision, locale))
        if actual_membership is None:
            findings.append(DriftFinding("chapter", str(chapter_uid), "membership_mismatch"))
        elif actual_membership != (
            membership.character_uid,
            membership.number,
            membership.generation_profile_revision,
        ):
            findings.append(DriftFinding("chapter", str(chapter_uid), "membership_mismatch"))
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
    for character_uid, _revision, _locale in sorted(
        set(actual_characters) - expected_character_keys,
        key=lambda key: (str(key[0]), key[1], key[2]),
    ):
        findings.append(DriftFinding("character", str(character_uid), "membership_mismatch"))
    for chapter_uid, _revision, _locale in sorted(
        set(actual_memberships) - expected_chapter_keys,
        key=lambda key: (str(key[0]), key[1], key[2]),
    ):
        findings.append(DriftFinding("chapter", str(chapter_uid), "membership_mismatch"))
    return tuple(findings)


__all__ = [
    "ContentPublishError",
    "ContentReleaseHeadConflict",
    "DriftFinding",
    "ImmutableContentChanged",
    "PublishReport",
    "locale_incomplete_characters",
    "_reuse_or_insert_version",
    "publish",
    "verify",
]
