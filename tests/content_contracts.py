"""Test helper: load ChapterContract from git data/ via FileContentSource.

Prefer this over first_meeting_contract() / first_date_contract() when a test
needs the published chapter definition (turn_limit, gates) rather than the
legacy in-code builder. Production paths resolve the same way through
quest_for_character + resolve_quest_chapter.
"""

from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.domain.chapter.contract import ChapterContract
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.content.resolvers import (
    ResolvedChapterContent,
    quest_for_character,
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.split import SplitPromptCompiler, compiler_for_bundle
from relationship_quest_chat.domain.quest.models import QuestSpec

DATA = Path(__file__).resolve().parents[1] / "data"
_SOURCE = FileContentSource(DATA)

# PDF 정본 5인 승격 뒤 활성 pointer에서 내려간 donor 캐릭터. 열린 run이 exact pin으로
# 참조하므로 이 revision들은 그대로 읽혀야 하고, 레거시 런타임 테스트는 활성 카탈로그가
# 아니라 이 고정 revision을 검증 대상으로 삼는다(설계 §3.2·§8-5).
ARCHIVED_QUEST_REVISIONS = {
    "han-seoyun": "han-seoyun-quest-v10",
    "wang-dagyeong": "wang-dagyeong-quest-v11",
    "moon-haewon": "moon-haewon-quest-v3",
}

# PDF 정본 5인 중 런타임 테스트의 대표 활성 캐릭터. 새 run을 여는 generic 테스트는
# 내려간 donor pointer를 되살리는 대신 이 활성 캐릭터와 그 exact chapterId를 쓴다.
ACTIVE_CHARACTER_ID = "lee-seoyeon"
ACTIVE_CH1 = "LEE_SEOYEON_FIRST_MEETING_CAFE"
ACTIVE_CH2 = "LEE_SEOYEON_FIRST_DATE_EXHIBITION"
ACTIVE_CH3 = "LEE_SEOYEON_SOME_DATE_YAJANG"
ACTIVE_CHAPTER_IDS = (ACTIVE_CH1, ACTIVE_CH2, ACTIVE_CH3)

# 두 번째 활성 캐릭터 — "다른 캐릭터" 격리/필터를 보는 테스트용.
OTHER_ACTIVE_CHARACTER_ID = "lee-haeun"
OTHER_ACTIVE_CH1 = "LEE_HAEUN_REUNION_CAFE"
OTHER_ACTIVE_CH2 = "LEE_HAEUN_DATE_BOOKSTORE"

ACTIVE_CHARACTER_IDS = (
    "lee-seoyeon",
    "lee-haeun",
    "han-somin",
    "park-sera",
    "seo-jian",
)


def quest_spec(character_id: str) -> QuestSpec:
    """활성 캐릭터는 pointer로, 내려간 donor 캐릭터는 아카이브 revision으로 해석한다."""

    return quest_spec_from(_SOURCE, character_id)


def quest_spec_from(source, character_id: str) -> QuestSpec:
    """quest_spec와 같은 규칙을 임의의 content source에 적용한다.

    PostgreSQL content source로도 도는 계약 스위트가 파일 트리 전용 헬퍼에 묶이지
    않게 하기 위한 형태다. 내려간 donor는 언제나 exact archived revision으로 간다.
    """

    archived = ARCHIVED_QUEST_REVISIONS.get(character_id)
    if archived is not None:
        return resolve_quest(source, archived)
    return quest_for_character(source, character_id)


def chapter_content(character_id: str, chapter_id: str) -> ResolvedChapterContent:
    return resolve_quest_chapter(_SOURCE, quest_spec(character_id), chapter_id)


class ArchivedDonorContentSource:
    """실 `data/`를 그대로 서빙하되 내려간 donor의 quest만 아카이브 revision으로 답한다.

    승격 뒤에도 donor 팩의 **저작된 런타임 의미**(챕터 배열, meeting context, 카탈로그
    표시 문자열)를 그대로 고정해야 하는 테스트가 있다. 그 테스트들은 새 run을 열어야
    하므로 exact revision을 store에 직접 넣을 수 없다 — 대신 이 테스트 전용 overlay가
    그 한 pointer만 아카이브 revision으로 돌려준다.

    `data/`의 pointer manifest는 손대지 않는다. `list_pointers("quest")`도 공개 활성
    카탈로그(5인) 그대로다 — 즉 이 overlay는 donor를 다시 활성화하지 않으며,
    카탈로그 멤버십 테스트에 영향을 주지 않는다.
    """

    def __init__(self, character_id: str) -> None:
        archived = ARCHIVED_QUEST_REVISIONS.get(character_id)
        if archived is None:
            raise AssertionError(f"not an archived donor: {character_id}")
        self._character_id = character_id
        self._revision = archived
        self._inner = _SOURCE

    def raw(self, kind: str, revision: str):
        return self._inner.raw(kind, revision)

    def pointer(self, kind: str, key: str) -> str:
        if kind == "quest" and key == self._character_id:
            return self._revision
        return self._inner.pointer(kind, key)

    def list_pointers(self, kind: str):
        return self._inner.list_pointers(kind)


def chapter_contract(character_id: str, chapter_id: str) -> ChapterContract:
    return chapter_content(character_id, chapter_id).contract


def chapter_assets(character_id: str, chapter_id: str) -> ChapterPromptAssets:
    return chapter_content(character_id, chapter_id).assets


def split_compiler(
    character_id: str = "han-seoyun",
    chapter_id: str = "FIRST_MEETING_CAFE",
    **kwargs,
) -> SplitPromptCompiler:
    content = chapter_content(character_id, chapter_id)
    return compiler_for_bundle(
        kwargs.pop("bundle", content.prompt_bundle),
        kwargs.pop("frame", content.prompt_frame),
        chapter_definition=kwargs.pop("chapter_definition", content.definition),
        **kwargs,
    )


def start_kwargs(
    character_id: str = "han-seoyun",
    chapter_id: str = "FIRST_MEETING_CAFE",
    **kwargs,
) -> dict:
    content = chapter_content(character_id, chapter_id)
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    return kwargs


def pipeline_kwargs(
    character_id: str = "han-seoyun",
    chapter_id: str = "FIRST_MEETING_CAFE",
    **kwargs,
) -> dict:
    content = chapter_content(character_id, chapter_id)
    kwargs.setdefault("contract", content.contract)
    kwargs.setdefault("assets", content.assets)
    if "prompt_compiler" not in kwargs:
        kwargs["prompt_compiler"] = split_compiler(character_id, chapter_id)
    return kwargs


def model_pipeline(**kwargs) -> ChapterModelPipeline:
    contract = kwargs.get("contract")
    chapter_id = contract.chapter_id if contract is not None else "FIRST_MEETING_CAFE"
    character_id = (
        "wang-dagyeong" if str(chapter_id).startswith("WANG_") else "han-seoyun"
    )
    return ChapterModelPipeline(**pipeline_kwargs(character_id, chapter_id, **kwargs))


def published_prompt_versions(
    character_id: str = "han-seoyun",
    chapter_id: str = "FIRST_MEETING_CAFE",
) -> dict[str, str]:
    """Prompt versions stamped by the published split_prompt_bundle."""

    bundle = chapter_content(character_id, chapter_id).prompt_bundle
    return {
        "DIALOGUE": bundle.dialogue.prompt_version,
        "ASSESSOR": bundle.assessment.prompt_version,
        "FINAL_DIALOGUE": bundle.final_dialogue.prompt_version,
    }


def published_model_config_versions(
    chapter_id: str, *, character_id: str = "han-seoyun"
) -> dict[str, str]:
    """Model configs stamped by the published split_prompt_bundle."""

    bundle = chapter_content(character_id, chapter_id).prompt_bundle
    return {
        "DIALOGUE": bundle.dialogue.model_config_revision,
        "ASSESSOR": bundle.assessment.model_config_revision,
        "FINAL_DIALOGUE": bundle.final_dialogue.model_config_revision,
    }
