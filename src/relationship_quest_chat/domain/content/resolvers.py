"""포트 위에 얹는 타입별 얇은 registry (설계 §8.2).

파일이든 DB든 **같은 파싱 함수**를 쓴다 — 그래야 legacy persona 필드 집합 판별과
"파일명 == revision" 검사가 양쪽에서 동일하게 동작한다(§8.1). 이 모듈은 IO를 하지 않고
`ContentDefinitionSource`에만 의존한다.
"""

from __future__ import annotations

from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    parse_chapter_assets,
)
from relationship_quest_chat.domain.model_config import WriterModelConfig, parse_model_config
from relationship_quest_chat.domain.prompting.modular_models import (
    PERSONA_SCHEMA_VERSION_V5,
    PersonaSpecV5,
)
from relationship_quest_chat.domain.prompting.registry import parse_persona
from relationship_quest_chat.domain.prompting.relationship_profiles import (
    ChapterRelationshipProfileSpec,
    parse_relationship_profile,
)
from relationship_quest_chat.domain.quest.models import QuestSpec, parse_quest
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)


def resolve_persona_v5(source: ContentDefinitionSource, revision: str) -> PersonaSpecV5:
    """quest가 pin할 수 있는 persona는 r5뿐이다(§6.2-3) — legacy flat은 여기서 막는다."""

    payload, digest = source.raw("persona", revision)
    persona = parse_persona(revision, payload, digest)
    if not isinstance(persona, PersonaSpecV5):
        raise ContentSourceError(
            f"persona revision is not {PERSONA_SCHEMA_VERSION_V5}: {revision}"
        )
    return persona


def resolve_relationship_profile(
    source: ContentDefinitionSource, revision: str
) -> ChapterRelationshipProfileSpec:
    payload, digest = source.raw("relationship_profile", revision)
    return parse_relationship_profile(revision, payload, digest)


def resolve_chapter_assets(
    source: ContentDefinitionSource, revision: str
) -> ChapterPromptAssets:
    payload, digest = source.raw("chapter_asset", revision)
    return parse_chapter_assets(revision, payload, digest)


def resolve_model_config(source: ContentDefinitionSource, revision: str) -> WriterModelConfig:
    payload, digest = source.raw("model_config", revision)
    return parse_model_config(revision, payload, digest)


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
    "chapter_assets_for_chapter",
    "list_quests",
    "quest_for_character",
    "resolve_chapter_assets",
    "resolve_model_config",
    "resolve_persona_v5",
    "resolve_quest",
    "resolve_relationship_profile",
]
