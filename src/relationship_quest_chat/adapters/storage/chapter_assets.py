"""저장소 adapter가 재수화 때 챕터 자산을 해석하는 규칙(§9.3).

pin이 권위다: run 행의 `content_revisions["chapter_asset"]`이 있으면 그 revision을
해석한다. 0002 이전 행에는 pointer 폴백을 하지 않는다. 콘텐츠 source가 아예
주입되지 않은 구성(평가·테스트, v1 pin)에서는 `resolve_run_chapter_runtime`이
`adapters/content/chapter_files.load_chapter_assets`로 git `data/chapters`를 읽는다 —
serde는 파일을 열지 않고 항상 해석된 `assets`를 받는다.

`content_definitions` 행은 불변이라 `(kind, revision)` 단위로 프로세스 캐시된다(§8.3).
그래서 `load_run`/`list_runs`/`send_message`마다 호출돼도 pin이 있는 경로는 추가
질의를 만들지 않는다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.module_registry import chapter_module
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.content.resolvers import (
    resolve_chapter_assets,
    resolve_model_config,
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.content.run_pins import validate_run_pin_contract
from relationship_quest_chat.domain.relationship.models import RelationshipState
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource

CHAPTER_ASSET_PIN_KEY = "chapter_asset"


@dataclass(frozen=True, slots=True)
class RunChapterRuntime:
    contract: ChapterContract
    initial_state: RelationshipState
    assets: ChapterPromptAssets


def resolve_run_chapter_assets(
    source: ContentDefinitionSource | None,
    *,
    chapter_key: str,
    content_revisions: Mapping[str, str],
) -> ChapterPromptAssets | None:
    if source is None:
        return None
    revision = content_revisions.get(CHAPTER_ASSET_PIN_KEY)
    if revision:
        return resolve_chapter_assets(source, revision)
    return None


def resolve_run_chapter_runtime(
    source: ContentDefinitionSource | None,
    *,
    chapter_uid: UUID,
    chapter_key: str | None,
    content_revisions: Mapping[str, str],
    content_pin_version: int = 1,
    content_release_id: str | None = None,
    generation_pins: Mapping[str, Mapping[str, object]] | None = None,
) -> RunChapterRuntime:
    """Resolve a run's pinned v2 contract, with a v1 code-registry fallback."""

    if not isinstance(chapter_uid, UUID):
        raise TypeError("chapter_uid must be UUID")
    if chapter_key is not None and (not isinstance(chapter_key, str) or not chapter_key.strip()):
        raise TypeError("chapter_key must be a non-empty string when provided")
    generation_pins = generation_pins or {}
    validate_run_pin_contract(
        content_pin_version=content_pin_version,
        content_release_id=content_release_id,
        content_revisions=content_revisions,
        generation_pins=generation_pins,
    )
    if content_pin_version == 2 and source is None:
        raise ValueError("v2 run content cannot be resolved without a content source")

    quest_revision = content_revisions.get("quest")
    chapter_revision = content_revisions.get("chapter_definition")
    if source is not None and quest_revision and chapter_revision:
        quest = resolve_quest(source, quest_revision)
        resolved = resolve_quest_chapter(source, quest, chapter_uid)
        if resolved.binding.chapter_revision != chapter_revision:
            raise ValueError("run chapter_definition pin differs from its quest binding")
        if chapter_key is not None and resolved.definition.chapter_key != chapter_key:
            raise ValueError("run authored chapter key differs from pinned definition")
        expected = {
            "quest": quest.quest_revision,
            "persona": quest.persona_revision,
            "relationship_profile": resolved.binding.profile_revision,
            **resolved.content_revisions,
        }
        for slot, revision in expected.items():
            pinned = content_revisions.get(slot)
            if pinned != revision and (content_pin_version == 2 or pinned is not None):
                raise ValueError(f"run {slot} pin differs from its content closure")
        if content_pin_version == 2:
            for slot in (
                "dialogue_model_config",
                "assessor_model_config",
                "final_model_config",
            ):
                resolve_model_config(source, content_revisions[slot])
        return RunChapterRuntime(
            contract=resolved.contract,
            initial_state=resolved.definition.initial_state,
            assets=resolved.assets,
        )
    if content_pin_version == 2:
        raise ValueError("v2 run does not pin a resolvable quest and chapter definition")
    if chapter_key is None:
        raise ValueError("v1 run content requires an authored chapter key")
    assets = resolve_run_chapter_assets(
        source, chapter_key=chapter_key, content_revisions=content_revisions
    )
    if assets is None:
        assets = load_chapter_assets(chapter_key)
    module = chapter_module(chapter_key)
    return RunChapterRuntime(
        contract=module.contract_factory(assets=assets),
        initial_state=module.initial_state,
        assets=assets,
    )


__all__ = [
    "CHAPTER_ASSET_PIN_KEY",
    "RunChapterRuntime",
    "resolve_run_chapter_assets",
    "resolve_run_chapter_runtime",
]
