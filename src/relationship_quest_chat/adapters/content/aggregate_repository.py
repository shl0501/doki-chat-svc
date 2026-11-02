from __future__ import annotations

import pickle
import sys
from collections import OrderedDict
from dataclasses import replace
from threading import Lock
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import aggregate_order_by

from relationship_quest_chat.adapters.content.compiled_repository import (
    _decode_cursor,
    _encode_cursor,
    _materialize_compiled,
    _validate_limit,
)
from relationship_quest_chat.adapters.storage.postgres.content_schema import (
    chapter_versions,
    character_versions,
    content_release_head,
    content_releases,
    generation_profile_versions,
    release_chapters,
    release_characters,
)
from relationship_quest_chat.application.errors import (
    CatalogUnresolvable,
    ChapterNotFound,
    CharacterNotFound,
    ContentNotPublished,
    ContentReleaseInvalid,
    InvalidPagination,
    LocaleNotAvailable,
)
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    AggregateVersionRef,
    ChapterCatalogItem,
    CompiledChapterVersion,
    CompiledCharacterVersion,
    CompiledGenerationProfileVersion,
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    RunContentBundle,
)
from relationship_quest_chat.ports.content_registry import ContentSourceError
from relationship_quest_chat.ports.content_repository import (
    CatalogPage,
    CharacterDetail,
    CharacterSummary,
)

#: 발행 콘텐츠 자체가 깨졌다는 뜻의 예외들. HTTP 오류 기록이 어느 캐릭터·챕터·언어·릴리스에서
#: 났는지 남길 수 있게 `content_context` 속성을 붙여 그대로 다시 던진다.
_CONTENT_CONTEXT_ERRORS = (ContentReleaseInvalid, CatalogUnresolvable, ContentSourceError)


def _attach_content_context(
    exc: BaseException,
    *,
    character_uid: UUID | None = None,
    chapter_uid: UUID | None = None,
    locale: str | None = None,
    release_id: str | None = None,
) -> None:
    """가장 안쪽에서 붙인 맥락을 지킨다. 값은 운영 이벤트 필드 이름 그대로다."""

    if getattr(exc, "content_context", None) is not None:
        return
    context: dict[str, str] = {}
    if character_uid is not None:
        context["characterUid"] = str(character_uid)
    if chapter_uid is not None:
        context["chapterUid"] = str(chapter_uid)
    if locale is not None:
        context["locale"] = locale
    if release_id is not None:
        context["releaseId"] = release_id
    exc.content_context = context  # type: ignore[attr-defined]


_release_id = sa.bindparam("release_id", value="release-plan")
_after_order = sa.bindparam("after_order", value=None, type_=sa.Integer)
_after_uid = sa.bindparam(
    "after_uid", value=UUID("00000000-0000-0000-0000-000000000000"), type_=sa.Uuid()
)
_page_limit = sa.bindparam("page_limit", value=21, type_=sa.Integer)
#: 카탈로그는 캐릭터당 한 행이다 — 기본 언어 membership이 표시값을 고른다.
#: 그 한 행이 나르는 언어는 아래 grouped subquery가 한 번에 모은다(availableLocales).
_catalog_locale = sa.bindparam("catalog_locale", value=DEFAULT_CONTENT_LOCALE, type_=sa.Text)
_detail_release_id = sa.bindparam("detail_release_id")


def _character_locales(release_param: sa.BindParameter) -> sa.Subquery:
    """릴리스 하나의 캐릭터별 locale 집합. 캐릭터마다 질의하지 않는다(N+1 금지)."""

    memberships = release_characters.alias()
    return (
        sa.select(
            memberships.c.character_uid.label("character_uid"),
            sa.func.array_agg(sa.distinct(memberships.c.locale)).label(
                "available_locales"
            ),
        )
        .where(memberships.c.release_id == release_param)
        .group_by(memberships.c.character_uid)
        .subquery()
    )


def _locale_axis(table: sa.Table, release_param: sa.BindParameter, character_param) -> sa.Subquery:
    column = table.alias()
    conditions = [column.c.release_id == release_param]
    if character_param is not None:
        conditions.append(column.c.character_uid == character_param)
    return (
        sa.select(
            column.c.character_uid.label("character_uid"),
            sa.func.array_agg(
                aggregate_order_by(sa.distinct(column.c.locale), column.c.locale.asc())
            ).label("locales"),
        )
        .where(*conditions)
        .group_by(column.c.character_uid)
        .subquery()
    )


def _locale_disagreement_query(
    release_param: sa.BindParameter, character_param=None
) -> sa.Select:
    """캐릭터 축과 챕터 축이 같은 언어를 나르지 않는 캐릭터.

    발행 게이트(`locale_membership_gaps`)가 같은 불변식을 앞에서 막지만, 서빙은
    게이트를 거치지 않은 행(손으로 넣은 행, 중단된 발행)도 읽는다. 카탈로그가 run 이
    열 수 없는 언어를 광고하느니 닫는 편이 낫다 — compiled adapter 와 같은 판정이다.
    묶음 질의 두 개를 FULL OUTER JOIN 한다(캐릭터마다 질의하지 않는다).
    """

    characters_axis = _locale_axis(release_characters, release_param, character_param)
    chapters_axis = _locale_axis(release_chapters, release_param, character_param)
    return (
        sa.select(
            sa.func.coalesce(
                characters_axis.c.character_uid, chapters_axis.c.character_uid
            ).label("character_uid")
        )
        .select_from(
            sa.join(
                characters_axis,
                chapters_axis,
                characters_axis.c.character_uid == chapters_axis.c.character_uid,
                full=True,
            )
        )
        .where(characters_axis.c.locales.is_distinct_from(chapters_axis.c.locales))
        .limit(1)
    )


LIST_CHARACTER_LOCALES = _character_locales(_release_id)
DETAIL_CHARACTER_LOCALES = _character_locales(_detail_release_id)
#: 목록은 릴리스 전체를, 단일 팩은 요청한 캐릭터만 본다 — 다른 캐릭터의 깨진 팩이 단일
#: 팩 조회를 실패시키지 않는다는 계약을 지킨다.
LIST_LOCALE_DISAGREEMENTS = _locale_disagreement_query(_release_id)
DETAIL_LOCALE_DISAGREEMENTS = _locale_disagreement_query(
    _detail_release_id, sa.bindparam("detail_character_uid")
)

LIST_CHARACTERS_QUERY = (
    sa.select(
        release_characters.c.character_uid,
        character_versions.c.slug,
        character_versions.c.name,
        character_versions.c.tagline,
        release_characters.c.display_order,
        LIST_CHARACTER_LOCALES.c.available_locales,
    )
    .select_from(
        release_characters.join(
            character_versions,
            sa.and_(
                character_versions.c.id == release_characters.c.character_version_id,
                character_versions.c.character_uid == release_characters.c.character_uid,
            ),
        ).join(
            LIST_CHARACTER_LOCALES,
            LIST_CHARACTER_LOCALES.c.character_uid == release_characters.c.character_uid,
        )
    )
    .where(
        release_characters.c.release_id == _release_id,
        release_characters.c.locale == _catalog_locale,
        sa.or_(
            _after_order.is_(None),
            sa.tuple_(
                release_characters.c.display_order,
                release_characters.c.character_uid,
            )
            > sa.tuple_(_after_order, _after_uid),
        ),
    )
    .order_by(release_characters.c.display_order, release_characters.c.character_uid)
    .limit(_page_limit)
)

CHARACTER_DETAIL_QUERY = (
    sa.select(
        release_characters.c.character_uid,
        character_versions.c.slug.label("character_slug"),
        character_versions.c.name,
        character_versions.c.tagline,
        release_characters.c.display_order,
        release_chapters.c.chapter_uid,
        chapter_versions.c.slug.label("chapter_slug"),
        chapter_versions.c.source_chapter_revision,
        release_chapters.c.number,
        chapter_versions.c.title,
        chapter_versions.c.goal,
        chapter_versions.c.turn_limit,
        chapter_versions.c.entry_stage,
        chapter_versions.c.kernel_ready,
        # payload 전체가 아니라 카탈로그 카드가 쓰는 두 스칼라만 뽑는다.
        chapter_versions.c.payload["chapterDefinition"]["runtime"]["mode"]
        .astext.label("mode"),
        chapter_versions.c.payload["chapterDefinition"]["scene"]["backgrounds"].label(
            "backgrounds"
        ),
        DETAIL_CHARACTER_LOCALES.c.available_locales,
    )
    .select_from(
        release_characters.join(
            character_versions,
            character_versions.c.id == release_characters.c.character_version_id,
        )
        .join(
            DETAIL_CHARACTER_LOCALES,
            DETAIL_CHARACTER_LOCALES.c.character_uid == release_characters.c.character_uid,
        )
        .outerjoin(
            release_chapters,
            sa.and_(
                release_chapters.c.release_id == release_characters.c.release_id,
                release_chapters.c.character_uid == release_characters.c.character_uid,
                release_chapters.c.locale == release_characters.c.locale,
            ),
        )
        .outerjoin(
            chapter_versions,
            chapter_versions.c.id == release_chapters.c.chapter_version_id,
        )
    )
    .where(
        release_characters.c.release_id == _detail_release_id,
        release_characters.c.character_uid == sa.bindparam("detail_character_uid"),
        release_characters.c.locale == _catalog_locale,
    )
    .order_by(release_chapters.c.number, release_chapters.c.chapter_uid)
)

#: run이 pin할 세 버전. 캐릭터도 locale 축이므로(migration 0026) 두 membership을
#: 같은 언어로 맞물려 읽는다 — 스냅샷 FK가 강제하는 조합과 같은 조합이다.
RUN_MEMBERSHIP_QUERY = (
    sa.select(
        release_characters.c.character_version_id,
        release_chapters.c.chapter_version_id,
        release_chapters.c.generation_profile_version_id,
    )
    .select_from(
        release_chapters.join(
            release_characters,
            sa.and_(
                release_characters.c.release_id == release_chapters.c.release_id,
                release_characters.c.character_uid == release_chapters.c.character_uid,
                release_characters.c.locale == release_chapters.c.locale,
            ),
        )
    )
    .where(
        release_chapters.c.release_id == sa.bindparam("release_id"),
        release_chapters.c.character_uid == sa.bindparam("character_uid"),
        release_chapters.c.chapter_uid == sa.bindparam("chapter_uid"),
        release_chapters.c.locale == sa.bindparam("membership_locale"),
    )
)


class PostgresContentRepository:
    def __init__(self, engine: sa.Engine) -> None:
        self._engine = engine
        self._content_cache = OrderedDict()
        self._cache_lock = Lock()
        self._cache_bytes = 0
        self._cache_max_entries = 128
        self._cache_max_bytes = 32 * 1024 * 1024

    def current_head(self) -> str | None:
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            return connection.execute(
                sa.select(content_release_head.c.release_id)
            ).scalar_one_or_none()

    @staticmethod
    def _release_id(connection: sa.Connection, supplied: str | None) -> str:
        if supplied is not None:
            return supplied
        release_id = connection.execute(
            sa.select(content_release_head.c.release_id)
        ).scalar_one_or_none()
        if release_id is None:
            raise ContentNotPublished("content has not been published")
        return release_id

    def list_characters(
        self, *, limit: int = 20, cursor: str | None = None
    ) -> CatalogPage:
        _validate_limit(limit)
        cursor_release: str | None = None
        after_order: int | None = None
        after_uid = UUID("00000000-0000-0000-0000-000000000000")
        if cursor is not None:
            cursor_release, after_order, after_uid = _decode_cursor(cursor)
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            release_id = self._release_id(connection, cursor_release)
            if cursor_release is not None and not connection.execute(
                sa.select(
                    sa.exists(
                        sa.select(content_releases.c.id).where(
                            content_releases.c.id == release_id
                        )
                    )
                )
            ).scalar_one():
                raise InvalidPagination("catalog cursor release does not exist")
            if (
                connection.execute(
                    LIST_LOCALE_DISAGREEMENTS, {"release_id": release_id}
                ).scalar_one_or_none()
                is not None
            ):
                raise ContentReleaseInvalid(
                    "published release character and chapter locales disagree"
                )
            rows = tuple(
                connection.execute(
                    LIST_CHARACTERS_QUERY,
                    {
                        "release_id": release_id,
                        "after_order": after_order,
                        "after_uid": after_uid,
                        "page_limit": limit + 1,
                    },
                ).mappings()
            )
        items = tuple(
            CharacterSummary(
                character_uid=row["character_uid"],
                character_slug=row["slug"],
                name=row["name"],
                tagline=row["tagline"],
                display_order=row["display_order"],
                available_locales=tuple(sorted(row["available_locales"])),
            )
            for row in rows[:limit]
        )
        next_cursor = None
        if len(rows) > limit:
            last = items[-1]
            next_cursor = _encode_cursor(
                release_id=release_id,
                display_order=last.display_order,
                character_uid=last.character_uid,
            )
        return CatalogPage(items=items, next_cursor=next_cursor)

    def character_detail(
        self, character_uid: UUID, *, release_id: str | None = None
    ) -> CharacterDetail:
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            selected_release = self._release_id(connection, release_id)
            if (
                connection.execute(
                    DETAIL_LOCALE_DISAGREEMENTS,
                    {
                        "detail_release_id": selected_release,
                        "detail_character_uid": character_uid,
                    },
                ).scalar_one_or_none()
                is not None
            ):
                raise ContentReleaseInvalid(
                    "published release character and chapter locales disagree"
                )
            rows = tuple(
                connection.execute(
                    CHARACTER_DETAIL_QUERY,
                    {
                        "detail_release_id": selected_release,
                        "detail_character_uid": character_uid,
                    },
                ).mappings()
            )
        if not rows:
            raise CharacterNotFound(str(character_uid))
        first = rows[0]
        chapters = tuple(
            ChapterCatalogItem(
                chapter_uid=row["chapter_uid"],
                chapter_slug=row["chapter_slug"],
                source_chapter_revision=row["source_chapter_revision"],
                number=row["number"],
                title=row["title"],
                goal=row["goal"],
                turn_limit=row["turn_limit"],
                entry_stage=row["entry_stage"],
                kernel_ready=row["kernel_ready"],
                mode=row["mode"] or "CHAPTER",
                backgrounds=tuple(sorted(row["backgrounds"] or {})),
            )
            for row in rows
            if row["chapter_uid"] is not None
        )
        return CharacterDetail(
            character_uid=first["character_uid"],
            character_slug=first["character_slug"],
            name=first["name"],
            tagline=first["tagline"],
            display_order=first["display_order"],
            chapters=chapters,
            available_locales=tuple(sorted(first["available_locales"])),
        )

    def run_content(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        release_id: str | None = None,
        locale: str,
    ) -> RunContentBundle:
        resolved_release: list[str] = []
        try:
            return self._run_content(
                character_uid=character_uid,
                chapter_uid=chapter_uid,
                release_id=release_id,
                locale=locale,
                resolved_release=resolved_release,
            )
        except _CONTENT_CONTEXT_ERRORS as exc:
            _attach_content_context(
                exc,
                character_uid=character_uid,
                chapter_uid=chapter_uid,
                locale=locale,
                release_id=resolved_release[0] if resolved_release else release_id,
            )
            raise

    def _run_content(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        release_id: str | None,
        locale: str,
        resolved_release: list[str],
    ) -> RunContentBundle:
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            selected_release = self._release_id(connection, release_id)
            resolved_release.append(selected_release)
            membership = connection.execute(
                RUN_MEMBERSHIP_QUERY,
                {
                    "release_id": selected_release,
                    "character_uid": character_uid,
                    "chapter_uid": chapter_uid,
                    "membership_locale": locale,
                },
            ).mappings().one_or_none()
            if membership is None:
                character_exists = connection.execute(
                    sa.select(
                        sa.exists(
                            sa.select(release_characters.c.character_uid).where(
                                release_characters.c.release_id == selected_release,
                                release_characters.c.character_uid == character_uid,
                            )
                        )
                    )
                ).scalar_one()
                if not character_exists:
                    raise CharacterNotFound(str(character_uid))
                chapter_exists_any_locale = connection.execute(
                    sa.select(
                        sa.exists(
                            sa.select(release_chapters.c.chapter_uid).where(
                                release_chapters.c.release_id == selected_release,
                                release_chapters.c.character_uid == character_uid,
                                release_chapters.c.chapter_uid == chapter_uid,
                            )
                        )
                    )
                ).scalar_one()
                if chapter_exists_any_locale:
                    raise LocaleNotAvailable(
                        f"chapter {chapter_uid} has no {locale} content in this release"
                    )
                raise ChapterNotFound(str(chapter_uid))
            ref = AggregateVersionRef(
                release_id=selected_release,
                character_version_id=membership["character_version_id"],
                chapter_version_id=membership["chapter_version_id"],
                generation_profile_version_id=membership["generation_profile_version_id"],
            )
            return self._load_ref(connection, ref)

    def pinned_run_content(self, ref: AggregateVersionRef) -> RunContentBundle:
        try:
            return self._pinned_run_content(ref)
        except _CONTENT_CONTEXT_ERRORS as exc:
            # pin은 version ID만 들고 있다. UID와 언어는 적재가 끝나야 알 수 있다.
            _attach_content_context(exc, release_id=ref.release_id)
            raise

    def _pinned_run_content(self, ref: AggregateVersionRef) -> RunContentBundle:
        with self._engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            valid = connection.execute(
                sa.select(
                    sa.exists(
                        sa.select(release_chapters.c.chapter_uid)
                        .join(
                            release_characters,
                            sa.and_(
                                release_characters.c.release_id == release_chapters.c.release_id,
                                release_characters.c.character_uid
                                == release_chapters.c.character_uid,
                                release_characters.c.locale == release_chapters.c.locale,
                            ),
                        )
                        .where(
                            release_chapters.c.release_id == ref.release_id,
                            release_characters.c.character_version_id == ref.character_version_id,
                            release_chapters.c.chapter_version_id == ref.chapter_version_id,
                            release_chapters.c.generation_profile_version_id
                            == ref.generation_profile_version_id,
                        )
                    )
                )
            ).scalar_one()
            if not valid:
                raise ContentReleaseInvalid("pinned aggregate membership is invalid")
            # Membership validation remains authoritative even on cache hits.
            cached = self.cached_ref(ref)
            if cached is not None:
                return cached
            content = self._load_ref(connection, ref)
        # Only this owned read-only transaction can populate the cache. The
        # transaction-local loader is also used during unpublished writes.
        self.remember_ref(ref, content)
        return content

    def cached_ref(self, ref: AggregateVersionRef) -> RunContentBundle | None:
        """A committed bundle for this exact pinned ref, or None.

        Every entry was loaded from published, committed versions, so a hit is
        safe to hand to any caller, including one inside a write transaction.
        """
        with self._cache_lock:
            cached = self._content_cache.get(ref)
            if cached is None:
                return None
            self._content_cache.move_to_end(ref)
            payload = cached[0]
        return pickle.loads(payload)

    def load_pinned_ref(
        self, connection: sa.Connection, ref: AggregateVersionRef
    ) -> RunContentBundle:
        """The bundle a run row pins, through the cache.

        A run header names version ids that were published before the run was
        created and are never rewritten, so the bundle behind them is immutable
        and may be remembered. This is the one loader a write transaction may
        take a cache hit from; `_load_ref` alone stays for reads of content
        that this same transaction may still be writing.
        """
        cached = self.cached_ref(ref)
        if cached is not None:
            return cached
        content = self._load_ref(connection, ref)
        self.remember_ref(ref, content)
        return content

    def remember_ref(self, ref: AggregateVersionRef, content: RunContentBundle) -> None:
        payload = pickle.dumps(content, protocol=pickle.HIGHEST_PROTOCOL)
        size = sys.getsizeof(payload) + sys.getsizeof(ref) + 256
        with self._cache_lock:
            if size <= self._cache_max_bytes and self._cache_max_entries > 0:
                previous = self._content_cache.pop(ref, None)
                if previous is not None:
                    self._cache_bytes -= previous[1]
                while self._content_cache and (
                    len(self._content_cache) >= self._cache_max_entries
                    or self._cache_bytes + size > self._cache_max_bytes
                ):
                    _, (_, evicted_size) = self._content_cache.popitem(last=False)
                    self._cache_bytes -= evicted_size
                self._content_cache[ref] = (payload, size)
                self._cache_bytes += size

    def _load_ref(
        self, connection: sa.Connection, ref: AggregateVersionRef
    ) -> RunContentBundle:
        character_row = connection.execute(
            sa.select(character_versions).where(
                character_versions.c.id == ref.character_version_id
            )
        ).mappings().one()
        # (release, chapter_version_id)가 locale을 결정한다 — 스냅샷 unique가
        # 그 조합의 단일성을 보장하므로 membership locale을 명시적으로 골라 쓴다.
        target_locale = (
            sa.select(release_chapters.c.locale)
            .where(
                release_chapters.c.release_id == ref.release_id,
                release_chapters.c.chapter_version_id == ref.chapter_version_id,
            )
            .limit(1)
            .scalar_subquery()
        )
        chapter_rows = tuple(
            connection.execute(
                sa.select(
                    chapter_versions,
                    release_chapters.c.chapter_version_id,
                    release_chapters.c.generation_profile_version_id,
                    release_chapters.c.locale.label("membership_locale"),
                    release_chapters.c.number.label("membership_number"),
                )
                .join(
                    release_chapters,
                    release_chapters.c.chapter_version_id == chapter_versions.c.id,
                )
                .where(
                    release_chapters.c.release_id == ref.release_id,
                    release_chapters.c.character_uid == character_row["character_uid"],
                    release_chapters.c.locale == target_locale,
                )
                .order_by(release_chapters.c.number, release_chapters.c.chapter_uid)
            ).mappings()
        )
        generation_row = connection.execute(
            sa.select(generation_profile_versions).where(
                generation_profile_versions.c.id == ref.generation_profile_version_id
            )
        ).mappings().one()
        try:
            compiled_character = CompiledCharacterVersion(
                character_uid=character_row["character_uid"],
                revision=character_row["revision"],
                character_slug=character_row["slug"],
                name=character_row["name"],
                tagline=character_row["tagline"],
                display_order=character_row["display_order"],
                persona=character_row["persona"],
                sources=(),
                payload_hash=character_row["payload_hash"],
            )
            compiled_chapters = tuple(
                CompiledChapterVersion(
                    chapter_uid=row["chapter_uid"],
                    character_uid=character_row["character_uid"],
                    revision=row["revision"],
                    source_chapter_revision=row["source_chapter_revision"],
                    chapter_slug=row["slug"],
                    number=row["membership_number"],
                    title=row["title"],
                    goal=row["goal"],
                    turn_limit=row["turn_limit"],
                    entry_stage=row["entry_stage"],
                    kernel_ready=row["kernel_ready"],
                    required_predecessors=tuple(
                        UUID(value) for value in row["payload"]["requiredPredecessorUids"]
                    ),
                    payload=row["payload"],
                    sources=(),
                    payload_hash=row["payload_hash"],
                )
                for row in chapter_rows
            )
            target_index = next(
                index
                for index, row in enumerate(chapter_rows, start=1)
                if row["chapter_version_id"] == ref.chapter_version_id
            )
            generation = CompiledGenerationProfileVersion(
                revision=generation_row["revision"],
                payload=generation_row["payload"],
                sources=(),
                payload_hash=generation_row["payload_hash"],
            )
            fake = CompiledRelease(
                characters=(compiled_character,),
                chapters=compiled_chapters,
                generation_profiles=(generation,),
                memberships=(
                    CompiledReleaseCharacter(
                        character_uid=compiled_character.character_uid,
                        character_revision=compiled_character.revision,
                        display_order=compiled_character.display_order,
                        # 챕터 행들이 이미 한 언어로 좁혀져 있다 — 캐릭터 membership도
                        # 같은 언어여야 여정 목록이 그 언어 안에서만 이어진다.
                        locale=chapter_rows[0]["membership_locale"],
                    ),
                    *(
                        CompiledReleaseChapter(
                            character_uid=compiled_character.character_uid,
                            chapter_uid=row["chapter_uid"],
                            chapter_revision=row["revision"],
                            generation_profile_revision=generation.revision,
                            number=row["membership_number"],
                            locale=row["membership_locale"],
                        )
                        for row in chapter_rows
                    ),
                ),
                manifest_hash="",
            )
            materialized = _materialize_compiled(
                fake,
                AggregateVersionRef(
                    release_id=ref.release_id,
                    character_version_id=1,
                    chapter_version_id=target_index,
                    generation_profile_version_id=1,
                ),
            )
            return replace(
                materialized,
                ref=ref,
                character=replace(
                    materialized.character, version_id=ref.character_version_id
                ),
                chapter=replace(materialized.chapter, version_id=ref.chapter_version_id),
                generation=replace(
                    materialized.generation,
                    version_id=ref.generation_profile_version_id,
                ),
            )
        except (
            AttributeError,
            KeyError,
            RuntimeError,
            StopIteration,
            TypeError,
            ValueError,
        ) as exc:
            raise ContentReleaseInvalid("published aggregate payload is invalid") from exc


__all__ = [
    "CHARACTER_DETAIL_QUERY",
    "LIST_CHARACTERS_QUERY",
    "PostgresContentRepository",
    "RUN_MEMBERSHIP_QUERY",
]
