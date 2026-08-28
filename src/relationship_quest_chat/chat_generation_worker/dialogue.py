"""Stream normal character dialogue for a generation job.

TTS and media consume the spoken sentences. Assessment is a separate worker and
is not invoked here.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Protocol

from relationship_quest_chat.application.assessment_input import pass_archive_of
from relationship_quest_chat.application.chapter_generation import DialogueCompleted, DialogueDraft
from relationship_quest_chat.application.chapter_runtime import ChapterSnapshot
from relationship_quest_chat.application.errors import RuntimeUseCaseError
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.run_support import history_from_turns
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.resolvers import (
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput
from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment, segment_dialogue
from relationship_quest_chat.ports.author import ProviderTextTelemetry
from relationship_quest_chat.ports.chapter_run_repository import ChapterRunRepository, PersistedRun
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource


def _meeting_context(raw: str | None) -> MeetingContext | None:
    if raw is None:
        return None
    try:
        return MeetingContext(raw)
    except ValueError:
        return None


def _spoken(text: str) -> str:
    return " ".join(text.split())


def _segments_from_dialogue(dialogue: str) -> tuple[TextSegment, ...]:
    parts = segment_dialogue(dialogue)
    if not parts:
        text = dialogue.strip()
        return (TextSegment("character-0", text),) if text else ()
    return tuple(TextSegment(f"character-{index}", part) for index, part in enumerate(parts))


@dataclass(frozen=True, slots=True)
class GeneratedTurnText:
    """Validated spoken text plus the snapshot `commit_dialogue` must receive.

    `persist_before` and `snapshot` are identical here; both names make the repository
    diff boundary explicit to `project_generation_text`.
    """

    segments: tuple[TextSegment, ...]
    dialogue: str
    snapshot: ChapterSnapshot
    persist_before: ChapterSnapshot
    state_version: int
    provider_telemetry: ProviderTextTelemetry | None = None


class _AsyncCallRunner(Protocol):
    async def run(self, operation: Callable, *args: object, **kwargs: object) -> object: ...


class PipelineTextGenerator:
    """Adapter: `generate_dialogue(on_sentence=...)` → generation-worker segments."""

    def __init__(
        self,
        repository: ChapterRunRepository,
        pipeline_factory: PipelineFactory,
        content_source: ContentDefinitionSource,
        call_runner: _AsyncCallRunner | None = None,
    ) -> None:
        self._repository = repository
        self._pipeline_factory = pipeline_factory
        self._content_source = content_source
        self._call_runner = call_runner

    async def stream(self, job: GenerationJob) -> AsyncIterator[str | GeneratedTurnText]:
        persisted, archives, pipeline, persona = await self._prepare_async(job)
        snapshot = persisted.snapshot
        completed = None
        async for event in pipeline.stream_dialogue(
            persona=persona,
            prompt_input=DialoguePromptInput(
                chapter_id=snapshot.contract.chapter_id,
                scene_key=snapshot.contract.scene_key,
                meeting_context=_meeting_context(persisted.meeting_context),
                history=history_from_turns(snapshot.dialogue_turns),
                current_user_message=job.user_text,
                prior_chapter_transcripts=archives,
                user_display_name=self._pipeline_factory.user_display_name,
            ),
        ):
            if isinstance(event, DialogueDraft):
                yield event.text
            elif isinstance(event, DialogueCompleted):
                completed = event.generated
        if completed is None:
            raise ValueError("dialogue pipeline ended without a completed result")
        dialogue = completed.dialogue.strip()
        yield GeneratedTurnText(
            segments=_segments_from_dialogue(dialogue),
            dialogue=dialogue,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=_provider_telemetry(completed.completion),
        )

    async def _prepare_async(self, job: GenerationJob):
        if self._call_runner is not None:
            return await self._call_runner.run(self._prepare, job)
        return await asyncio.to_thread(self._prepare, job)

    def _prepare(self, job: GenerationJob):
        persisted = self._repository.load_run(job.run_id)
        archives = self._prior_archives(persisted)
        pipeline = self._pipeline_for(persisted, archives)
        persona = self._pipeline_factory.persona_for(self._persona_revision(persisted))
        return persisted, archives, pipeline, persona

    def generate(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> GeneratedTurnText:
        persisted, archives, pipeline, persona = self._prepare(job)
        snapshot = persisted.snapshot
        segments: list[TextSegment] = []

        def emit(sentence: str) -> None:
            text = sentence.strip()
            if not text:
                return
            segment = TextSegment(f"character-{len(segments)}", text)
            segments.append(segment)
            if on_sentence is not None:
                on_sentence(segment)

        generated = pipeline.generate_dialogue(
            persona=persona,
            prompt_input=DialoguePromptInput(
                chapter_id=snapshot.contract.chapter_id,
                scene_key=snapshot.contract.scene_key,
                meeting_context=_meeting_context(persisted.meeting_context),
                history=history_from_turns(snapshot.dialogue_turns),
                current_user_message=job.user_text,
                prior_chapter_transcripts=archives,
                user_display_name=self._pipeline_factory.user_display_name,
            ),
            on_sentence=emit,
            on_text_delta=on_text_delta,
        )
        provider_telemetry = _provider_telemetry(getattr(generated, "completion", None))
        validated = generated.dialogue.strip()
        if not segments:
            for segment in _segments_from_dialogue(validated):
                segments.append(segment)
                if on_sentence is not None:
                    on_sentence(segment)
            spoken_segments = tuple(segments)
        elif _spoken(" ".join(segment.text for segment in segments)) == _spoken(validated):
            spoken_segments = tuple(segments)
        else:
            # Inner writer repair discarded the streamed prefix. TTS may already have
            # started on those accepts; the worker reconciles against this return value.
            spoken_segments = _segments_from_dialogue(validated)
        return GeneratedTurnText(
            segments=spoken_segments,
            dialogue=validated,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=provider_telemetry,
        )

    def _pipeline_for(self, persisted: PersistedRun, archives: tuple[ChapterDialogueArchive, ...]):
        pins = self._pins(persisted)
        quest = resolve_quest(self._content_source, pins["quest"])
        chapter_content = resolve_quest_chapter(self._content_source, quest, persisted.chapter_id)
        return self._pipeline_factory.make(
            persona_revision=self._persona_revision(persisted),
            profile_revision=pins["relationship_profile"],
            chapter_id=persisted.chapter_id,
            assets=chapter_content.assets,
            prior_archives=archives,
            contract=chapter_content.contract,
            chapter_definition=chapter_content.definition,
            prompt_bundle=chapter_content.prompt_bundle,
            prompt_frame=chapter_content.prompt_frame,
            required_predecessors=quest.predecessors(persisted.chapter_id),
        )

    def _pins(self, persisted: PersistedRun) -> dict[str, str]:
        if not persisted.content_revisions:
            raise RuntimeUseCaseError("run is missing required content pins")
        pins = dict(persisted.content_revisions)
        if not pins.get("quest") or not pins.get("chapter_definition"):
            raise RuntimeUseCaseError("run is missing required content pins")
        return pins

    def _persona_revision(self, persisted: PersistedRun) -> str:
        pins = self._pins(persisted)
        return (
            pins.get("persona")
            or resolve_quest(self._content_source, pins["quest"]).persona_revision
        )

    def _prior_archives(self, persisted: PersistedRun) -> tuple[ChapterDialogueArchive, ...]:
        chain: list[ChapterDialogueArchive] = []
        seen: set[str] = set()
        ancestor_id = persisted.carryover_from_run_id
        owner = persisted.user_id
        while ancestor_id is not None:
            if ancestor_id in seen:
                raise ValueError(f"carryover lineage has a cycle at {ancestor_id}")
            seen.add(ancestor_id)
            ancestor = self._repository.load_run(ancestor_id, user_id=owner)
            archive = pass_archive_of(ancestor.snapshot, ancestor.quest_session_id)
            if archive is None:
                raise ValueError(f"carryover ancestor is not a PASS run: {ancestor_id}")
            chain.append(archive)
            ancestor_id = ancestor.carryover_from_run_id
        return tuple(reversed(chain))


def _provider_telemetry(completion: object) -> ProviderTextTelemetry | None:
    values = (
        getattr(completion, "provider", None),
        getattr(completion, "endpoint", None),
        getattr(completion, "time_to_first_token_ms", None),
        getattr(completion, "provider_latency_ms", None),
        getattr(completion, "chunk_count", None),
    )
    if any(value is None for value in values):
        return None
    return ProviderTextTelemetry(
        provider=values[0],
        endpoint=values[1],
        ttft_ms=values[2],
        latency_ms=values[3],
        chunk_count=values[4],
    )
