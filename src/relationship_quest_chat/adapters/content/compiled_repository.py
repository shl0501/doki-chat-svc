from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from relationship_quest_chat.application.errors import (
    ChapterNotFound,
    CharacterNotFound,
    ContentNotPublished,
    ContentReleaseInvalid,
    InvalidPagination,
    LocaleNotAvailable,
)
from relationship_quest_chat.domain.activity.models import parse_activity_definition
from relationship_quest_chat.domain.chapter.definitions import parse_chapter_definition
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from relationship_quest_chat.domain.content.aggregates import (
    DEFAULT_CONTENT_LOCALE,
    AggregateVersionRef,
    ChapterCatalogItem,
    ChapterContent,
    CharacterContent,
    CompiledRelease,
    CompiledReleaseChapter,
    CompiledReleaseCharacter,
    GenerationProfile,
    RunContentBundle,
    canonical_hash,
)
from relationship_quest_chat.domain.model_config import parse_model_config
from relationship_quest_chat.domain.prompting.bundles import parse_split_prompt_bundle
from relationship_quest_chat.domain.prompting.frame import parse_prompt_frame
from relationship_quest_chat.domain.prompting.modular_models import R5_PERSONA_TYPES
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    parse_relationship_profile,
)
from relationship_quest_chat.ports.content_repository import (
    CatalogPage,
    CharacterDetail,
    CharacterSummary,
)

_CURSOR_VERSION = 1


def _default_release_id(compiled: CompiledRelease) -> str:
    return f"release-{compiled.manifest_hash[:32]}"


def _encode_cursor(*, release_id: str, display_order: int, character_uid: UUID) -> str:
    payload = {
        "v": _CURSOR_VERSION,
        "releaseId": release_id,
        "displayOrder": display_order,
        "characterUid": str(character_uid),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, int, UUID]:
    try:
        if not cursor or "=" in cursor:
            raise ValueError
        raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        payload = json.loads(raw)
        if not isinstance(payload, dict) or set(payload) != {
            "v",
            "releaseId",
            "displayOrder",
            "characterUid",
        }:
            raise ValueError
        if payload["v"] != _CURSOR_VERSION or not isinstance(payload["releaseId"], str):
            raise ValueError
        if isinstance(payload["displayOrder"], bool) or not isinstance(
            payload["displayOrder"], int
        ):
            raise ValueError
        character_uid = UUID(payload["characterUid"])
        if str(character_uid) != payload["characterUid"]:
            raise ValueError
        if (
            _encode_cursor(
                release_id=payload["releaseId"],
                display_order=payload["displayOrder"],
                character_uid=character_uid,
            )
            != cursor
        ):
            raise ValueError
        return payload["releaseId"], payload["displayOrder"], character_uid
    except (binascii.Error, json.JSONDecodeError, TypeError, ValueError, UnicodeDecodeError):
        raise InvalidPagination("invalid catalog cursor") from None


def _validate_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise InvalidPagination("catalog limit must be between 1 and 100")


def _available_locales(
    release: CompiledRelease, *, only: UUID | None = None
) -> dict[UUID, tuple[str, ...]]:
    """캐릭터마다 이 릴리스가 나르는 locale 정렬 집합(카탈로그 availableLocales).

    출처는 캐릭터 membership이다 — persona가 캐릭터 버전 payload에 실리므로 그 언어의
    캐릭터 membership이 있는지가 곧 그 언어로 run을 열 수 있는지다. 완전성 게이트가
    챕터 membership을 같은 언어 집합으로 맞춰 두므로 둘이 갈리면 릴리스가 깨진 것이고,
    카탈로그가 열리지 않는 언어를 광고하기 전에 실패한다.

    `only`는 한 캐릭터 팩을 읽는 경로가 쓴다 — 다른 캐릭터가 깨져도 이 요청은 살아야
    한다(단일 팩 조회의 계약). 목록 경로는 릴리스 전체를 본다.
    """

    by_character = release.locales_by_character()
    if only is not None:
        by_character = {uid: locales for uid, locales in by_character.items() if uid == only}
    chapter_locales: dict[UUID, set[str]] = {}
    for item in release.memberships:
        if isinstance(item, CompiledReleaseChapter):
            chapter_locales.setdefault(item.character_uid, set()).add(item.locale)
    for character_uid, locales in by_character.items():
        if set(locales) != chapter_locales.get(character_uid, set()):
            raise ContentReleaseInvalid("compiled release character and chapter locales disagree")
    return by_character


def _validate_character_memberships(release: CompiledRelease) -> None:
    """모든 언어의 캐릭터 membership이 실재하는 버전을 같은 display order로 가리킨다."""

    for membership in release.memberships:
        if not isinstance(membership, CompiledReleaseCharacter):
            continue
        character = next(
            (
                item
                for item in release.characters
                if item.character_uid == membership.character_uid
                and item.revision == membership.character_revision
            ),
            None,
        )
        if character is None or character.display_order != membership.display_order:
            raise ContentReleaseInvalid("compiled character membership is invalid")


class CompiledContentRepository:
    """In-memory aggregate adapter for unit and golden tests only."""

    def __init__(
        self,
        releases: CompiledRelease | Mapping[str, CompiledRelease],
        *,
        release_id: str | None = None,
        head_release_id: str | None = None,
    ) -> None:
        if isinstance(releases, CompiledRelease):
            resolved_id = release_id or _default_release_id(releases)
            self._releases = {resolved_id: releases}
            self._head_release_id = head_release_id or resolved_id
        else:
            self._releases = dict(releases)
            self._head_release_id = head_release_id
        if self._head_release_id is not None and self._head_release_id not in self._releases:
            raise ValueError("head release is absent from compiled releases")

    def current_head(self) -> str | None:
        return self._head_release_id

    def _release(
        self, release_id: str | None, *, missing_error: Exception
    ) -> tuple[str, CompiledRelease]:
        selected = release_id if release_id is not None else self.current_head()
        if selected is None:
            raise ContentNotPublished("content has not been published")
        try:
            return selected, self._releases[selected]
        except KeyError:
            raise missing_error from None

    def list_characters(self, *, limit: int = 20, cursor: str | None = None) -> CatalogPage:
        _validate_limit(limit)
        after: tuple[int, UUID] | None = None
        release_id: str | None = None
        if cursor is not None:
            release_id, display_order, character_uid = _decode_cursor(cursor)
            after = (display_order, character_uid)
        selected_id, release = self._release(
            release_id,
            missing_error=InvalidPagination("catalog cursor release does not exist"),
        )
        _validate_character_memberships(release)
        locales_by_character = _available_locales(release)
        membership_by_uid = {
            item.character_uid: item
            for item in release.memberships
            if isinstance(item, CompiledReleaseCharacter) and item.locale == DEFAULT_CONTENT_LOCALE
        }
        # 캐릭터당 한 행이다 — 기본 언어 membership이 고른 버전만 카탈로그에 오른다.
        selected_revisions = {
            uid: item.character_revision for uid, item in membership_by_uid.items()
        }
        candidates = sorted(
            (
                character
                for character in release.characters
                if selected_revisions.get(character.character_uid) == character.revision
                and (after is None or (character.display_order, character.character_uid) > after)
            ),
            key=lambda item: (item.display_order, item.character_uid),
        )
        selected = candidates[: limit + 1]
        items = tuple(
            CharacterSummary(
                character_uid=item.character_uid,
                character_slug=item.character_slug,
                name=item.name,
                tagline=item.tagline,
                display_order=item.display_order,
                available_locales=locales_by_character[item.character_uid],
            )
            for item in selected[:limit]
        )
        next_cursor = None
        if len(selected) > limit:
            last = items[-1]
            next_cursor = _encode_cursor(
                release_id=selected_id,
                display_order=last.display_order,
                character_uid=last.character_uid,
            )
        return CatalogPage(items=items, next_cursor=next_cursor)

    def character_detail(
        self, character_uid: UUID, *, release_id: str | None = None
    ) -> CharacterDetail:
        _selected_id, release = self._release(
            release_id,
            missing_error=CharacterNotFound(str(character_uid)),
        )
        membership = next(
            (
                item
                for item in release.memberships
                if isinstance(item, CompiledReleaseCharacter)
                and item.character_uid == character_uid
                and item.locale == DEFAULT_CONTENT_LOCALE
            ),
            None,
        )
        if membership is None:
            raise CharacterNotFound(str(character_uid))
        locales = _available_locales(release, only=character_uid)[character_uid]
        # 표시값은 기본 언어 membership이 고른 버전에서 읽는다(Task 4가 availableLocales를
        # 더한 뒤에도 카탈로그는 캐릭터당 한 행이고 표시값은 기본 언어다).
        character = next(
            (
                item
                for item in release.characters
                if item.character_uid == character_uid
                and item.revision == membership.character_revision
            ),
            None,
        )
        if character is None:
            raise ContentReleaseInvalid("compiled character membership is invalid")
        chapters = _journey_chapters(release, character_uid, locale=DEFAULT_CONTENT_LOCALE)
        return CharacterDetail(
            character_uid=character.character_uid,
            character_slug=character.character_slug,
            name=character.name,
            tagline=character.tagline,
            display_order=membership.display_order,
            chapters=chapters,
            available_locales=locales,
        )

    def run_content(
        self,
        *,
        character_uid: UUID,
        chapter_uid: UUID,
        release_id: str | None = None,
        locale: str = DEFAULT_CONTENT_LOCALE,
    ) -> RunContentBundle:
        selected_id, release = self._release(
            release_id,
            missing_error=CharacterNotFound(str(character_uid)),
        )
        character_membership = next(
            (
                item
                for item in release.memberships
                if isinstance(item, CompiledReleaseCharacter)
                and item.character_uid == character_uid
                and item.locale == locale
            ),
            None,
        )
        if character_membership is None:
            # locale을 무시하고 다시 본다 — 캐릭터가 이 release에 있으면 언어 문제다.
            if any(
                isinstance(item, CompiledReleaseCharacter) and item.character_uid == character_uid
                for item in release.memberships
            ):
                raise LocaleNotAvailable(
                    f"character {character_uid} has no {locale} content in this release"
                )
            raise CharacterNotFound(str(character_uid))
        chapter_membership = next(
            (
                item
                for item in release.memberships
                if isinstance(item, CompiledReleaseChapter)
                and item.character_uid == character_uid
                and item.chapter_uid == chapter_uid
                and item.locale == locale
            ),
            None,
        )
        if chapter_membership is None:
            # locale을 무시하고 다시 본다 — 챕터가 이 release에 있으면 언어 문제다.
            any_locale = next(
                (
                    item
                    for item in release.memberships
                    if isinstance(item, CompiledReleaseChapter)
                    and item.character_uid == character_uid
                    and item.chapter_uid == chapter_uid
                ),
                None,
            )
            if any_locale is not None:
                raise LocaleNotAvailable(
                    f"chapter {chapter_uid} has no {locale} content in this release"
                )
            raise ChapterNotFound(str(chapter_uid))
        try:
            character_index = next(
                index
                for index, item in enumerate(release.characters, start=1)
                if item.character_uid == character_uid
                and item.revision == character_membership.character_revision
            )
            chapter_index = next(
                index
                for index, item in enumerate(release.chapters, start=1)
                if item.chapter_uid == chapter_uid
                and item.revision == chapter_membership.chapter_revision
            )
            generation_index = next(
                index
                for index, item in enumerate(release.generation_profiles, start=1)
                if item.revision == chapter_membership.generation_profile_revision
            )
        except StopIteration:
            raise ContentReleaseInvalid("compiled aggregate membership is invalid") from None
        ref = AggregateVersionRef(
            release_id=selected_id,
            character_version_id=character_index,
            chapter_version_id=chapter_index,
            generation_profile_version_id=generation_index,
        )
        return _materialize_compiled(release, ref)

    def pinned_run_content(self, ref: AggregateVersionRef) -> RunContentBundle:
        _selected_id, release = self._release(
            ref.release_id,
            missing_error=ContentReleaseInvalid("pinned release does not exist"),
        )
        if (
            min(
                ref.character_version_id,
                ref.chapter_version_id,
                ref.generation_profile_version_id,
            )
            < 1
        ):
            raise ContentReleaseInvalid("pinned aggregate version does not exist")
        try:
            character = release.characters[ref.character_version_id - 1]
            chapter = release.chapters[ref.chapter_version_id - 1]
            generation = release.generation_profiles[ref.generation_profile_version_id - 1]
        except (IndexError, TypeError):
            raise ContentReleaseInvalid("pinned aggregate version does not exist") from None
        character_membership = next(
            (
                item
                for item in release.memberships
                if isinstance(item, CompiledReleaseCharacter)
                and item.character_uid == character.character_uid
                and item.character_revision == character.revision
                and item.display_order == character.display_order
            ),
            None,
        )
        chapter_membership = next(
            (
                item
                for item in release.memberships
                if isinstance(item, CompiledReleaseChapter)
                and chapter.character_uid == character.character_uid
                and item.character_uid == character.character_uid
                and item.chapter_uid == chapter.chapter_uid
                and item.chapter_revision == chapter.revision
                and item.generation_profile_revision == generation.revision
                and item.number == chapter.number
            ),
            None,
        )
        if character_membership is None or chapter_membership is None:
            raise ContentReleaseInvalid("pinned aggregate membership is invalid")
        return _materialize_compiled(release, ref)


def _materialize_compiled(release: CompiledRelease, ref: AggregateVersionRef) -> RunContentBundle:
    try:
        character = release.characters[ref.character_version_id - 1]
        chapter = release.chapters[ref.chapter_version_id - 1]
        generation = release.generation_profiles[ref.generation_profile_version_id - 1]
        persona_revision = character.persona["revision"]
        persona = parse_persona(
            persona_revision, character.persona, canonical_hash(character.persona)
        )
        if not isinstance(persona, R5_PERSONA_TYPES):
            raise ValueError("published persona is not v5 or v6")

        chapter_payload = chapter.payload
        definition_payload = chapter_payload["chapterDefinition"]
        definition = parse_chapter_definition(
            definition_payload["chapterRevision"],
            definition_payload,
            canonical_hash(definition_payload),
        )
        asset_payload = chapter_payload["chapterAsset"]
        assets = parse_chapter_assets(
            definition.scene.chapter_asset_revision,
            asset_payload,
            canonical_hash(asset_payload),
        )
        profile_payload = chapter_payload["relationshipProfile"]
        parse_relationship_profile(
            profile_payload["revision"], profile_payload, canonical_hash(profile_payload)
        )
        bundle_payload = chapter_payload["splitPromptBundle"]
        prompt_bundle = parse_split_prompt_bundle(
            bundle_payload["splitPromptBundleRevision"],
            bundle_payload,
            canonical_hash(bundle_payload),
        )
        background_assets = {
            key: parse_chapter_assets(
                revision,
                chapter_payload["backgroundAssets"][key],
                canonical_hash(chapter_payload["backgroundAssets"][key]),
            )
            for key, revision in definition.scene.backgrounds
        }
        activity_revision = definition.scene.activity_revision or (
            definition.terminal.activity_revision if definition.terminal is not None else None
        )
        activity = None
        if activity_revision is not None:
            activity_payload = chapter_payload["activities"][activity_revision]
            activity = parse_activity_definition(
                activity_revision, activity_payload, canonical_hash(activity_payload)
            )

        # 여정 목록은 pin된 챕터와 같은 언어여야 한다 — 두 언어가 같은 chapterUid를
        # 재사용하므로, 언어를 고르지 않으면 한 챕터가 두 번 들어온다.
        pinned_locale = next(
            (
                item.locale
                for item in release.memberships
                if isinstance(item, CompiledReleaseChapter)
                and item.chapter_uid == chapter.chapter_uid
                and item.chapter_revision == chapter.revision
            ),
            None,
        )
        journey_chapters = _journey_chapters(release, character.character_uid, locale=pinned_locale)
        next_chapter_id = None
        for index, item in enumerate(journey_chapters):
            if item.chapter_uid != chapter.chapter_uid:
                continue
            # 턴 예산이 없는 챕터(FREE_CHAT)는 진행 대상이 아니므로 후보에서 뺀다.
            successor = next(
                (
                    candidate
                    for candidate in journey_chapters[index + 1 :]
                    if candidate.turn_limit is not None
                ),
                None,
            )
            if successor is not None:
                next_candidate = next(
                    candidate
                    for candidate in release.chapters
                    if candidate.chapter_uid == successor.chapter_uid
                )
                next_chapter_id = next_candidate.payload["chapterDefinition"]["chapterId"]
            break
        contract = definition.to_contract(
            starting_relationship_canon=assets.relationship_canon,
            next_chapter_id=next_chapter_id,
        )

        frame_payload = generation.payload["promptFrame"]
        prompt_frame = parse_prompt_frame(
            frame_payload["promptFrameRevision"],
            frame_payload,
            canonical_hash(frame_payload),
        )
        model_configs = {
            role: parse_model_config(payload["configVersion"], payload, canonical_hash(payload))
            for role, payload in generation.payload["modelConfigs"].items()
        }
        recommendation = prompt_bundle.reply_suggestions
        published_role = generation.payload["promptRoles"].get("replySuggestions")
        if published_role != bundle_payload.get("replySuggestions"):
            raise ContentReleaseInvalid("recommendation role differs from chapter pin")
        if recommendation is not None:
            model = model_configs.get("reply_suggester")
            if (
                prompt_frame.revision != prompt_bundle.effective_frame_revision
                or prompt_frame.reply_suggestions is None
                or model is None
                or model.config_version != recommendation.model_config_revision
            ):
                raise ContentReleaseInvalid("recommendation generation profile pins disagree")
        elif "reply_suggester" in model_configs:
            raise ContentReleaseInvalid("recommendation model requires an authored role")
        return RunContentBundle(
            ref=ref,
            character=CharacterContent(
                version_id=ref.character_version_id,
                character_uid=character.character_uid,
                revision=character.revision,
                character_slug=character.character_slug,
                name=character.name,
                tagline=character.tagline,
                display_order=character.display_order,
                persona=persona,
            ),
            chapter=ChapterContent(
                version_id=ref.chapter_version_id,
                chapter_uid=chapter.chapter_uid,
                revision=chapter.revision,
                source_chapter_revision=chapter.source_chapter_revision,
                chapter_slug=chapter.chapter_slug,
                number=chapter.number,
                definition=definition,
                assets=assets,
                activity=activity,
                relationship_profile=parse_relationship_profile(
                    profile_payload["revision"],
                    profile_payload,
                    canonical_hash(profile_payload),
                ),
                prompt_bundle=prompt_bundle,
                contract=contract,
                required_predecessors=tuple(
                    UUID(value) for value in chapter_payload["requiredPredecessorUids"]
                ),
                background_assets=background_assets,
            ),
            generation=GenerationProfile(
                version_id=ref.generation_profile_version_id,
                revision=generation.revision,
                prompt_frame=prompt_frame,
                model_configs=model_configs,
            ),
            journey_chapters=journey_chapters,
        )
    except ContentReleaseInvalid:
        raise
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as exc:
        raise ContentReleaseInvalid("published aggregate payload is invalid") from exc


def _journey_chapters(
    release: CompiledRelease, character_uid: UUID, *, locale: str | None = None
) -> tuple[ChapterCatalogItem, ...]:
    # membership이 그 언어의 revision을 고른다. 이 캐릭터에 chapter membership가
    # 전혀 없는 합성 릴리스는 필터 없이 그대로 지나간다.
    character_memberships = tuple(
        item
        for item in release.memberships
        if isinstance(item, CompiledReleaseChapter) and item.character_uid == character_uid
    )
    revisions = {
        item.chapter_uid: item.chapter_revision
        for item in character_memberships
        if locale is None or item.locale == locale
    }
    candidates = tuple(item for item in release.chapters if item.character_uid == character_uid)
    if locale is not None and character_memberships:
        # membership이 실재하는데 그 언어 membership가 없는 챕터는 조용히 메우지
        # 않는다 — 옛 fallback(`revisions.get(uid, item.revision) == item.revision`)
        # 은 맵에 없는 항목에 항상 참이라 기본 언어 제목/revision이 그대로 다른
        # 언어 여정으로 새었다. 발행 경로는 완전성 게이트가 막지만, 게이트를 건너뛴
        # 컴파일이나 손으로 만든 dataclass는 여기서 실패한다.
        missing = sorted(
            {item.chapter_uid for item in candidates if item.chapter_uid not in revisions}
        )
        if missing:
            raise ContentReleaseInvalid(
                f"compiled chapter {missing[0]} has no {locale} membership "
                f"for character {character_uid}"
            )
        available = {(item.chapter_uid, item.revision) for item in candidates}
        unresolved = sorted(set(revisions.items()) - available)
        if unresolved:
            raise ContentReleaseInvalid(
                f"compiled chapter {unresolved[0][0]} selects missing revision "
                f"{unresolved[0][1]} for locale {locale}"
            )
    return tuple(
        ChapterCatalogItem(
            chapter_uid=item.chapter_uid,
            chapter_slug=item.chapter_slug,
            source_chapter_revision=item.source_chapter_revision,
            number=item.number,
            title=item.title,
            goal=item.goal,
            turn_limit=item.turn_limit,
            entry_stage=item.entry_stage,
            kernel_ready=item.kernel_ready,
            mode=_chapter_mode(item.payload),
            backgrounds=_chapter_backgrounds(item.payload),
        )
        for item in sorted(
            (
                item
                for item in candidates
                if revisions.get(item.chapter_uid, item.revision) == item.revision
            ),
            key=lambda item: (item.number, item.chapter_uid),
        )
    )


def _chapter_mode(payload: Mapping[str, Any]) -> str:
    return payload["chapterDefinition"]["runtime"].get("mode", "CHAPTER")


def _chapter_backgrounds(payload: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(sorted(payload["chapterDefinition"]["scene"].get("backgrounds", {})))


__all__ = ["CompiledContentRepository"]
