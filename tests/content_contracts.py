"""Test helper: load ChapterContract from git data/ via FileContentSource.

Prefer this over first_meeting_contract() / first_date_contract() when a test
needs the published chapter definition (turn_limit, gates) rather than the
legacy in-code builder. Production paths resolve the same way through
UID pointer lookup + resolve_quest_chapter.
"""

from pathlib import Path
from uuid import UUID

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.content.resolvers import (
    ResolvedChapterContent,
    quest_for_character_uid,
    resolve_activity,
    resolve_chapter_assets,
    resolve_chapter_definition,
    resolve_prompt_frame,
    resolve_quest,
    resolve_quest_chapter,
    resolve_split_prompt_bundle,
)
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler, compiler_for_bundle
from relationship_quest_chat.domain.quest.models import QuestSpec

DATA = Path(__file__).resolve().parents[1] / "data"
_SOURCE = FileContentSource(DATA)

# PDF 정본 5인 승격 뒤 활성 pointer에서 내려간 donor 캐릭터. 열린 run이 exact pin으로
# 참조하므로 이 revision들은 그대로 읽혀야 하고, 레거시 런타임 테스트는 활성 카탈로그가
# 아니라 이 고정 revision을 검증 대상으로 삼는다(설계 §3.2·§8-5).
ARCHIVED_HAN_QUEST_REVISION = "han-seoyun-quest-v10"
ARCHIVED_WANG_QUEST_REVISION = "wang-dagyeong-quest-v11"
ARCHIVED_MOON_QUEST_REVISION = "moon-haewon-quest-v3"
ARCHIVED_QUEST_REVISIONS = (
    ARCHIVED_HAN_QUEST_REVISION,
    ARCHIVED_WANG_QUEST_REVISION,
    ARCHIVED_MOON_QUEST_REVISION,
)

# PDF 정본 5인 중 런타임 테스트의 대표 활성 캐릭터. UID가 테스트 정체성이고 기존 문자열은
# 후속 lane이 분리할 캐릭터 slug와 authored chapter key다.
ACTIVE_CHARACTER_ID = "lee-seoyeon"
ACTIVE_CH1 = "LEE_SEOYEON_FIRST_MEETING_CAFE"
ACTIVE_CH2 = "LEE_SEOYEON_FIRST_DATE_EXHIBITION"
ACTIVE_CH3 = "LEE_SEOYEON_SOME_DATE_YAJANG"
ACTIVE_CHAPTER_IDS = (ACTIVE_CH1, ACTIVE_CH2, ACTIVE_CH3)
ACTIVE_CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
ACTIVE_CH1_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")
ACTIVE_CH2_UID = UUID("4b0be885-922a-406c-9f66-31a048155c93")
ACTIVE_CH3_UID = UUID("d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5")
ACTIVE_CHAPTER_UIDS = (ACTIVE_CH1_UID, ACTIVE_CH2_UID, ACTIVE_CH3_UID)

# 두 번째 활성 캐릭터 — "다른 캐릭터" 격리/필터를 보는 테스트용.
OTHER_ACTIVE_CHARACTER_ID = "lee-haeun"
OTHER_ACTIVE_CH1 = "LEE_HAEUN_REUNION_CAFE"
OTHER_ACTIVE_CH2 = "LEE_HAEUN_DATE_BOOKSTORE"
OTHER_ACTIVE_CHARACTER_UID = UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a")
OTHER_ACTIVE_CH1_UID = UUID("4a0d2292-c644-42ad-852f-97a892854fdd")
OTHER_ACTIVE_CH2_UID = UUID("6eb9ae63-edb9-474f-98ce-53157c52098c")

ACTIVE_CHARACTER_UIDS = (
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"),
    UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"),
    UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"),
)


def quest_spec(character_uid: UUID) -> QuestSpec:
    return quest_spec_from(_SOURCE, character_uid)


def quest_spec_from(source, character_uid: UUID) -> QuestSpec:
    return quest_for_character_uid(source, character_uid)


def archived_quest_spec(quest_revision: str) -> QuestSpec:
    """Load an archived donor from its immutable revision, never a pointer."""

    return resolve_quest(_SOURCE, quest_revision)


def chapter_content(character_uid: UUID, chapter_uid: UUID) -> ResolvedChapterContent:
    quest = quest_spec(character_uid)
    return resolve_quest_chapter(_SOURCE, quest, chapter_uid)


def archived_chapter_content(quest_revision: str, chapter_key: str) -> ResolvedChapterContent:
    """Resolve one archived donor binding from exact revisions and immutable chapter key."""

    quest = archived_quest_spec(quest_revision)
    selected_index = None
    selected_binding = None
    for binding in quest.chapters:
        if binding.chapter_revision is None:
            continue
        definition = resolve_chapter_definition(_SOURCE, binding.chapter_revision)
        if definition.chapter_key == chapter_key:
            selected_index = quest.chapters.index(binding)
            selected_binding = binding
            break
    if selected_binding is None or selected_index is None:
        raise LookupError(f"chapter key is not in quest: {quest.quest_revision}/{chapter_key}")
    if selected_binding.chapter_revision is None:
        raise LookupError(f"chapter revision is missing: {quest.quest_revision}/{chapter_key}")

    definition = resolve_chapter_definition(_SOURCE, selected_binding.chapter_revision)
    assets = resolve_chapter_assets(_SOURCE, definition.scene.chapter_asset_revision)
    prompt_bundle = resolve_split_prompt_bundle(_SOURCE, definition.split_prompt_bundle_revision)
    prompt_frame = resolve_prompt_frame(_SOURCE, prompt_bundle.effective_frame_revision)
    activity_revision = definition.scene.activity_revision or definition.terminal.activity_revision
    activity = (
        resolve_activity(_SOURCE, activity_revision) if activity_revision is not None else None
    )
    next_chapter_key = None
    if selected_index + 1 < len(quest.chapters):
        next_revision = quest.chapters[selected_index + 1].chapter_revision
        if next_revision is not None:
            next_chapter_key = resolve_chapter_definition(_SOURCE, next_revision).chapter_key
    return ResolvedChapterContent(
        binding=selected_binding,
        definition=definition,
        assets=assets,
        activity=activity,
        prompt_bundle=prompt_bundle,
        prompt_frame=prompt_frame,
        contract=definition.to_contract(
            starting_relationship_canon=assets.relationship_canon,
            next_chapter_id=next_chapter_key,
        ),
    )


def archived_predecessor_keys(quest_revision: str, chapter_key: str) -> tuple[str, ...]:
    """Return authored predecessor keys from one exact archived quest revision."""

    quest = archived_quest_spec(quest_revision)
    keys: list[str] = []
    for binding in quest.chapters:
        if binding.chapter_revision is None:
            continue
        key = resolve_chapter_definition(_SOURCE, binding.chapter_revision).chapter_key
        if key == chapter_key:
            return tuple(keys)
        keys.append(key)
    raise LookupError(f"chapter key is not in quest: {quest_revision}/{chapter_key}")


def chapter_contract(
    quest_revision: str = ARCHIVED_HAN_QUEST_REVISION,
    chapter_key: str = "FIRST_MEETING_CAFE",
) -> ChapterContract:
    return archived_chapter_content(quest_revision, chapter_key).contract


def chapter_assets(
    quest_revision: str = ARCHIVED_HAN_QUEST_REVISION,
    chapter_key: str = "FIRST_MEETING_CAFE",
) -> ChapterPromptAssets:
    return archived_chapter_content(quest_revision, chapter_key).assets


def split_compiler(
    quest_revision: str = ARCHIVED_HAN_QUEST_REVISION,
    chapter_key: str = "FIRST_MEETING_CAFE",
    **kwargs,
) -> SplitPromptCompiler:
    content = archived_chapter_content(quest_revision, chapter_key)
    return compiler_for_bundle(
        kwargs.pop("bundle", content.prompt_bundle),
        kwargs.pop("frame", content.prompt_frame),
        chapter_definition=kwargs.pop("chapter_definition", content.definition),
        **kwargs,
    )


def start_kwargs(
    quest_revision: str = ARCHIVED_HAN_QUEST_REVISION,
    chapter_key: str = "FIRST_MEETING_CAFE",
    **kwargs,
) -> dict:
    content = archived_chapter_content(quest_revision, chapter_key)
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    return kwargs


def pipeline_kwargs(
    quest_revision: str = ARCHIVED_HAN_QUEST_REVISION,
    chapter_key: str = "FIRST_MEETING_CAFE",
    **kwargs,
) -> dict:
    content = archived_chapter_content(quest_revision, chapter_key)
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    if "prompt_compiler" not in kwargs:
        kwargs["prompt_compiler"] = split_compiler(quest_revision, chapter_key)
    return kwargs


def model_pipeline(**kwargs) -> ChapterModelPipeline:
    contract = kwargs.get("contract")
    chapter_key = contract.chapter_key if contract is not None else "FIRST_MEETING_CAFE"
    quest_revision = (
        ARCHIVED_WANG_QUEST_REVISION
        if str(chapter_key).startswith("WANG_")
        else ARCHIVED_HAN_QUEST_REVISION
    )
    return ChapterModelPipeline(**pipeline_kwargs(quest_revision, chapter_key, **kwargs))


def published_prompt_versions(
    quest_revision: str = ARCHIVED_HAN_QUEST_REVISION,
    chapter_key: str = "FIRST_MEETING_CAFE",
) -> dict[str, str]:
    """Prompt versions stamped by the published split_prompt_bundle."""

    bundle = archived_chapter_content(quest_revision, chapter_key).prompt_bundle
    return {
        "DIALOGUE": bundle.dialogue.prompt_version,
        "ASSESSOR": bundle.assessment.prompt_version,
        "FINAL_DIALOGUE": bundle.final_dialogue.prompt_version,
    }


def published_model_config_versions(
    chapter_key: str, *, quest_revision: str = ARCHIVED_HAN_QUEST_REVISION
) -> dict[str, str]:
    """Model configs stamped by the published split_prompt_bundle."""

    bundle = archived_chapter_content(quest_revision, chapter_key).prompt_bundle
    return {
        "DIALOGUE": bundle.dialogue.model_config_revision,
        "ASSESSOR": bundle.assessment.model_config_revision,
        "FINAL_DIALOGUE": bundle.final_dialogue.model_config_revision,
    }
