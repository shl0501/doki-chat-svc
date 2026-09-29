"""포트 위에 얹는 타입별 얇은 registry (설계 §8.2).

파일이든 DB든 **같은 파싱 함수**를 쓴다 — 그래야 legacy persona 필드 집합 판별과
"파일명 == revision" 검사가 양쪽에서 동일하게 동작한다(§8.1). 이 모듈은 IO를 하지 않고
`ContentDefinitionSource`에만 의존한다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from relationship_quest_chat.domain.activity.models import (
    ActivityDefinition,
    parse_activity_definition,
)
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.definitions import (
    ChapterDefinition,
    parse_chapter_definition,
)
from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    parse_chapter_assets,
)
from relationship_quest_chat.domain.content.aggregates import DEFAULT_CONTENT_LOCALE
from relationship_quest_chat.domain.model_config import WriterModelConfig, parse_model_config
from relationship_quest_chat.domain.prompting.bundles import (
    SplitPromptBundle,
    parse_split_prompt_bundle,
)
from relationship_quest_chat.domain.prompting.frame import PromptFrame, parse_prompt_frame
from relationship_quest_chat.domain.prompting.modular_models import (
    PERSONA_SCHEMA_VERSION_V5,
    PERSONA_SCHEMA_VERSION_V6,
    R5_PERSONA_TYPES,
    R5Persona,
)
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import (
    QUEST_SCHEMA_VERSION_V4,
    QuestChapterBinding,
    QuestSpec,
    parse_quest,
)
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)


def resolve_persona_v5(source: ContentDefinitionSource, revision: str) -> R5Persona:
    """quest가 pin할 수 있는 persona는 r5뿐이다(§6.2-3) — legacy flat은 여기서 막는다."""

    payload, digest = source.raw("persona", revision)
    persona = parse_persona(revision, payload, digest)
    if not isinstance(persona, R5_PERSONA_TYPES):
        raise ContentSourceError(
            f"persona revision is not {PERSONA_SCHEMA_VERSION_V5} or "
            f"{PERSONA_SCHEMA_VERSION_V6}: {revision}"
        )
    return persona


def resolve_relationship_profile(
    source: ContentDefinitionSource, revision: str
) -> ChapterRelationshipProfileSpec:
    payload, digest = source.raw("relationship_profile", revision)
    return parse_relationship_profile(revision, payload, digest)


def resolve_chapter_assets(source: ContentDefinitionSource, revision: str) -> ChapterPromptAssets:
    payload, digest = source.raw("chapter_asset", revision)
    return parse_chapter_assets(revision, payload, digest)


def resolve_model_config(source: ContentDefinitionSource, revision: str) -> WriterModelConfig:
    payload, digest = source.raw("model_config", revision)
    return parse_model_config(revision, payload, digest)


def resolve_activity(source: ContentDefinitionSource, revision: str) -> ActivityDefinition:
    payload, digest = source.raw("activity", revision)
    return parse_activity_definition(revision, payload, digest)


def resolve_chapter_definition(source: ContentDefinitionSource, revision: str) -> ChapterDefinition:
    payload, digest = source.raw("chapter_definition", revision)
    return parse_chapter_definition(revision, payload, digest)


def resolve_split_prompt_bundle(
    source: ContentDefinitionSource, revision: str
) -> SplitPromptBundle:
    payload, digest = source.raw("split_prompt_bundle", revision)
    return parse_split_prompt_bundle(revision, payload, digest)


def resolve_prompt_frame(source: ContentDefinitionSource, revision: str) -> PromptFrame:
    payload, digest = source.raw("prompt_frame", revision)
    return parse_prompt_frame(revision, payload, digest)


@dataclass(frozen=True, slots=True)
class ResolvedChapterContent:
    """The immutable content closure selected by one quest-v2 chapter binding."""

    binding: QuestChapterBinding
    definition: ChapterDefinition
    assets: ChapterPromptAssets
    activity: ActivityDefinition | None
    prompt_bundle: SplitPromptBundle
    prompt_frame: PromptFrame
    contract: ChapterContract
    #: FREE_CHAT only. 배경 키 → 그 배경의 장소 자산. CHAPTER 모드는 빈 맵이다.
    background_assets: Mapping[str, ChapterPromptAssets] = field(default_factory=dict)

    @property
    def content_revisions(self) -> dict[str, str]:
        revisions = {
            "chapter_definition": self.definition.chapter_revision,
            "chapter_asset": self.definition.scene.chapter_asset_revision,
            "split_prompt_bundle": self.prompt_bundle.revision,
        }
        if self.prompt_bundle.frame_revision is not None:
            revisions["prompt_frame"] = self.prompt_frame.revision
        terminal = self.definition.terminal
        gate = self.definition.gate
        for slot, revision in (
            ("scene_activity", self.definition.scene.activity_revision),
            ("terminal_activity", terminal.activity_revision if terminal is not None else None),
            (
                "prerequisite_activity",
                gate.prerequisite_activity_revision if gate is not None else None,
            ),
        ):
            if revision is not None:
                revisions[slot] = revision
        return revisions


def resolve_quest_chapter(
    source: ContentDefinitionSource, quest: QuestSpec, chapter_uid: UUID
) -> ResolvedChapterContent:
    """Resolve a v4 UID binding without consulting any mutable pointer."""

    binding = quest.binding_for(chapter_uid)
    if binding.chapter_revision is None:
        raise ContentSourceError(f"quest {quest.quest_revision} does not pin a chapter definition")
    definition = resolve_chapter_definition(source, binding.chapter_revision)
    assets = resolve_chapter_assets(source, definition.scene.chapter_asset_revision)
    if assets.chapter_key != definition.chapter_key:
        raise ContentSourceError(
            f"chapter asset {definition.scene.chapter_asset_revision} targets "
            f"{assets.chapter_key}, expected {definition.chapter_key}"
        )
    background_assets = {
        key: resolve_chapter_assets(source, revision)
        for key, revision in definition.scene.backgrounds
    }
    for key, background in background_assets.items():
        if background.chapter_key != definition.chapter_key:
            raise ContentSourceError(
                f"chapter background {key} targets {background.chapter_key}, "
                f"expected {definition.chapter_key}"
            )
    prompt_bundle = resolve_split_prompt_bundle(source, definition.split_prompt_bundle_revision)
    prompt_frame = resolve_prompt_frame(source, prompt_bundle.effective_frame_revision)
    activity_revision = definition.scene.activity_revision or (
        definition.terminal.activity_revision if definition.terminal is not None else None
    )
    activity = (
        resolve_activity(source, activity_revision) if activity_revision is not None else None
    )
    # 다음 챕터는 정산이 있는(= turn_limit을 가진) 챕터뿐이다 — 뒤따르는 FREE_CHAT
    # 챕터는 ch3 정산 응답의 next_chapter_id를 바꾸지 않는다(설계 §2.10-2).
    next_chapter_id = None
    for index, candidate in enumerate(quest.chapters):
        if candidate.chapter_uid != chapter_uid:
            continue
        # 바로 다음 하나만 보지 않고 게이트 없는 챕터를 **건너뛰며** 앞으로 스캔한다 —
        # `compiled_repository._materialize_compiled`와 `chapter_close._next_chapter_uid`가
        # 쓰는 것과 같은 규칙이다. 통화가 중간에 끼면 "다음 관문 없음"으로 답하던 것이
        # 세 곳의 답을 갈라놓았다.
        for later in quest.chapters[index + 1 :]:
            next_definition = resolve_chapter_definition(source, later.chapter_revision or "")
            if next_definition.turn_limit is not None:
                next_chapter_id = next_definition.chapter_key
                break
        break
    contract = definition.to_contract(
        starting_relationship_canon=assets.relationship_canon,
        next_chapter_id=next_chapter_id,
    )
    return ResolvedChapterContent(
        binding=binding,
        definition=definition,
        assets=assets,
        activity=activity,
        prompt_bundle=prompt_bundle,
        prompt_frame=prompt_frame,
        contract=contract,
        background_assets=background_assets,
    )


def resolve_quest(source: ContentDefinitionSource, revision: str) -> QuestSpec:
    payload, digest = source.raw("quest", revision)
    return parse_quest(revision, payload, digest)


def quest_for_character_uid(source: ContentDefinitionSource, character_uid: UUID) -> QuestSpec:
    revision = source.pointer("quest", str(character_uid))
    quest = resolve_quest(source, revision)
    if quest.schema_version != QUEST_SCHEMA_VERSION_V4:
        raise ContentSourceError("active quest must use character-quest-v4")
    if quest.character_uid != character_uid:
        raise ContentSourceError("quest pointer key and characterUid differ")
    return quest


def list_quests(
    source: ContentDefinitionSource, *, locale: str = DEFAULT_CONTENT_LOCALE
) -> tuple[QuestSpec, ...]:
    """한 locale의 활성 quest를 카탈로그 순서로 — `display.order` 오름차순, 동률은 UID 순."""

    quests = []
    for pointer_key, revision in source.list_pointers("quest", locale=locale):
        quest = resolve_quest(source, revision)
        if quest.schema_version != QUEST_SCHEMA_VERSION_V4:
            raise ContentSourceError("active quest must use character-quest-v4")
        if pointer_key != str(quest.character_uid):
            raise ContentSourceError("quest pointer key and characterUid differ")
        quests.append(quest)
    return tuple(sorted(quests, key=_catalog_sort_key))


def _catalog_sort_key(quest: QuestSpec) -> tuple[int, int, str]:
    return (
        quest.display_order is None,
        quest.display_order if quest.display_order is not None else 0,
        str(quest.character_uid),
    )


__all__ = [
    "ResolvedChapterContent",
    "list_quests",
    "quest_for_character_uid",
    "resolve_chapter_assets",
    "resolve_chapter_definition",
    "resolve_activity",
    "resolve_model_config",
    "resolve_persona_v5",
    "resolve_prompt_frame",
    "resolve_quest",
    "resolve_relationship_profile",
    "resolve_quest_chapter",
    "resolve_split_prompt_bundle",
]
