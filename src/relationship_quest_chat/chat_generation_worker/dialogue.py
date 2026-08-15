"""Stream normal character dialogue for a generation job.

TTS and media consume the spoken sentences. Assessment is a separate worker and
is not invoked here.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from relationship_quest_chat.application.assessment_input import pass_archive_of
from relationship_quest_chat.application.errors import AssessmentBarrierTimeout
from relationship_quest_chat.application.pipeline import PipelineFactory
from relationship_quest_chat.application.run_support import (
    DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
    FINAL_BARRIER_POLL_SECONDS,
    history_from_turns,
)
from relationship_quest_chat.application.split_runtime import (
    SplitChapterRuntime,
    SplitChapterSnapshot,
)
from relationship_quest_chat.domain.chapter.models import MeetingContext
from relationship_quest_chat.domain.chapter.transcript import ChapterDialogueArchive
from relationship_quest_chat.domain.content.resolvers import (
    chapter_assets_for_chapter,
    quest_for_character,
    resolve_chapter_assets,
    resolve_quest,
    resolve_quest_chapter,
)
from relationship_quest_chat.domain.prompting.split import DialoguePromptInput
from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment, segment_dialogue
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource
from relationship_quest_chat.ports.split_run_repository import PersistedRun, SplitRunRepository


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

    `persist_before` is the post-barrier, pre-`resolve_beat` snapshot. Beat pins live on
    the trigger turn row, so `project_generation_text` diffs this against the committed
    after-snapshot. `snapshot` already has the pin and is what the worker commits.
    """

    segments: tuple[TextSegment, ...]
    dialogue: str
    snapshot: SplitChapterSnapshot
    persist_before: SplitChapterSnapshot
    state_version: int


class PipelineTextGenerator:
    """Adapter: `generate_dialogue(on_sentence=...)` → generation-worker segments."""

    def __init__(
        self,
        repository: SplitRunRepository,
        pipeline_factory: PipelineFactory,
        content_source: ContentDefinitionSource,
        *,
        barrier_timeout_seconds: float = DEFAULT_FINAL_BARRIER_TIMEOUT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._repository = repository
        self._pipeline_factory = pipeline_factory
        self._content_source = content_source
        self._runtime = SplitChapterRuntime()
        self._barrier_timeout_seconds = barrier_timeout_seconds
        self._sleep = sleep

    def generate(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
    ) -> GeneratedTurnText:
        persisted = self._repository.load_run(job.run_id)
        archives = self._prior_archives(persisted)
        pipeline = self._pipeline_for(persisted, archives)
        persona = self._pipeline_factory.persona_for(self._persona_revision(persisted))
        beat_variant, todays_activity, snapshot, persist_before, state_version = (
            self._resolve_beat(persisted)
        )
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
            beat_variant=beat_variant,
            todays_activity=todays_activity,
            on_sentence=emit,
        )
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
            persist_before=persist_before,
            state_version=state_version,
        )

    def _resolve_beat(
        self, persisted: PersistedRun
    ) -> tuple[str | None, object, SplitChapterSnapshot, SplitChapterSnapshot, int]:
        snapshot = persisted.snapshot
        persist_before = snapshot
        state_version = persisted.state_version
        turn_no = len(snapshot.dialogue_turns) + 1
        for beat in snapshot.contract.beats:
            if beat.trigger_response_no != turn_no:
                continue
            # Same enqueue-mode barrier as `PocRunStore.send_message`: pin only after
            # the selection window is projected. `resolve_beat` is forward-only.
            persisted = self._await_assessment_barrier(
                persisted,
                cutoff=min(beat.selection_window_last_turn, len(snapshot.dialogue_turns)),
            )
            snapshot = persisted.snapshot
            persist_before = snapshot
            state_version = persisted.state_version
            snapshot = self._runtime.resolve_beat(snapshot, beat_id=beat.beat_id)
            resolution = snapshot.beat_resolution(beat.beat_id)
            assert resolution is not None
            return (
                resolution.variant,
                resolution.todays_activity,
                snapshot,
                persist_before,
                state_version,
            )
        return None, None, snapshot, persist_before, state_version

    def _await_assessment_barrier(self, persisted: PersistedRun, *, cutoff: int) -> PersistedRun:
        started = time.monotonic()
        deadline = started + self._barrier_timeout_seconds
        while True:
            if persisted.snapshot.assessed_through_turn >= cutoff:
                return persisted
            now = time.monotonic()
            if now >= deadline:
                raise AssessmentBarrierTimeout(
                    run_id=persisted.run_id,
                    cutoff_turn=cutoff,
                    assessed_through_turn=persisted.snapshot.assessed_through_turn,
                    waited_seconds=now - started,
                    turn_unchanged=True,
                )
            self._sleep(min(FINAL_BARRIER_POLL_SECONDS, max(0.0, deadline - now)))
            persisted = self._repository.load_run(persisted.run_id, user_id=persisted.user_id)

    def _pipeline_for(self, persisted: PersistedRun, archives: tuple[ChapterDialogueArchive, ...]):
        pins = self._pins(persisted)
        quest = resolve_quest(self._content_source, pins["quest"])
        binding = quest.binding_for(persisted.chapter_id)
        chapter_content = (
            resolve_quest_chapter(self._content_source, quest, persisted.chapter_id)
            if binding.chapter_revision is not None
            else None
        )
        assets = (
            chapter_content.assets
            if chapter_content is not None
            else resolve_chapter_assets(self._content_source, pins["chapter_asset"])
        )
        return self._pipeline_factory.make(
            persona_revision=self._persona_revision(persisted),
            profile_revision=pins["relationship_profile"],
            chapter_id=persisted.chapter_id,
            assets=assets,
            prior_archives=archives,
            contract=(chapter_content.contract if chapter_content is not None else None),
            chapter_definition=(
                chapter_content.definition if chapter_content is not None else None
            ),
            prompt_bundle=(
                chapter_content.prompt_bundle if chapter_content is not None else None
            ),
        )

    def _pins(self, persisted: PersistedRun) -> dict[str, str]:
        if persisted.content_revisions:
            return dict(persisted.content_revisions)
        quest = quest_for_character(self._content_source, persisted.character_id)
        _, asset_revision = chapter_assets_for_chapter(self._content_source, persisted.chapter_id)
        return {
            "quest": quest.quest_revision,
            "persona": quest.persona_revision,
            "relationship_profile": quest.binding_for(persisted.chapter_id).profile_revision,
            "chapter_asset": asset_revision,
        }

    def _persona_revision(self, persisted: PersistedRun) -> str:
        pins = self._pins(persisted)
        return pins.get("persona") or resolve_quest(
            self._content_source, pins["quest"]
        ).persona_revision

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
