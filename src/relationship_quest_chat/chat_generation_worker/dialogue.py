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
from relationship_quest_chat.application.run_support import history_with_opening
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.resolvers import (
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput, OpeningPromptInput
from relationship_quest_chat.domain.turn_output import (
    GenerationJob,
    TextSegment,
    character_text_segments,
)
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


@dataclass(frozen=True, slots=True)
class GeneratedTurnText:
    """Validated spoken text plus the snapshot the repository must receive.

    `persist_before` and `snapshot` are identical here; both names make the repository
    diff boundary explicit to the normal-turn and opening projection methods.

    `draft_reconciliation_required` is true when validation repaired or otherwise
    replaced text that may already have been published as a draft. Callers must then
    reset the draft before exposing the authoritative committed text.
    """

    segments: tuple[TextSegment, ...]
    dialogue: str
    snapshot: ChapterSnapshot
    persist_before: ChapterSnapshot
    state_version: int
    provider_telemetry: ProviderTextTelemetry | None = None
    draft_reconciliation_required: bool = False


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
                chapter_key=snapshot.contract.chapter_key,
                scene_key=snapshot.contract.scene_key,
                meeting_context=_meeting_context(persisted.meeting_context),
                history=history_with_opening(snapshot),
                current_user_message=job.user_text,
                prior_chapter_transcripts=archives,
                user_display_name=self._user_display_name(persisted),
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
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=_provider_telemetry(completed.completion),
        )

    async def stream_opening(self, job: GenerationJob) -> AsyncIterator[str | GeneratedTurnText]:
        """Stream a validated turn-zero opening without fabricating a user message."""

        persisted, archives, pipeline, persona = await self._prepare_async(job)
        snapshot = persisted.snapshot
        completed = None
        async for event in pipeline.stream_opening(
            persona=persona,
            prompt_input=self._opening_prompt_input(persisted, archives),
        ):
            if isinstance(event, DialogueDraft):
                yield event.text
            elif isinstance(event, DialogueCompleted):
                completed = event.generated
        if completed is None:
            raise ValueError("opening pipeline ended without a completed result")
        dialogue = completed.dialogue.strip()
        yield GeneratedTurnText(
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=_provider_telemetry(completed.completion),
            draft_reconciliation_required=bool(getattr(completed, "repaired", False)),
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

    def _user_display_name(self, persisted) -> str:
        """이 run 에서 캐릭터가 부를 사용자 이름.

        run 생성 요청이 실어 온 값을 쓰고, 없으면 예전 상수로 떨어진다. 상수는 사용자
        프로필 조회가 없던 시절의 대역이라 누가 대화하든 같은 이름이었다 — 값을 보내는
        클라이언트부터 실제 이름으로 불린다.
        """
        return getattr(persisted, "user_display_name", None) or (
            self._pipeline_factory.user_display_name
        )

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
                chapter_key=snapshot.contract.chapter_key,
                scene_key=snapshot.contract.scene_key,
                meeting_context=_meeting_context(persisted.meeting_context),
                history=history_with_opening(snapshot),
                current_user_message=job.user_text,
                prior_chapter_transcripts=archives,
                user_display_name=self._user_display_name(persisted),
            ),
            on_sentence=emit,
            on_text_delta=on_text_delta,
        )
        provider_telemetry = _provider_telemetry(getattr(generated, "completion", None))
        validated = generated.dialogue.strip()
        if not segments:
            for segment in character_text_segments(validated):
                segments.append(segment)
                if on_sentence is not None:
                    on_sentence(segment)
            spoken_segments = tuple(segments)
        elif _spoken(" ".join(segment.text for segment in segments)) == _spoken(validated):
            spoken_segments = tuple(segments)
        else:
            # Inner writer repair discarded the streamed prefix. TTS may already have
            # started on those accepts; the worker reconciles against this return value.
            spoken_segments = character_text_segments(validated)
        return GeneratedTurnText(
            segments=spoken_segments,
            dialogue=validated,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=provider_telemetry,
        )

    def generate_opening(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> GeneratedTurnText:
        """Generate a validated turn-zero opening from chapter context only."""

        persisted, archives, pipeline, persona = self._prepare(job)
        snapshot = persisted.snapshot
        generated = pipeline.generate_opening(
            persona=persona,
            prompt_input=self._opening_prompt_input(persisted, archives),
            on_sentence=(
                None
                if on_sentence is None
                else lambda sentence: on_sentence(TextSegment("character-0", sentence.strip()))
            ),
            on_text_delta=on_text_delta,
        )
        dialogue = generated.dialogue.strip()
        return GeneratedTurnText(
            segments=character_text_segments(dialogue),
            dialogue=dialogue,
            snapshot=snapshot,
            persist_before=snapshot,
            state_version=persisted.state_version,
            provider_telemetry=_provider_telemetry(getattr(generated, "completion", None)),
            draft_reconciliation_required=bool(getattr(generated, "repaired", False)),
        )

    def _opening_prompt_input(
        self,
        persisted: PersistedRun,
        archives: tuple[ChapterDialogueArchive, ...],
    ) -> OpeningPromptInput:
        snapshot = persisted.snapshot
        return OpeningPromptInput(
            chapter_key=snapshot.contract.chapter_key,
            scene_key=snapshot.contract.scene_key,
            meeting_context=_meeting_context(persisted.meeting_context),
            prior_chapter_transcripts=archives,
            user_display_name=self._user_display_name(persisted),
        )

    def _pipeline_for(self, persisted: PersistedRun, archives: tuple[ChapterDialogueArchive, ...]):
        pins = self._pins(persisted)
        quest = resolve_quest(self._content_source, pins["quest"])
        chapter_content = resolve_quest_chapter(self._content_source, quest, persisted.chapter_uid)
        return self._pipeline_factory.make(
            persona_revision=self._persona_revision(persisted),
            profile_revision=pins["relationship_profile"],
            character_uid=persisted.character_uid,
            chapter_uid=persisted.chapter_uid,
            chapter_key=chapter_content.definition.chapter_key,
            assets=chapter_content.assets,
            prior_archives=archives,
            contract=chapter_content.contract,
            chapter_definition=chapter_content.definition,
            prompt_bundle=chapter_content.prompt_bundle,
            prompt_frame=chapter_content.prompt_frame,
            required_predecessors=quest.predecessors(persisted.chapter_uid),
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
            archive = pass_archive_of(
                ancestor.snapshot,
                ancestor.quest_session_id,
                chapter_uid=ancestor.chapter_uid,
            )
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
