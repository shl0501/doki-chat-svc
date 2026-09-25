"""Test helper: resolve authored content (contracts, assets, compilers) from git `data/`.

Tests take a `ChapterContract` from the published chapter definition here instead of
building one in code. Production paths resolve the same way through UID pointer
lookup + resolve_quest_chapter.
"""

from uuid import UUID

from relationship_quest_chat.adapters.content.file_source import FileContentSource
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
from tests.support.active_content import active_chapter_revisions
from tests.support.free_chat_ids import (
    PARK_SERA_CH1_UID,
    PARK_SERA_CH2_UID,
    PARK_SERA_CH3_UID,
    PARK_SERA_CHARACTER_UID,
)
from tests.support.paths import DATA_DIR

DATA = DATA_DIR
_SOURCE = FileContentSource(DATA)

# PDF 정본 5인 승격 뒤 활성 pointer에서 내려간 donor 캐릭터. 열린 run이 exact pin으로
# 참조하므로 이 revision들은 그대로 읽혀야 하고, 레거시 런타임 테스트는 활성 카탈로그가
# 아니라 이 고정 revision을 검증 대상으로 삼는다(설계 §3.2·§8-5).
ARCHIVED_HAN_QUEST_REVISION = "han-seoyun-quest-v10"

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
OTHER_ACTIVE_CH3_UID = UUID("d6d0bf24-001e-4b74-9990-a1307f684c57")

# 나머지 활성 캐릭터 — 카탈로그 전체를 순회하는 테스트가 쓴다. 박세라는 `free_chat_ids`.
HAN_SOMIN_CHARACTER_UID = UUID("b505a441-2f48-4616-9c87-d6a16589d7b5")
HAN_SOMIN_CH1_UID = UUID("495aea8d-fd46-474b-a1b3-62d718020e03")
HAN_SOMIN_CH2_UID = UUID("e9558ae6-4120-4e5c-a683-9d578d428cf6")
HAN_SOMIN_CH3_UID = UUID("75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1")
SEO_JIAN_CHARACTER_UID = UUID("d52fae6c-e439-4b47-beb7-8c00485be58f")
SEO_JIAN_CH1_UID = UUID("d999f04d-58ec-47d5-863f-551d92f977b2")
SEO_JIAN_CH2_UID = UUID("a680cd90-ccf9-4e4e-9001-be0b2a9c95b3")
SEO_JIAN_CH3_UID = UUID("290a798c-aa11-4d8b-815f-a69594e25f01")

ACTIVE_CHARACTER_UIDS = (
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CHARACTER_UID,
    PARK_SERA_CHARACTER_UID,
    SEO_JIAN_CHARACTER_UID,
)
ACTIVE_CHARACTER_UID_STRINGS = frozenset(str(uid) for uid in ACTIVE_CHARACTER_UIDS)

# 게이트 챕터(통화 제외)만 — 캐릭터 순서는 ACTIVE_CHARACTER_UIDS 와 같다.
GATED_CHAPTER_UIDS_BY_CHARACTER: dict[UUID, tuple[UUID, ...]] = {
    ACTIVE_CHARACTER_UID: ACTIVE_CHAPTER_UIDS,
    OTHER_ACTIVE_CHARACTER_UID: (OTHER_ACTIVE_CH1_UID, OTHER_ACTIVE_CH2_UID, OTHER_ACTIVE_CH3_UID),
    HAN_SOMIN_CHARACTER_UID: (HAN_SOMIN_CH1_UID, HAN_SOMIN_CH2_UID, HAN_SOMIN_CH3_UID),
    PARK_SERA_CHARACTER_UID: (PARK_SERA_CH1_UID, PARK_SERA_CH2_UID, PARK_SERA_CH3_UID),
    SEO_JIAN_CHARACTER_UID: (SEO_JIAN_CH1_UID, SEO_JIAN_CH2_UID, SEO_JIAN_CH3_UID),
}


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


def active_chapter_count() -> int:
    """Chapters bound by every ACTIVE quest (video calls included), from the pointer manifest."""

    return sum(len(active_chapter_revisions(uid)) for uid in ACTIVE_CHARACTER_UIDS)


def active_persona_revision(character_uid: UUID = ACTIVE_CHARACTER_UID, locale: str = "ko") -> str:
    """The persona revision the ACTIVE quest for this character and locale pins right now."""

    import json

    manifest = json.loads((DATA / "pointers" / "content-pointers-v2.json").read_text("utf-8"))
    quest_revision = next(
        pointer["revision"]
        for pointer in manifest["pointers"]
        if pointer["kind"] == "quest"
        and pointer["state"] == "ACTIVE"
        and pointer["key"] == str(character_uid)
        and pointer.get("locale", "ko") == locale
    )
    quest = json.loads((DATA / "quests" / f"{quest_revision}.json").read_text("utf-8"))
    return quest["personaRevision"]


def active_frame_revision(
    character_uid: UUID = ACTIVE_CHARACTER_UID, chapter_uid: UUID = ACTIVE_CH1_UID
) -> str:
    """The prompt frame the given served chapter pins right now."""

    return chapter_content(character_uid, chapter_uid).prompt_bundle.effective_frame_revision
