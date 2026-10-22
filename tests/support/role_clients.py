"""Role client assembly helpers over the compiled content repository."""

from __future__ import annotations

from dataclasses import replace

from relationship_quest_chat.adapters.content.compiled_repository import CompiledContentRepository
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.domain.content.resolvers import resolve_model_config
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID, PARK_SERA_VIDEO_CALL_UID
from tests.support.paths import REPO_ROOT


def file_source() -> FileContentSource:
    return FileContentSource(REPO_ROOT / "data")


def run_content(*, character_uid, chapter_uid):
    compiled = AggregateCompiler(REPO_ROOT / "data").compile(
        load_data_tree(REPO_ROOT / "data"), GenerationModelConfigSelection.defaults()
    )
    return CompiledContentRepository(compiled).run_content(
        character_uid=character_uid,
        chapter_uid=chapter_uid,
        locale="ko",
    )


def free_chat_content():
    """The published park-sera video call — a bundle with no assessment/final contract."""

    return run_content(
        character_uid=PARK_SERA_CHARACTER_UID,
        chapter_uid=PARK_SERA_VIDEO_CALL_UID,
    )


def matching_generation(content):
    source = file_source()
    bundle = content.chapter.prompt_bundle
    configs = {
        "dialogue": resolve_model_config(source, bundle.dialogue.model_config_revision),
        "user_final": content.generation.model_configs["user_final"],
    }
    # 계약이 없는 역할은 프로필에도 대조할 pin이 없다(자유 통화).
    if bundle.assessment is not None:
        configs["assessor"] = resolve_model_config(
            source, bundle.assessment.model_config_revision
        )
    if bundle.final_dialogue is not None:
        configs["final"] = resolve_model_config(
            source, bundle.final_dialogue.model_config_revision
        )
    return replace(content.generation, model_configs=configs)
