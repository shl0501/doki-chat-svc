"""포트 위에 얹는 타입별 얇은 registry (설계 §8.2).

파일이든 DB든 **같은 파싱 함수**를 쓴다 — 그래야 legacy persona 필드 집합 판별과
"파일명 == revision" 검사가 양쪽에서 동일하게 동작한다(§8.1). 이 모듈은 IO를 하지 않고
`ContentDefinitionSource`에만 의존한다.
"""

from __future__ import annotations

from dataclasses import dataclass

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
from relationship_quest_chat.domain.model_config import WriterModelConfig, parse_model_config
from relationship_quest_chat.domain.prompting.bundles import (
    SplitPromptBundle,
    parse_split_prompt_bundle,
)
from relationship_quest_chat.domain.prompting.frame import PromptFrame, parse_prompt_frame
from relationship_quest_chat.domain.prompting.modular_models import (
    PERSONA_SCHEMA_VERSION_V5,
    PersonaSpecV5,
)
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import (
    QuestChapterBinding,
    QuestSpec,
    parse_quest,
)
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)


def resolve_persona_v5(source: ContentDefinitionSource, revision: str) -> PersonaSpecV5:
    """quest가 pin할 수 있는 persona는 r5뿐이다(§6.2-3) — legacy flat은 여기서 막는다."""

    payload, digest = source.raw("persona", revision)
    persona = parse_persona(revision, payload, digest)
    if not isinstance(persona, PersonaSpecV5):
        raise ContentSourceError(f"persona revision is not {PERSONA_SCHEMA_VERSION_V5}: {revision}")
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

    @property
    def content_revisions(self) -> dict[str, str]:
        revisions = {
            "chapter_definition": self.definition.chapter_revision,
            "chapter_asset": self.definition.scene.chapter_asset_revision,
            "split_prompt_bundle": self.prompt_bundle.revision,
        }
        if self.prompt_bundle.frame_revision is not None:
            revisions["prompt_frame"] = self.prompt_frame.revision
        for slot, revision in (
            ("scene_activity", self.definition.scene.activity_revision),
            ("terminal_activity", self.definition.terminal.activity_revision),
            (
                "prerequisite_activity",
                self.definition.gate.prerequisite_activity_revision,
            ),
        ):
            if revision is not None:
                revisions[slot] = revision
        return revisions


def resolve_quest_chapter(
    source: ContentDefinitionSource, quest: QuestSpec, chapter_id: str
) -> ResolvedChapterContent:
    """Resolve a quest-v2 binding without consulting any mutable pointer."""

    binding = quest.binding_for(chapter_id)
    if binding.chapter_revision is None:
        raise ContentSourceError(f"quest {quest.quest_revision} does not pin a chapter definition")
    definition = resolve_chapter_definition(source, binding.chapter_revision)
    if definition.chapter_id != binding.chapter_id:
        raise ContentSourceError(
            f"chapter definition {definition.chapter_revision} targets "
            f"{definition.chapter_id}, expected {binding.chapter_id}"
        )
    assets = resolve_chapter_assets(source, definition.scene.chapter_asset_revision)
    if assets.chapter_id != binding.chapter_id:
        raise ContentSourceError(
            f"chapter asset {definition.scene.chapter_asset_revision} targets "
            f"{assets.chapter_id}, expected {binding.chapter_id}"
        )
    prompt_bundle = resolve_split_prompt_bundle(source, definition.split_prompt_bundle_revision)
    prompt_frame = resolve_prompt_frame(source, prompt_bundle.effective_frame_revision)
    activity_revision = definition.scene.activity_revision or definition.terminal.activity_revision
    activity = (
        resolve_activity(source, activity_revision) if activity_revision is not None else None
    )
    next_chapter_id = None
    for index, candidate in enumerate(quest.chapters):
        if candidate.chapter_id == chapter_id:
            if index + 1 < len(quest.chapters):
                next_chapter_id = quest.chapters[index + 1].chapter_id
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
    )


def resolve_quest(source: ContentDefinitionSource, revision: str) -> QuestSpec:
    payload, digest = source.raw("quest", revision)
    return parse_quest(revision, payload, digest)


def quest_for_character(source: ContentDefinitionSource, character_id: str) -> QuestSpec:
    return resolve_quest(source, source.pointer("quest", character_id))


def chapter_assets_for_chapter(
    source: ContentDefinitionSource, chapter_id: str
) -> tuple[ChapterPromptAssets, str]:
    """`(assets, revision)` — revision은 run의 `content_revisions`에 pin된다(§9.3)."""

    revision = source.pointer("chapter_asset", chapter_id)
    return resolve_chapter_assets(source, revision), revision


def list_quests(source: ContentDefinitionSource) -> tuple[QuestSpec, ...]:
    """카탈로그 정렬 순서 — `display.order` 오름차순, 없으면 `characterId` 사전순(§10.1)."""

    quests = [resolve_quest(source, revision) for _, revision in source.list_pointers("quest")]
    return tuple(sorted(quests, key=_catalog_sort_key))


def _catalog_sort_key(quest: QuestSpec) -> tuple[int, int, str]:
    if quest.display_order is None:
        return (1, 0, quest.character_id)
    return (0, quest.display_order, quest.character_id)


__all__ = [
    "ResolvedChapterContent",
    "chapter_assets_for_chapter",
    "list_quests",
    "quest_for_character",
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
