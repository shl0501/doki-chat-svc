from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any

from relationship_quest_chat.application.assessment_input import pass_archive_of
from relationship_quest_chat.application.chapter_generation import ChapterModelPipeline
from relationship_quest_chat.application.chapter_runtime import ChapterRuntime
from relationship_quest_chat.application.errors import (
    BadRequest,
    CharacterNotFound,
    RunNotFound,
    RuntimeUseCaseError,
)
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.run_support import (
    DEFAULT_LOCAL_USER_ID,
    PendingAssessment,
    RunRecord,
    archive_digest,
    axes,
    lineage_chain,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.template_assets import ChapterPromptAssets
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.resolvers import (
    ResolvedChapterContent,
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.quest.models import (
    QuestChapterBinding,
    QuestSpec,
    QuestSpecError,
)
from relationship_quest_chat.ports.chapter_run_repository import (
    ChapterRunRepository,
    PersistedRun,
    UnknownRun,
)
from relationship_quest_chat.ports.content_registry import (
    ContentDefinitionSource,
    ContentSourceError,
)


@dataclass
class AppContext:
    repository: ChapterRunRepository
    pipeline_factory: PipelineFactory
    content_source: ContentDefinitionSource
    runtime: ChapterRuntime
    runs: dict[str, RunRecord]
    pending_assessments: dict[str, PendingAssessment]
    assessment_mode: str
    final_barrier_timeout_seconds: float
    include_debug: bool
    generated_session_opening_enabled: bool
    pipelines: dict[tuple[Any, ...], ChapterModelPipeline] = field(default_factory=dict)


class RunHandle:
    """Load, rehydrate, quest, and pipeline cache for one process-local store."""

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx

    @property
    def _repository(self) -> ChapterRunRepository:
        return self._ctx.repository

    @property
    def _pipeline_factory(self) -> PipelineFactory:
        return self._ctx.pipeline_factory

    @property
    def _content_source(self) -> ContentDefinitionSource:
        return self._ctx.content_source

    @property
    def _runtime(self) -> ChapterRuntime:
        return self._ctx.runtime

    @property
    def _runs(self) -> dict[str, RunRecord]:
        return self._ctx.runs

    @property
    def _pending_assessments(self) -> dict[str, PendingAssessment]:
        return self._ctx.pending_assessments

    @property
    def _assessment_mode(self) -> str:
        return self._ctx.assessment_mode

    @property
    def _final_barrier_timeout_seconds(self) -> float:
        return self._ctx.final_barrier_timeout_seconds

    @property
    def _include_debug(self) -> bool:
        return self._ctx.include_debug

    @property
    def _generated_session_opening_enabled(self) -> bool:
        return self._ctx.generated_session_opening_enabled

    @property
    def _pipelines(self) -> dict[tuple[Any, ...], ChapterModelPipeline]:
        return self._ctx.pipelines

    def require(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> RunRecord:
        rec = self.record(run_id, user_id=user_id)
        if rec is None:
            raise RunNotFound(run_id)
        return rec

    def record(self, run_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID) -> RunRecord | None:
        """This run's process-local handle, refreshed from the repository.

        Every request re-reads the run, so a store that never saw it (a restart, a
        second process) is indistinguishable from the one that created it. A run that
        the repository does not know is only ever a lineage-bookkeeping record placed
        directly into `_runs`; it is returned as is.

        `load_run` raises `UnknownRun` for both "no such run" and "not this user's run",
        so the `_runs` fallback must re-apply the owner check itself — otherwise a run
        this process happens to have cached would be visible to everyone, which is
        exactly what the repository refused. The caller sees the same `None` either way
        (→ `RunNotFound` → 404): ownership is existence hiding, not a 403.
        """

        try:
            persisted = self._repository.load_run(run_id, user_id=user_id)
        except UnknownRun:
            cached = self._runs.get(run_id)
            return cached if cached is not None and cached.user_id == user_id else None
        return self.sync(persisted)

    def sync(self, persisted: PersistedRun) -> RunRecord:
        rec = self._runs.get(persisted.run_id)
        if rec is None:
            rec = self.rehydrate(persisted)
            self._runs[persisted.run_id] = rec
            return rec
        rec.snapshot = persisted.snapshot
        rec.state_version = persisted.state_version
        if rec.pass_archive is None:
            rec.pass_archive = pass_archive_of(persisted.snapshot, rec.quest_session_id)
        return rec

    def rehydrate(self, persisted: PersistedRun) -> RunRecord:
        """Rebuild a run's handle from its persisted row + snapshot.

        Nothing here is read from a cache of the previous process: the pipeline and
        persona come from `character_id`, the chapter facts from `chapter_id`, and the
        lineage from walking `carryover_from_run_id` and re-projecting each ancestor's
        PASS archive out of its own transcript.
        """

        prior_archives: tuple[ChapterDialogueArchive, ...] = ()
        if persisted.carryover_from_run_id is not None:
            # The predecessor is read as this run's own owner, not as the caller: a run
            # is rehydrated by whoever it belongs to, and its lineage is theirs.
            predecessor = self.record(persisted.carryover_from_run_id, user_id=persisted.user_id)
            if predecessor is None:
                raise RuntimeUseCaseError("carryover run not found")
            prior_archives = lineage_chain(predecessor)
        character_id = persisted.character_id
        pins = dict(persisted.content_revisions)
        # pin이 권위다. quest + chapter_definition이 없으면 현행 pointer로 채우지 않는다.
        if not pins.get("quest") or not pins.get("chapter_definition"):
            raise RuntimeUseCaseError("run is missing required content pins")
        quest = resolve_quest(self._content_source, pins["quest"])
        chapter_content = resolve_quest_chapter(
            self._content_source, quest, persisted.chapter_id
        )
        if chapter_content.definition.chapter_revision != pins["chapter_definition"]:
            raise RuntimeUseCaseError(
                "run chapter_definition pin differs from its quest binding"
            )
        persona_revision = pins.get("persona") or quest.persona_revision
        if persona_revision != quest.persona_revision:
            raise RuntimeUseCaseError("run persona pin differs from its quest definition")
        profile_revision = (
            pins.get("relationship_profile")
            or quest.binding_for(persisted.chapter_id).profile_revision
        )
        for kind, revision in chapter_content.content_revisions.items():
            pinned = pins.get(kind)
            if pinned is not None and pinned != revision:
                raise RuntimeUseCaseError(
                    f"run {kind} pin differs from its chapter definition"
                )
        assets = chapter_content.assets
        asset_revision = chapter_content.definition.scene.chapter_asset_revision
        return RunRecord(
            run_id=persisted.run_id,
            user_id=persisted.user_id,
            character_id=character_id,
            chapter_id=persisted.chapter_id,
            quest_session_id=persisted.quest_session_id,
            snapshot=persisted.snapshot,
            pipeline=self.pipeline_for(
                character_id=character_id,
                chapter_id=persisted.chapter_id,
                persona_revision=persona_revision,
                profile_revision=profile_revision,
                assets=assets,
                asset_revision=asset_revision,
                prior_archives=prior_archives,
                chapter_content=chapter_content,
                quest=quest,
            ),
            persona=self._pipeline_factory.persona_for(persona_revision),
            meeting_context=(
                MeetingContext(persisted.meeting_context)
                if persisted.meeting_context is not None
                else None
            ),
            # Request-scoped baseline: the axes as of this load. A turn's own deltas are
            # still exact (`send_message` captures `prev` before generating), but the
            # first `get` after a restart reports zeroes — the same thing a live store's
            # `get` reports between turns.
            voice_set=persisted.voice_set,
            user_display_name=persisted.user_display_name,
            prev_axes=axes(persisted.snapshot.state),
            prior_archives=prior_archives,
            pass_archive=pass_archive_of(persisted.snapshot, persisted.quest_session_id),
            carryover_from_run_id=persisted.carryover_from_run_id,
            state_version=persisted.state_version,
            chapter_content=chapter_content,
            character_display_name=quest.display_name,
        )

    def records_for(
        self, character_id: str, *, user_id: str = DEFAULT_LOCAL_USER_ID
    ) -> dict[str, RunRecord]:
        """Every known run of one character **owned by `user_id`**, repository first.

        `list_runs` returns all statuses; eligibility filtering stays in
        `carryover_options`/`_resolve_carryover`. The returned dict is still the
        process-local cache (not just the listing) so lineage-bookkeeping-only records —
        the ones the repository does not know — keep taking part, but it is filtered by
        owner: the cache holds every run this process has touched, including other
        users', and handing those back would undo the filter `list_runs` just applied.
        """

        for persisted in self._repository.list_runs(user_id=user_id, character_id=character_id):
            self.sync(persisted)
        return {run_id: rec for run_id, rec in self._runs.items() if rec.user_id == user_id}

    def quest(self, character_id: str) -> QuestSpec:
        """이 캐릭터의 현재 quest. 없으면 404다(존재하지 않는 캐릭터)."""

        return self.quest_with_release(character_id)[0]

    def quest_with_release(self, character_id: str) -> tuple[QuestSpec, str | None]:
        """Resolve one mutable pointer once and retain its release provenance."""

        try:
            pointer_with_release = getattr(self._content_source, "pointer_with_release", None)
            if callable(pointer_with_release):
                revision, release_id = pointer_with_release("quest", character_id)
            else:
                revision = self._content_source.pointer("quest", character_id)
                # File-backed and legacy sources have no release table, so they stay
                # on the v1 JSONB contract instead of inventing unverifiable provenance.
                release_id = None
            return resolve_quest(self._content_source, revision), release_id
        except ContentSourceError as exc:
            raise CharacterNotFound(
                f"unknown characterId: {character_id} "
                "(has content been published? run relationship-quest-content publish)"
            ) from exc

    def binding(self, quest: QuestSpec, chapter_id: str) -> QuestChapterBinding:
        try:
            binding = quest.binding_for(chapter_id)
        except QuestSpecError as exc:
            raise BadRequest(
                f"chapter is not in this character's quest: {chapter_id}"
            ) from exc
        if binding.chapter_revision is None:
            raise BadRequest(
                f"quest chapter is not bound to a chapter definition: {chapter_id}"
            )
        return binding

    def pipeline_for(
        self,
        *,
        character_id: str,
        chapter_id: str,
        persona_revision: str,
        profile_revision: str,
        assets: ChapterPromptAssets,
        asset_revision: str,
        prior_archives: tuple[ChapterDialogueArchive, ...],
        chapter_content: ResolvedChapterContent | None = None,
        quest: QuestSpec | None = None,
    ) -> ChapterModelPipeline:
        """A `ChapterModelPipeline` per (character, chapter, carried-over lineage).

        Live provider clients are not persistable state, they are rebuildable state —
        every rehydrated record reconstructs its pipeline through here instead of
        asking the factory again per request.
        """

        key = (
            character_id,
            chapter_id,
            persona_revision,
            profile_revision,
            asset_revision,
            (
                chapter_content.definition.chapter_revision
                if chapter_content is not None
                else "legacy"
            ),
            (chapter_content.prompt_bundle.revision if chapter_content is not None else "legacy"),
            tuple(archive_digest(a) for a in prior_archives),
        )
        pipeline = self._pipelines.get(key)
        if pipeline is None:
            make_kwargs: dict[str, Any] = {
                "persona_revision": persona_revision,
                "profile_revision": profile_revision,
                "chapter_id": chapter_id,
                "assets": assets,
                "prior_archives": prior_archives,
            }
            make_signature = inspect.signature(self._pipeline_factory.make)
            supports_v2 = "contract" in make_signature.parameters or any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in make_signature.parameters.values()
            )
            if supports_v2:
                make_kwargs.update(
                    contract=(chapter_content.contract if chapter_content is not None else None),
                    chapter_definition=(
                        chapter_content.definition if chapter_content is not None else None
                    ),
                    prompt_bundle=(
                        chapter_content.prompt_bundle if chapter_content is not None else None
                    ),
                    prompt_frame=(
                        chapter_content.prompt_frame if chapter_content is not None else None
                    ),
                )
            if quest is not None and (
                "required_predecessors" in make_signature.parameters
                or any(
                    parameter.kind is inspect.Parameter.VAR_KEYWORD
                    for parameter in make_signature.parameters.values()
                )
            ):
                make_kwargs["required_predecessors"] = quest.predecessors(chapter_id)
            pipeline = self._pipeline_factory.make(
                **make_kwargs,
            )
            self._pipelines[key] = pipeline
        return pipeline
