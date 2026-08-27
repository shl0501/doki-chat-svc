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


def quest_spec(character_id: str) -> QuestSpec:
    """활성 캐릭터는 pointer로, 내려간 donor 캐릭터는 아카이브 revision으로 해석한다."""

    archived = ARCHIVED_QUEST_REVISIONS.get(character_id)
    if archived is not None:
        return resolve_quest(_SOURCE, archived)
    return quest_for_character(_SOURCE, character_id)


def chapter_content(character_id: str, chapter_id: str) -> ResolvedChapterContent:
    return resolve_quest_chapter(_SOURCE, quest_spec(character_id), chapter_id)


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
