"""Assemble the application services over in-memory storage and a scripted pipeline."""

from __future__ import annotations

from relationship_quest_chat.adapters.content.compiled_repository import (
    CompiledContentRepository,
)
from relationship_quest_chat.adapters.storage.in_memory import (
    InMemoryChapterRunRepository,
)
from relationship_quest_chat.application.assembly import assemble_application
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SafetyPolicy,
)
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from relationship_quest_chat.domain.turn_output import (
    TtsDispatchMode,
)
from tests.support.paths import REPO_ROOT
from tests.support.scripted_pipeline import (
    ScriptedPipeline,
    ScriptedPipelineFactory,
)


def application_services(
    pipeline: ScriptedPipeline | None = None,
    *,
    safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
    tts=None,
    tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
):
    content_repository = CompiledContentRepository(
        AggregateCompiler(REPO_ROOT / "data").compile(
            load_data_tree(REPO_ROOT / "data"), GenerationModelConfigSelection.defaults()
        )
    )
    repository = InMemoryChapterRunRepository()
    return assemble_application(
        pipeline_factory=ScriptedPipelineFactory(pipeline or ScriptedPipeline()),
        content_repository=content_repository,
        repository=repository,
        tts=tts,
        tts_dispatch_mode=tts_dispatch_mode,
        safety_policy=safety_policy,
    )
