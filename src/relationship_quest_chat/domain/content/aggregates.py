from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from relationship_quest_chat.domain.activity.models import ActivityDefinition
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.definitions import ChapterDefinition
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.model_config import WriterModelConfig
from relationship_quest_chat.domain.prompting.bundles import SplitPromptBundle
from relationship_quest_chat.domain.prompting.frame import PromptFrame
from relationship_quest_chat.domain.prompting.models import (
    DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION,
    DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
    DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION,
)
from relationship_quest_chat.domain.prompting.modular_models import R5Persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
)

#: 콘텐츠 변형 축(content locale). 소문자 2~3자 + 선택적 하위 태그(ko·en·pt-BR) —
#: migration 0025의 문법 check와 같다. 새 언어는 이 튜플 확장 하나로 들어오고
#: DB migration은 필요 없다. 발행 여부 판정은 플래그가 아니라 콘텐츠 존재로 한다.
SUPPORTED_CONTENT_LOCALES: tuple[str, ...] = ("ko", "en", "ja", "hi", "es", "yue")
DEFAULT_CONTENT_LOCALE = "ko"

#: locale 토큰 문법. 발행 가능 여부(SUPPORTED_CONTENT_LOCALES)와는 별개의 검사로,
#: pointer manifest 같은 저작 입력이 토큰 모양을 지켰는지만 본다. 끝을 \Z로 닫는다 —
#: $는 끝의 개행을 허용해 migration 0025의 Postgres check보다 느슨해진다.
LOCALE_TOKEN_PATTERN = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?\Z")


def canonical_json(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_hash(value: object) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def aggregate_revision(sources: Collection[tuple[str, str]]) -> str:
    material = {"sources": sorted([list(item) for item in sources])}
    return canonical_hash(material)


@dataclass(frozen=True, slots=True)
class GenerationModelConfigSelection:
    dialogue_revision: str
    assessor_revision: str
    final_revision: str
    user_final_revision: str
    #: 선택 role이다. 없으면(None) by_role이 이전 4-tuple을 그대로 돌려 구
    # sources·revision·hash가 보존된다.
    reply_suggester_revision: str | None = None

    def __post_init__(self) -> None:
        if any(
            not value.strip()
            for value in (
                self.dialogue_revision,
                self.assessor_revision,
                self.final_revision,
                self.user_final_revision,
            )
        ):
            raise ValueError("generation model config revisions must be non-empty")
        if self.reply_suggester_revision is not None and not self.reply_suggester_revision.strip():
            raise ValueError("generation model config revisions must be non-empty")

    @classmethod
    def application_policy(cls) -> GenerationModelConfigSelection:
        return cls(
            dialogue_revision=DEFAULT_DIALOGUE_MODEL_CONFIG_VERSION,
            assessor_revision=DEFAULT_ASSESSOR_MODEL_CONFIG_VERSION,
            final_revision=DEFAULT_FINAL_DIALOGUE_MODEL_CONFIG_VERSION,
            user_final_revision=DEFAULT_USER_FINAL_MODEL_CONFIG_VERSION,
        )

    @classmethod
    def defaults(cls) -> GenerationModelConfigSelection:
        """Compatibility name for callers that materialize the application policy."""

        return cls.application_policy()

    def by_role(self) -> tuple[tuple[str, str], ...]:
        roles = [
            ("dialogue", self.dialogue_revision),
            ("assessor", self.assessor_revision),
            ("final", self.final_revision),
            ("user_final", self.user_final_revision),
        ]
        if self.reply_suggester_revision is not None:
            roles.append(("reply_suggester", self.reply_suggester_revision))
        return tuple(roles)


@dataclass(frozen=True, slots=True)
class CompiledCharacterVersion:
    character_uid: UUID
    revision: str
    character_slug: str | None
    name: str
    tagline: str
    display_order: int
    persona: dict[str, Any]
    sources: tuple[tuple[str, str], ...]
    payload_hash: str


@dataclass(frozen=True, slots=True)
class CompiledChapterVersion:
    chapter_uid: UUID
    character_uid: UUID
    revision: str
    source_chapter_revision: str
    chapter_slug: str | None
    number: int
    title: str
    goal: str
    turn_limit: int | None
    entry_stage: str
    kernel_ready: bool
    required_predecessors: tuple[UUID, ...]
    payload: dict[str, Any]
    sources: tuple[tuple[str, str], ...]
    payload_hash: str


@dataclass(frozen=True, slots=True)
class CompiledGenerationProfileVersion:
    revision: str
    payload: dict[str, Any]
    sources: tuple[tuple[str, str], ...]
    payload_hash: str


@dataclass(frozen=True, slots=True)
class CompiledReleaseCharacter:
    character_uid: UUID
    character_revision: str
    display_order: int
    locale: str = DEFAULT_CONTENT_LOCALE

    def material(self) -> list[object]:
        # locale은 일부러 빠져 있다(migration 0026). 캐릭터 membership에 언어가 생기기
        # 전에 발행된 ko 릴리스와 manifest_hash가 같아야 서빙 wire 고정이 유지된다 —
        # 언어는 manifest_material의 정렬 키로만 쓰고 지문 재료는 그대로 둔다.
        return ["character", str(self.character_uid), self.character_revision, self.display_order]


@dataclass(frozen=True, slots=True)
class CompiledReleaseChapter:
    character_uid: UUID
    chapter_uid: UUID
    chapter_revision: str
    generation_profile_revision: str
    number: int
    locale: str = DEFAULT_CONTENT_LOCALE

    def material(self) -> list[object]:
        return [
            "chapter",
            str(self.character_uid),
            str(self.chapter_uid),
            self.chapter_revision,
            self.generation_profile_revision,
            self.number,
            self.locale,
        ]


CompiledMembership = CompiledReleaseCharacter | CompiledReleaseChapter


@dataclass(frozen=True, slots=True)
class CompiledRelease:
    characters: tuple[CompiledCharacterVersion, ...]
    chapters: tuple[CompiledChapterVersion, ...]
    generation_profiles: tuple[CompiledGenerationProfileVersion, ...]
    memberships: tuple[CompiledMembership, ...]
    manifest_hash: str

    def character(
        self, character_uid: UUID, *, locale: str = DEFAULT_CONTENT_LOCALE
    ) -> CompiledCharacterVersion:
        """locale membership가 고른 revision의 캐릭터 버전.

        요청 locale의 membership가 캐릭터 aggregate의 revision을 고른다 — 다른 언어
        membership로는 절대 fallback하지 않고, 그 언어 membership가 없으면 KeyError다.
        membership가 전혀 없는 합성 릴리스는 같은 uid 버전이 하나일 때만(모호하지 않을
        때만) 그대로 준다.
        """
        membership = next(
            (
                item
                for item in self.memberships
                if isinstance(item, CompiledReleaseCharacter)
                and item.character_uid == character_uid
                and item.locale == locale
            ),
            None,
        )
        if membership is not None:
            for candidate in self.characters:
                if (
                    candidate.character_uid == character_uid
                    and candidate.revision == membership.character_revision
                ):
                    return candidate
            raise KeyError(character_uid)
        if not self.memberships:
            matches = [
                candidate
                for candidate in self.characters
                if candidate.character_uid == character_uid
            ]
            if len(matches) == 1:
                return matches[0]
        raise KeyError(character_uid)

    def chapter(
        self, chapter_uid: UUID, *, locale: str = DEFAULT_CONTENT_LOCALE
    ) -> CompiledChapterVersion:
        """locale membership가 고른 revision의 챕터 버전 — `character`와 같은 규칙."""
        membership = next(
            (
                item
                for item in self.memberships
                if isinstance(item, CompiledReleaseChapter)
                and item.chapter_uid == chapter_uid
                and item.locale == locale
            ),
            None,
        )
        if membership is not None:
            for candidate in self.chapters:
                if (
                    candidate.chapter_uid == chapter_uid
                    and candidate.revision == membership.chapter_revision
                ):
                    return candidate
            raise KeyError(chapter_uid)
        if not self.memberships:
            matches = [
                candidate for candidate in self.chapters if candidate.chapter_uid == chapter_uid
            ]
            if len(matches) == 1:
                return matches[0]
        raise KeyError(chapter_uid)

    def locales_by_character(self) -> dict[UUID, tuple[str, ...]]:
        """캐릭터마다 이 릴리스가 나르는 locale 정렬 집합.

        출처는 캐릭터 membership이다(migration 0026) — persona가 캐릭터 버전 payload에
        실리므로 캐릭터가 그 언어를 나르는지가 곧 그 언어로 run을 열 수 있는지다.
        카탈로그의 `availableLocales`와 완전성 게이트가 같은 출처를 보게 한다(설계 §4.2-4).
        """

        collected: dict[UUID, set[str]] = {}
        for item in self.memberships:
            if isinstance(item, CompiledReleaseCharacter):
                collected.setdefault(item.character_uid, set()).add(item.locale)
        return {uid: tuple(sorted(locales)) for uid, locales in collected.items()}

    def manifest_material(self) -> dict[str, object]:
        aggregates: list[list[object]] = []
        aggregates.extend(
            ["character", str(item.character_uid), item.revision, item.payload_hash]
            for item in self.characters
        )
        aggregates.extend(
            ["chapter", str(item.chapter_uid), item.revision, item.payload_hash]
            for item in self.chapters
        )
        aggregates.extend(
            ["generation_profile", item.revision, item.revision, item.payload_hash]
            for item in self.generation_profiles
        )
        return {
            "aggregates": sorted(aggregates),
            # locale은 동점 처리에만 쓴다 — 같은 material을 내는 두 언어 membership의
            # 순서를 고정하되, 재료 자체는 locale 축 이전과 같게 남긴다.
            "memberships": [
                item.material()
                for item in sorted(
                    self.memberships, key=lambda item: (item.material(), item.locale)
                )
            ],
        }


@dataclass(frozen=True, slots=True)
class AggregateVersionRef:
    release_id: str
    character_version_id: int
    chapter_version_id: int
    generation_profile_version_id: int


@dataclass(frozen=True, slots=True)
class CharacterContent:
    version_id: int
    character_uid: UUID
    revision: str
    character_slug: str | None
    name: str
    tagline: str
    display_order: int
    persona: R5Persona


@dataclass(frozen=True, slots=True)
class ChapterContent:
    version_id: int
    chapter_uid: UUID
    revision: str
    source_chapter_revision: str
    chapter_slug: str | None
    number: int
    definition: ChapterDefinition
    assets: ChapterPromptAssets
    activity: ActivityDefinition | None
    relationship_profile: ChapterRelationshipProfileSpec
    prompt_bundle: SplitPromptBundle
    contract: ChapterContract
    required_predecessors: tuple[UUID, ...]
    #: FREE_CHAT only. 배경 키 → 그 배경의 장소 자산. CHAPTER 모드는 빈 맵이다.
    background_assets: Mapping[str, ChapterPromptAssets] = field(default_factory=dict)

    def assets_for(self, background: str | None) -> ChapterPromptAssets:
        """선택된 배경의 자산 — 배경이 없으면 정의가 pin한 기본 자산이다."""

        if background is None:
            return self.assets
        try:
            return self.background_assets[background]
        except KeyError as exc:
            raise ValueError(f"unsupported background: {background}") from exc


@dataclass(frozen=True, slots=True)
class GenerationProfile:
    version_id: int
    revision: str
    prompt_frame: PromptFrame
    model_configs: Mapping[str, WriterModelConfig]


@dataclass(frozen=True, slots=True)
class ChapterCatalogItem:
    chapter_uid: UUID
    chapter_slug: str | None
    source_chapter_revision: str
    number: int
    title: str
    goal: str
    turn_limit: int | None
    entry_stage: str
    kernel_ready: bool
    mode: str = "CHAPTER"
    backgrounds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RunContentBundle:
    ref: AggregateVersionRef
    character: CharacterContent
    chapter: ChapterContent
    generation: GenerationProfile
    journey_chapters: tuple[ChapterCatalogItem, ...]


__all__ = [
    "AggregateVersionRef",
    "ChapterCatalogItem",
    "ChapterContent",
    "CharacterContent",
    "CompiledChapterVersion",
    "CompiledCharacterVersion",
    "CompiledGenerationProfileVersion",
    "CompiledRelease",
    "CompiledReleaseChapter",
    "CompiledReleaseCharacter",
    "DEFAULT_CONTENT_LOCALE",
    "GenerationModelConfigSelection",
    "GenerationProfile",
    "LOCALE_TOKEN_PATTERN",
    "RunContentBundle",
    "SUPPORTED_CONTENT_LOCALES",
    "aggregate_revision",
    "canonical_hash",
    "canonical_json",
]
