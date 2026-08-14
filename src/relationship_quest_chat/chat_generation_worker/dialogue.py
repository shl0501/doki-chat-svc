"""Stream normal character dialogue for a generation job.

TTS and media consume the spoken sentences. Assessment is a separate worker and
is not invoked here.
"""

from __future__ import annotations

from collections.abc import Callable

from relationship_quest_chat.application.split_runtime import SplitChapterRuntime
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
from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment
from relationship_quest_chat.poc_api.generation import PocPipelineFactory
from relationship_quest_chat.poc_api.service import _history_from_turns, pass_archive_of
from relationship_quest_chat.ports.content_registry import ContentDefinitionSource
from relationship_quest_chat.ports.split_run_repository import PersistedRun, SplitRunRepository


def _meeting_context(raw: str | None) -> MeetingContext | None:
    if raw is None:
        return None
    try:
        return MeetingContext(raw)
    except ValueError:
        return None


class PipelineTextGenerator:
    """Adapter: `generate_dialogue(on_sentence=...)` → generation-worker segments."""

    def __init__(
        self,
        repository: SplitRunRepository,
        pipeline_factory: PocPipelineFactory,
        content_source: ContentDefinitionSource,
    ) -> None:
        self._repository = repository
        self._pipeline_factory = pipeline_factory
        self._content_source = content_source
        self._runtime = SplitChapterRuntime()

    def generate(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
    ) -> tuple[TextSegment, ...]:
        persisted = self._repository.load_run(job.run_id)
        snapshot = persisted.snapshot
        archives = self._prior_archives(persisted)
        pipeline = self._pipeline_for(persisted, archives)
        persona = self._pipeline_factory.persona_for(self._persona_revision(persisted))
        beat_variant, todays_activity, snapshot = self._resolve_beat(snapshot)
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
                history=_history_from_turns(snapshot.dialogue_turns),
                current_user_message=job.user_text,
                prior_chapter_transcripts=archives,
                user_display_name=self._pipeline_factory.user_display_name,
            ),
            beat_variant=beat_variant,
            todays_activity=todays_activity,
            on_sentence=emit,
        )
        if not segments:
            emit(generated.dialogue)
        return tuple(segments)

    def _resolve_beat(self, snapshot):
        turn_no = len(snapshot.dialogue_turns) + 1
        for beat in snapshot.contract.beats:
            if beat.trigger_response_no != turn_no:
                continue
            snapshot = self._runtime.resolve_beat(snapshot, beat_id=beat.beat_id)
            resolution = snapshot.beat_resolution(beat.beat_id)
            assert resolution is not None
            return resolution.variant, resolution.todays_activity, snapshot
        return None, None, snapshot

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
