from __future__ import annotations

from dataclasses import dataclass

from relationship_quest_chat.application.catalog import CatalogService
from relationship_quest_chat.application.chapter_close import ChapterClose
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.journey import JourneyService
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.run_handle import AppContext, RunHandle
from relationship_quest_chat.application.run_query import RunQuery
from relationship_quest_chat.application.run_support import (
    ASSESSMENT_MODE_ENQUEUE,
    ASSESSMENT_MODE_INLINE,
    DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
)
from relationship_quest_chat.application.safety import (
    DEFAULT_SAFETY_POLICY,
    SafetyPolicy,
)
from relationship_quest_chat.application.turn_intake import TurnIntake
from relationship_quest_chat.domain.turn_output import TtsDispatchMode
from relationship_quest_chat.ports.chapter_run_repository import ChapterRunRepository
from relationship_quest_chat.ports.content_repository import ContentRepository
from relationship_quest_chat.ports.turn_output import TtsClient


@dataclass(frozen=True, slots=True)
class ApplicationServices:
    ctx: AppContext
    handle: RunHandle
    catalog: CatalogService
    journey: JourneyService
    query: RunQuery
    turns: TurnIntake
    close: ChapterClose


def assemble_application(
    *,
    pipeline_factory: PipelineFactory,
    content_repository: ContentRepository,
    repository: ChapterRunRepository,
    assessment_mode: str = ASSESSMENT_MODE_INLINE,
    final_barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    include_debug: bool = True,
    tts: TtsClient | None = None,
    tts_dispatch_mode: TtsDispatchMode = TtsDispatchMode.SENTENCE,
    safety_policy: SafetyPolicy = DEFAULT_SAFETY_POLICY,
    generated_session_opening_enabled: bool = False,
) -> ApplicationServices:
    if assessment_mode not in {ASSESSMENT_MODE_INLINE, ASSESSMENT_MODE_ENQUEUE}:
        raise ValueError(f"unknown assessment mode: {assessment_mode}")
    ctx = AppContext(
        repository=repository,
        pipeline_factory=pipeline_factory,
        content_repository=content_repository,
        runtime=ChapterRuntime(),
        runs={},
        pending_assessments={},
        assessment_mode=assessment_mode,
        final_barrier_timeout_seconds=final_barrier_timeout_seconds,
        include_debug=include_debug,
        generated_session_opening_enabled=generated_session_opening_enabled,
    )
    handle = RunHandle(ctx)
    query = RunQuery(handle)
    close = ChapterClose(
        handle,
        query,
        tts=tts,
        tts_dispatch_mode=tts_dispatch_mode,
        safety_policy=safety_policy,
    )
    turns = TurnIntake(handle, query, settlement=close, safety_policy=safety_policy)
    close.set_recovery(turns)
    return ApplicationServices(
        ctx=ctx,
        handle=handle,
        catalog=CatalogService(content_repository),
        journey=JourneyService(handle, query),
        query=query,
        turns=turns,
        close=close,
    )
