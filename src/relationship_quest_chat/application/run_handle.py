from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from relationship_quest_chat.application.assessment_input import lineage_archive_of
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import RunNotFound, RuntimeUseCaseError
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.pipeline_cache import LruCache
from relationship_quest_chat.application.run_support import (
    DEFAULT_LOCAL_USER_ID,
    RunRecord,
    axes,
    lineage_chain,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.aggregates import RunContentBundle
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRunRepository,
    PersistedRun,
    UnknownRun,
)
from relationship_quest_chat.ports.content_repository import ContentRepository


@dataclass
class AppContext:
    repository: ChapterRunRepository
    pipeline_factory: PipelineFactory
    content_repository: ContentRepository
    runtime: ChapterRuntime
    runs: dict[str, RunRecord]
    final_barrier_timeout_seconds: float
    include_debug: bool
    pipelines: LruCache[tuple[Any, ...], ChapterModelPipeline] = field(
        default_factory=LruCache
    )


class RunHandle:
    """Load and rehydrate runs exclusively from immutable typed content bundles."""

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx

    @property
    def _repository(self) -> ChapterRunRepository:
        return self._ctx.repository

    @property
    def _pipeline_factory(self) -> PipelineFactory:
        return self._ctx.pipeline_factory

    @property
    def _content_repository(self) -> ContentRepository:
        return self._ctx.content_repository

    @property
    def _runtime(self) -> ChapterRuntime:
        return self._ctx.runtime

    @property
    def _runs(self) -> dict[str, RunRecord]:
        return self._ctx.runs

    @property
    def _final_barrier_timeout_seconds(self) -> float:
        return self._ctx.final_barrier_timeout_seconds

    @property
    def _include_debug(self) -> bool:
        return self._ctx.include_debug

    @property
    def _pipelines(self) -> LruCache[tuple[Any, ...], ChapterModelPipeline]:
        return self._ctx.pipelines

    def current_content(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        release_id: str | None = None,
    ) -> RunContentBundle:
        return self._content_repository.run_content(
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            release_id=release_id,
        )

    def require(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> RunRecord:
        rec = self.record(run_id, user_id=user_id)
        if rec is None:
            raise RunNotFound(run_id)
        return rec

    def record(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> RunRecord | None:
        try:
            persisted = self._repository.load_run(run_id, user_id=user_id)
        except UnknownRun:
            cached = self._runs.get(run_id)
            return cached if cached is not None and cached.user_id == user_id else None
        return self.sync(persisted)

    def persisted_record(
        self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> RunRecord | None:
        """Rehydrate a request-owned record without reading or updating the run cache."""
        try:
            persisted = self._repository.load_run(run_id, user_id=user_id)
        except UnknownRun:
            return None
        return self.rehydrate(persisted)

    def require_persisted(
        self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> RunRecord:
        rec = self.persisted_record(run_id, user_id=user_id)
        if rec is None:
            raise RunNotFound(run_id)
        return rec

    def sync(self, persisted: PersistedRun) -> RunRecord:
        rec = self._runs.get(persisted.run_id)
        if rec is None:
            rec = self.rehydrate(persisted)
            self._runs[persisted.run_id] = rec
            return rec
        rec.snapshot = persisted.snapshot
        rec.state_version = persisted.state_version
        if rec.pass_archive is None:
            rec.pass_archive = lineage_archive_of(
                persisted.snapshot, chapter_uid=rec.chapter_uid
            )
        return rec

    def rehydrate(self, persisted: PersistedRun) -> RunRecord:
        content = persisted.content
        if (
            content.character.character_uid != persisted.character_uid
            or content.chapter.chapter_uid != persisted.chapter_uid
            or content.chapter.contract.chapter_key != persisted.snapshot.contract.chapter_key
        ):
            raise RuntimeUseCaseError("persisted run content differs from the run identity")
        prior_archives: tuple[ChapterDialogueArchive, ...] = ()
        if persisted.carryover_from_run_id is not None:
            predecessor = self.record(
                persisted.carryover_from_run_id, user_id=persisted.user_id
            )
            if predecessor is None:
                raise RuntimeUseCaseError("carryover run not found")
            prior_archives = lineage_chain(predecessor)
        chapter = content.chapter
        return RunRecord(
            run_id=persisted.run_id,
            user_id=persisted.user_id,
            character_uid=persisted.character_uid,
            chapter_uid=persisted.chapter_uid,
            chapter_key=chapter.definition.chapter_key,
            snapshot=persisted.snapshot,
            pipeline=self.pipeline_for(
                content=content,
                background=persisted.background,
            ),
            persona=content.character.persona,
            meeting_context=(
                MeetingContext(persisted.meeting_context)
                if persisted.meeting_context is not None
                else None
            ),
            voice_set=persisted.voice_set,
            user_display_name=persisted.user_display_name,
            prev_axes=axes(persisted.snapshot.state),
            prior_archives=prior_archives,
            pass_archive=lineage_archive_of(
                persisted.snapshot,
                chapter_uid=persisted.chapter_uid,
            ),
            carryover_from_run_id=persisted.carryover_from_run_id,
            state_version=persisted.state_version,
            content=content,
            chapter_content=chapter,
            character_display_name=content.character.name,
            character_slug=content.character.character_slug,
            chapter_slug=chapter.chapter_slug,
        )

    def records_for(
        self, character_uid: UUID, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> dict[str, RunRecord]:
        for persisted in self._repository.list_runs(
            user_id=user_id, character_uid=character_uid
        ):
            self.sync(persisted)
        return {run_id: rec for run_id, rec in self._runs.items() if rec.user_id == user_id}

    def pipeline_for(
        self,
        *,
        content: RunContentBundle,
        background: str | None = None,
    ) -> ChapterModelPipeline:
        key = (
            content.ref.character_version_id,
            content.ref.chapter_version_id,
            content.ref.generation_profile_version_id,
            # 배경이 자산을 고르므로 같은 챕터라도 배경이 다르면 다른 파이프라인이다.
            background,
        )
        pipeline = self._pipelines.get(key)
        if pipeline is None:
            pipeline = self._pipeline_factory.make(
                content=content,
                background=background,
            )
            self._pipelines[key] = pipeline
        return pipeline
