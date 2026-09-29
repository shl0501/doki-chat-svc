"""Publish compiled aggregate versions and immutable release snapshots."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Collection, Mapping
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
    CompiledChapterVersion,
    CompiledCharacterVersion,
    CompiledGenerationProfileVersion,
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationModelConfigSelection,
    canonical_json,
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


@dataclass(frozen=True, slots=True)
class SharedLocaleAsset:
    """비-기본 locale membership 이 기본 언어와 **공유**하는 자산 하나."""

    character_uid: UUID
    character_slug: str | None
    chapter_uid: UUID
    chapter_slug: str | None
    locale: str
    asset: str
    revision: str


@dataclass(frozen=True, slots=True)
class StructuralMismatch:
    """두 언어가 문구가 아니라 **구조**에서 갈린 자리 하나.

    `chapter_uid` 는 quest 구성처럼 캐릭터 단위로만 말이 되는 항목에서 None 이다.
    """

    character_uid: UUID
    character_slug: str | None
    chapter_uid: UUID | None
    chapter_slug: str | None
    field: str
    locales: tuple[str, ...]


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


@dataclass(frozen=True, slots=True)
class LocaleMembershipGap:
    """한 캐릭터의 캐릭터 membership locale 집합과 챕터 membership locale 집합의 차이."""

    character_uid: UUID
    character_slug: str | None
    character_locales: tuple[str, ...]
    chapter_locales: tuple[str, ...]

    @property
    def differing(self) -> tuple[str, ...]:
        return tuple(
            sorted(set(self.character_locales) ^ set(self.chapter_locales))
        )


def locale_membership_gaps(compiled: CompiledRelease) -> tuple[LocaleMembershipGap, ...]:
    """완전성 게이트 2: 캐릭터 축과 챕터 축이 같은 언어 집합을 나르는지 본다.

    `locale_incomplete_characters` 는 한 캐릭터의 챕터들끼리만 대조하므로, 그 언어의
    챕터가 **하나도** 없는 매니페스트는 통과한다 — quest pointer 만 있으면 캐릭터
    membership 은 챕터를 돌기 전에 만들어지기 때문이다. 그러면 카탈로그의
    `availableLocales` 는 그 언어를 광고하는데 run 생성은 409 로 거절한다. 발행 전에
    닫는다. DB 를 보지 않는 순수 함수다.
    """

    slugs = {item.character_uid: item.character_slug for item in compiled.characters}
    character_locales = compiled.locales_by_character()
    chapter_locales: dict[UUID, set[str]] = {}
    for item in compiled.memberships:
        if isinstance(item, CompiledReleaseChapter):
            chapter_locales.setdefault(item.character_uid, set()).add(item.locale)
    gaps = [
        LocaleMembershipGap(
            character_uid=character_uid,
            character_slug=slugs.get(character_uid),
            character_locales=tuple(sorted(character_locales.get(character_uid, ()))),
            chapter_locales=tuple(sorted(chapter_locales.get(character_uid, ()))),
        )
        for character_uid in set(character_locales) | set(chapter_locales)
        if set(character_locales.get(character_uid, ()))
        != set(chapter_locales.get(character_uid, ()))
    ]
    return tuple(sorted(gaps, key=lambda gap: str(gap.character_uid)))


@dataclass(frozen=True, slots=True)
class _LocalizedChapter:
    """한 (챕터, locale) membership 과 그것이 고른 컴파일 산출물들.

    게이트는 payload 바이트가 아니라 **자산 revision** 을 본다. 같은 revision 이면
    같은 저작 파일이고, 다르면 그 언어로 새로 쓴 파일이다 — publish 는 그 구분만
    필요하다. CompiledRelease 바깥(파일 트리)을 다시 읽지 않는다.
    """

    membership: CompiledReleaseChapter
    character: CompiledCharacterVersion
    chapter: CompiledChapterVersion
    generation: CompiledGenerationProfileVersion

    @property
    def locale(self) -> str:
        return self.membership.locale


def _source_revision(sources: Collection[tuple[str, str]], kind: str) -> str | None:
    for source_kind, revision in sources:
        if source_kind == kind:
            return revision
    return None


def _localized_chapters(release: CompiledRelease) -> tuple[_LocalizedChapter, ...]:
    characters = {(item.character_uid, item.revision): item for item in release.characters}
    chapters = {(item.chapter_uid, item.revision): item for item in release.chapters}
    generations = {item.revision: item for item in release.generation_profiles}
    # 캐릭터 버전은 (캐릭터, locale) membership 이 고른다 — persona 가 캐릭터 버전
    # payload 에 실리므로 챕터 하나를 볼 때도 그 언어의 캐릭터 버전을 짝지어야 한다.
    character_revisions = {
        (item.character_uid, item.locale): item.character_revision
        for item in release.memberships
        if isinstance(item, CompiledReleaseCharacter)
    }
    resolved: list[_LocalizedChapter] = []
    for membership in release.memberships:
        if not isinstance(membership, CompiledReleaseChapter):
            continue
        character_revision = character_revisions.get((membership.character_uid, membership.locale))
        if character_revision is None:
            continue
        resolved.append(
            _LocalizedChapter(
                membership=membership,
                character=characters[membership.character_uid, character_revision],
                chapter=chapters[membership.chapter_uid, membership.chapter_revision],
                generation=generations[membership.generation_profile_revision],
            )
        )
    return tuple(resolved)


#: 콘텐츠 존재 게이트가 자산별로 대조하는 revision 들. 언어 중립 자산(model config,
#: rule set)은 여기 없다 — 그쪽은 언어마다 **같아야** 정상이고 구조 동일성 게이트가
#: 본다. chapter revision 은 quest·챕터 정의·프로필·번들의 aggregate 라서 quest 하나만
#: 갈려도 달라진다. 그래서 집계가 아니라 자산 하나하나를 따로 봐야 "번역을 빼먹은
#: 자리"가 이름으로 드러난다.
_LOCALIZED_ASSETS: tuple[tuple[str, Callable[[_LocalizedChapter], str | None]], ...] = (
    ("chapter", lambda item: item.membership.chapter_revision),
    ("persona", lambda item: _source_revision(item.character.sources, "persona")),
    (
        "relationship_profile",
        lambda item: _source_revision(item.chapter.sources, "relationship_profile"),
    ),
    (
        "split_prompt_bundle",
        lambda item: _source_revision(item.chapter.sources, "split_prompt_bundle"),
    ),
    ("prompt_frame", lambda item: _source_revision(item.generation.sources, "prompt_frame")),
)


def _relationship_profile(item: _LocalizedChapter, field: str) -> object:
    return item.chapter.payload["relationshipProfile"].get(field)


def _model_config_revisions(item: _LocalizedChapter) -> dict[str, object]:
    return {
        role: payload.get("configVersion")
        for role, payload in item.generation.payload["modelConfigs"].items()
    }


def _relationship_rule_set(item: _LocalizedChapter) -> object:
    assessment = item.generation.payload["promptRoles"]["assessment"]
    # FREE_CHAT 챕터의 번들은 assessment role 이 없다 — 두 언어 모두 None 이라 같다.
    return None if assessment is None else assessment.get("relationshipRuleSetVersion")


#: 구조 동일성 게이트가 언어 사이에서 같아야 한다고 요구하는 것들(설계 §4.2-3).
#: 언어는 문구를 바꾸는 축이지 규칙을 바꾸는 축이 아니다 — 여기가 갈리면 두 언어가
#: 서로 다른 게임을 돌린다. frame 의 assessment 블록은 canonical JSON 바이트로 본다.
#: relationshipProfile.enabledLoopRefs 는 비교하지 않는다. 반응 고리는 v39부터 어떤 서빙
#: wire 에도 실리지 않고, v6 persona(ko)는 고리가 없어 빈 목록을 쓴다 — 규칙이 아니라
#: 저작 세대 차이다.
_STRUCTURAL_FIELDS: tuple[tuple[str, Callable[[_LocalizedChapter], object]], ...] = (
    (
        "chapterDefinition.runtime",
        lambda item: item.chapter.payload["chapterDefinition"].get("runtime"),
    ),
    (
        "relationshipProfile.appliesToStage",
        lambda item: _relationship_profile(item, "appliesToStage"),
    ),
    ("relationshipProfile.speechLevel", lambda item: _relationship_profile(item, "speechLevel")),
    ("generationProfile.modelConfigs", _model_config_revisions),
    ("generationProfile.relationshipRuleSetVersion", _relationship_rule_set),
    (
        "promptFrame.assessment",
        lambda item: item.generation.payload["promptFrame"].get("assessment"),
    ),
)


def shared_default_locale_assets(release: CompiledRelease) -> tuple[SharedLocaleAsset, ...]:
    """콘텐츠 존재 게이트: 비-기본 locale 이 기본 언어와 그대로 공유하는 자산들.

    매니페스트가 그 언어 pointer 를 ko 자산에 걸어도 membership 은 생긴다 — 존재
    검사만으로는 한국어 본문을 그 언어로 발행하는 사고를 못 막는다. 그래서 자산
    하나하나가 ko 와 **달라야** 한다고 요구한다. 대조 상대가 없는 챕터(그 언어에만
    있는 챕터)는 가릴 ko 본문이 없으므로 건너뛴다.
    """

    items = _localized_chapters(release)
    default = {
        item.membership.chapter_uid: item for item in items if item.locale == DEFAULT_CONTENT_LOCALE
    }
    shared: list[SharedLocaleAsset] = []
    for item in items:
        if item.locale == DEFAULT_CONTENT_LOCALE:
            continue
        baseline = default.get(item.membership.chapter_uid)
        if baseline is None:
            continue
        for asset, read in _LOCALIZED_ASSETS:
            revision = read(item)
            if revision is None or revision != read(baseline):
                continue
            shared.append(
                SharedLocaleAsset(
                    character_uid=item.membership.character_uid,
                    character_slug=item.character.character_slug,
                    chapter_uid=item.membership.chapter_uid,
                    chapter_slug=item.chapter.chapter_slug,
                    locale=item.locale,
                    asset=asset,
                    revision=revision,
                )
            )
    return tuple(
        sorted(
            shared,
            key=lambda item: (
                str(item.character_uid),
                str(item.chapter_uid),
                item.locale,
                item.asset,
            ),
        )
    )


def _quest_shape_mismatches(
    items: Collection[_LocalizedChapter],
) -> list[StructuralMismatch]:
    """캐릭터 단위 항목: 챕터 순서와 chapterId 집합이 언어마다 같아야 한다."""

    shapes: dict[tuple[UUID, str], list[tuple[int, object]]] = {}
    labels: dict[UUID, str | None] = {}
    for item in items:
        labels[item.membership.character_uid] = item.character.character_slug
        shapes.setdefault((item.membership.character_uid, item.locale), []).append(
            (
                item.membership.number,
                item.chapter.payload["chapterDefinition"].get("chapterId"),
            )
        )
    findings: list[StructuralMismatch] = []
    for (character_uid, locale), shape in sorted(shapes.items(), key=lambda kv: str(kv[0])):
        if locale == DEFAULT_CONTENT_LOCALE:
            continue
        baseline = shapes.get((character_uid, DEFAULT_CONTENT_LOCALE))
        if baseline is None or sorted(baseline) == sorted(shape):
            continue
        findings.append(
            StructuralMismatch(
                character_uid=character_uid,
                character_slug=labels[character_uid],
                chapter_uid=None,
                chapter_slug=None,
                field="quest.chapters",
                locales=(DEFAULT_CONTENT_LOCALE, locale),
            )
        )
    return findings


def structural_mismatch_chapters(release: CompiledRelease) -> tuple[StructuralMismatch, ...]:
    """구조 동일성 게이트: 언어 사이에서 갈리면 안 되는 필드들의 불일치 목록.

    브리프의 서명은 `(release, definitions)` 였지만 두 번째 인자는 죽은 값이다 —
    비교 대상이 전부 컴파일된 payload 와 sources 안에 이미 들어 있고, 게이트가
    파일 트리를 다시 읽으면 publish 와 컴파일러가 서로 다른 스냅샷을 볼 수 있다.
    """

    items = _localized_chapters(release)
    default = {
        item.membership.chapter_uid: item for item in items if item.locale == DEFAULT_CONTENT_LOCALE
    }
    findings: list[StructuralMismatch] = []
    for item in items:
        if item.locale == DEFAULT_CONTENT_LOCALE:
            continue
        baseline = default.get(item.membership.chapter_uid)
        if baseline is None:
            continue
        for field, read in _STRUCTURAL_FIELDS:
            if canonical_json(read(item)) == canonical_json(read(baseline)):
                continue
            findings.append(
                StructuralMismatch(
                    character_uid=item.membership.character_uid,
                    character_slug=item.character.character_slug,
                    chapter_uid=item.membership.chapter_uid,
                    chapter_slug=item.chapter.chapter_slug,
                    field=field,
                    locales=(DEFAULT_CONTENT_LOCALE, item.locale),
                )
            )
    findings.extend(_quest_shape_mismatches(items))
    return tuple(
        sorted(
            findings,
            key=lambda item: (
                str(item.character_uid),
                str(item.chapter_uid),
                item.field,
                item.locales,
            ),
        )
    )


def _reject_incomplete_locales(compiled: CompiledRelease) -> None:
    slugs = {item.character_uid: item.character_slug for item in compiled.characters}
    incomplete = locale_incomplete_characters(
        item for item in compiled.memberships if isinstance(item, CompiledReleaseChapter)
    )
    if incomplete:
        named = ", ".join(f"{slugs.get(uid) or '?'} ({uid})" for uid in incomplete)
        raise ContentPublishError(
            "release chapters are missing locales for some characters: "
            f"{named}; every chapter of a character, FREE_CHAT included, must carry the "
            "same locale set"
        )
    gaps = locale_membership_gaps(compiled)
    if not gaps:
        return
    first = gaps[0]
    raise ContentPublishError(
        "release character and chapter memberships are missing locales for some "
        f"characters: {first.character_slug or '?'} ({first.character_uid}) carries "
        f"character locales {list(first.character_locales)} but chapter locales "
        f"{list(first.chapter_locales)}; locales {list(first.differing)} have content "
        "on one axis only. A locale the character carries must also carry that "
        "character's chapters — the catalog advertises it and run create would refuse it"
    )


def _reject_shared_default_locale_content(compiled: CompiledRelease) -> None:
    shared = shared_default_locale_assets(compiled)
    if not shared:
        return
    first = shared[0]
    raise ContentPublishError(
        f"the {first.locale} release reuses {DEFAULT_CONTENT_LOCALE} content "
        f"({len(shared)} shared asset(s)): character={first.character_slug or first.character_uid} "
        f"chapter={first.chapter_slug or first.chapter_uid} "
        f"{first.asset} revision {first.revision} is the {DEFAULT_CONTENT_LOCALE} revision; "
        f"author a {first.locale} revision of that asset and wire it into the pointer manifest"
    )


def _reject_structural_mismatches(compiled: CompiledRelease) -> None:
    mismatches = structural_mismatch_chapters(compiled)
    if not mismatches:
        return
    first = mismatches[0]
    raise ContentPublishError(
        f"structural mismatch between locales {'/'.join(first.locales)} "
        f"({len(mismatches)} field(s)): "
        f"character={first.character_slug or first.character_uid} "
        f"chapter={first.chapter_slug or first.chapter_uid or '-'} "
        f"field={first.field}; a locale may change wording, not structure"
    )


def publish(
    *,
    data_dir: Path,
    engine: sa.Engine,
    expected_release_id: str | None = None,
    model_configs: GenerationModelConfigSelection | None = None,
) -> PublishReport:
    """매니페스트가 나르는 **모든** locale 을 한 릴리스로 발행한다.

    발행 단위는 언어가 아니라 매니페스트다 — 언어마다 따로 발행하면 두 언어가 서로
    다른 릴리스에 걸려 카탈로그와 run pin 이 갈린다. 게이트는 완전성 → 콘텐츠 존재 →
    구조 동일성 순으로 돈다. 저작자가 먼저 고쳐야 하는 것이 먼저 나와야 한다.
    """

    compiled = _compile(data_dir, model_configs)
    _reject_incomplete_locales(compiled)
    _reject_shared_default_locale_content(compiled)
    _reject_structural_mismatches(compiled)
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
    locale: str | None = None,
) -> tuple[DriftFinding, ...]:
    """data/ 와 DB head 를 대조한다. locale 을 주면 그 언어 membership 만 본다.

    기본값은 전 언어다 — 릴리스 하나가 여러 언어를 나르므로, 언어 하나를 기본으로
    삼으면 나머지 언어의 membership 이 전부 "예상 밖의 행"으로 보고된다.
    """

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
    if locale is not None:
        # 언어 필터는 membership 축에만 건다 — 버전 행은 언어 중립이고, 같은 릴리스의
        # 다른 언어가 그 행을 함께 쓰므로 해시 대조는 언제나 전부 돈다.
        character_memberships = {
            key: value for key, value in character_memberships.items() if key[2] == locale
        }
        chapter_memberships = {
            key: value for key, value in chapter_memberships.items() if key[2] == locale
        }
        actual_characters = {
            key: value for key, value in actual_characters.items() if key[2] == locale
        }
        actual_memberships = {
            key: value for key, value in actual_memberships.items() if key[2] == locale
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
    "LocaleMembershipGap",
    "PublishReport",
    "SharedLocaleAsset",
    "StructuralMismatch",
    "locale_incomplete_characters",
    "locale_membership_gaps",
    "_reuse_or_insert_version",
    "publish",
    "shared_default_locale_assets",
    "structural_mismatch_chapters",
    "verify",
]
