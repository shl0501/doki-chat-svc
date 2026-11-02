from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from relationship_quest_chat.application.assessment_input import (
    lineage_archive_of,
    lineage_archives_for,
)
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import RunNotFound, RuntimeUseCaseError
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.pipeline_cache import LruCache
from relationship_quest_chat.application.run_support import (
    DEFAULT_LOCAL_USER_ID,
    RunRecord,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.content.aggregates import (
    RunContentBundle,
)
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
    final_barrier_timeout_seconds: float
    include_debug: bool
    # GET /v1/runs/{id}에 `assessment.blocked`를 싣는다(RQC_RUN_ASSESSMENT_BLOCKED_ENABLED).
    assessment_blocked_enabled: bool = False
    assessment_retry_budget_seconds: float = 300.0
    pipelines: LruCache[tuple[Any, ...], ChapterModelPipeline] = field(default_factory=LruCache)


class RunHandle:
    """Build request-owned projections from durable runs and immutable content."""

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
    def _final_barrier_timeout_seconds(self) -> float:
        return self._ctx.final_barrier_timeout_seconds

    @property
    def _include_debug(self) -> bool:
        return self._ctx.include_debug

    @property
    def _assessment_blocked_enabled(self) -> bool:
        return self._ctx.assessment_blocked_enabled

    @property
    def _assessment_retry_budget_seconds(self) -> float:
        return self._ctx.assessment_retry_budget_seconds

    @property
    def _pipelines(self) -> LruCache[tuple[Any, ...], ChapterModelPipeline]:
        return self._ctx.pipelines

    def current_content(
        self,
        character_uid: UUID,
        chapter_uid: UUID,
        *,
        release_id: str | None = None,
        locale: str,
    ) -> RunContentBundle:
        """캐릭터·챕터의 현재 사본. 언어는 호출자가 고른다 — 기본값이 있으면 언어 축을 넣을 때
        빠뜨린 호출처가 조용히 ko 를 받는다(2026-10-22 일반 턴 pin 불일치가 그 예)."""
        return self._content_repository.run_content(
            character_uid=character_uid,
            chapter_uid=chapter_uid,
            release_id=release_id,
            locale=locale,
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
            return None
        return self.sync(persisted)

    def persisted_record(
        self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> RunRecord | None:
        """Compatibility name: every record is freshly loaded and request-owned."""
        return self.record(run_id, user_id=user_id)

    def require_persisted(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> RunRecord:
        rec = self.persisted_record(run_id, user_id=user_id)
        if rec is None:
            raise RunNotFound(run_id)
        return rec

    def sync(self, persisted: PersistedRun) -> RunRecord:
        """Project this read without retaining it or mutating another request's record."""
        return self.rehydrate(persisted)

    def rehydrate(self, persisted: PersistedRun) -> RunRecord:
        content = persisted.content
        if (
            content.character.character_uid != persisted.character_uid
            or content.chapter.chapter_uid != persisted.chapter_uid
            or content.chapter.contract.chapter_key != persisted.snapshot.contract.chapter_key
        ):
            raise RuntimeUseCaseError("persisted run content differs from the run identity")
        try:
            prior_archives = lineage_archives_for(self._repository, persisted)
        except UnknownRun as exc:
            raise RuntimeUseCaseError("carryover run not found") from exc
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
            voice_id=persisted.voice_id,
            user_display_name=persisted.user_display_name,
            locale=persisted.locale,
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
        return {
            persisted.run_id: self.sync(persisted)
            for persisted in self._repository.list_runs(
                user_id=user_id, character_uid=character_uid
            )
        }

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
