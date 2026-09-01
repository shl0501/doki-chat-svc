from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.adapters.http.service import RunStore
from relationship_quest_chat.adapters.storage.in_memory import InMemoryChapterRunRepository
from relationship_quest_chat.application.chapter_generation import (
    DialogueCompleted,
    DialogueDraft,
)
from relationship_quest_chat.application.chapter_runtime import (
    ChapterRuntime,
    ChapterRuntimeViolation,
)
from relationship_quest_chat.application.run_support import (
    axes,
    history_from_turns,
    history_with_opening,
)
from relationship_quest_chat.chat_generation_worker.dialogue import PipelineTextGenerator
from relationship_quest_chat.domain.prompting.models import ChatMessage, ChatRole
from relationship_quest_chat.domain.turn_output import GenerationJob
from tests.content_contracts import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    archived_chapter_content,
)

_OPENING = "여기 처음 와봐."
_USER = "안녕, 오늘 날씨 좋다."
_CHARACTER = "응, 바람 좋다."
_DATA = Path(__file__).resolve().parents[1] / "data"


def _fresh() -> tuple[ChapterRuntime, object]:
    content = archived_chapter_content("han-seoyun-quest-v10", "FIRST_MEETING_CAFE")
    runtime = ChapterRuntime()
    snapshot = runtime.start(
        "run_opening",
        contract=content.contract,
        assets=content.assets,
    )
    return runtime, snapshot


def test_pin_opening_stores_trimmed_text_when_unset() -> None:
    runtime, snapshot = _fresh()
    assert snapshot.opening_dialogue is None

    pinned = runtime.pin_opening(snapshot, f"  {_OPENING}  ")

    assert pinned.opening_dialogue == _OPENING
    assert snapshot.opening_dialogue is None


def test_pin_opening_is_noop_for_the_same_trimmed_sentence() -> None:
    runtime, snapshot = _fresh()
    pinned = runtime.pin_opening(snapshot, _OPENING)

    again = runtime.pin_opening(pinned, f"  {_OPENING}  ")

    assert again is pinned
    assert again.opening_dialogue == _OPENING


@pytest.mark.parametrize("dialogue", ["", "   ", "\n\t"])
def test_pin_opening_rejects_blank_dialogue(dialogue: str) -> None:
    runtime, snapshot = _fresh()
    with pytest.raises(ChapterRuntimeViolation):
        runtime.pin_opening(snapshot, dialogue)
    assert snapshot.opening_dialogue is None


def test_pin_opening_rejects_a_different_second_sentence() -> None:
    runtime, snapshot = _fresh()
    pinned = runtime.pin_opening(snapshot, _OPENING)
    with pytest.raises(ChapterRuntimeViolation):
        runtime.pin_opening(pinned, "다른 인사.")
    assert pinned.opening_dialogue == _OPENING


def test_pin_opening_leaves_status_turns_cursor_and_axes_unchanged() -> None:
    runtime, snapshot = _fresh()
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message=_USER,
        character_dialogue=_CHARACTER,
    )
    before = snapshot

    pinned = runtime.pin_opening(before, _OPENING)

    assert pinned.status is before.status
    assert pinned.dialogue_turns == before.dialogue_turns
    assert len(pinned.dialogue_turns) == len(before.dialogue_turns)
    assert pinned.assessed_through_turn == before.assessed_through_turn
    assert pinned.state == before.state
    assert axes(pinned.state) == axes(before.state)


def test_history_with_opening_prefixes_assistant_opening_then_turn_pairs() -> None:
    runtime, snapshot = _fresh()
    snapshot = runtime.pin_opening(snapshot, _OPENING)
    assert history_with_opening(snapshot) == (
        ChatMessage(ChatRole.ASSISTANT, _OPENING),
    )

    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message=_USER,
        character_dialogue=_CHARACTER,
    )

    assert history_with_opening(snapshot) == (
        ChatMessage(ChatRole.ASSISTANT, _OPENING),
        ChatMessage(ChatRole.USER, _USER),
        ChatMessage(ChatRole.ASSISTANT, _CHARACTER),
    )


def test_history_with_opening_matches_history_from_turns_when_opening_is_missing() -> None:
    runtime, snapshot = _fresh()
    snapshot = runtime.commit_dialogue(
        snapshot,
        user_message=_USER,
        character_dialogue=_CHARACTER,
    )

    assert snapshot.opening_dialogue is None
    assert history_with_opening(snapshot) == (
        ChatMessage(ChatRole.USER, _USER),
        ChatMessage(ChatRole.ASSISTANT, _CHARACTER),
    )
    assert history_with_opening(snapshot) == history_from_turns(snapshot.dialogue_turns)


class _OpeningPipeline:
    def __init__(self, *, repaired: bool = False) -> None:
        self.repaired = repaired
        self.inputs = []

    def generate_opening(self, *, prompt_input, on_sentence=None, on_text_delta=None, **_kwargs):
        self.inputs.append(prompt_input)
        if on_text_delta is not None:
            on_text_delta(_OPENING)
        if on_sentence is not None:
            on_sentence(_OPENING)
        return SimpleNamespace(dialogue=_OPENING, repaired=self.repaired, completion=None)

    async def stream_opening(self, *, prompt_input, **_kwargs):
        self.inputs.append(prompt_input)
        yield DialogueDraft(_OPENING[:3])
        yield DialogueCompleted(
            SimpleNamespace(dialogue=_OPENING, repaired=False, completion=None)
        )


class _OpeningPipelineFactory:
    user_display_name = "차성우"

    def __init__(self, pipeline) -> None:
        self.pipeline = pipeline

    def persona_for(self, _revision):
        return "PERSONA"

    def make(self, **_kwargs):
        return self.pipeline


class _TypedOpeningTextGenerator(PipelineTextGenerator):
    """Keep this Task 6 opening test on typed persisted content.

    The production worker's full conversion is Task 7; this focused test exercises
    opening prompt behavior without reintroducing its legacy generic-content lookup.
    """

    def _prepare(self, job):
        persisted = self._repository.load_run(job.run_id)
        archives = self._prior_archives(persisted)
        pipeline = self._pipeline_factory.make(
            content=persisted.content,
            prior_archives=archives,
        )
        return persisted, archives, pipeline, persisted.content.character.persona


def _opening_text_generator(pipeline):
    source = FileContentSource(_DATA)
    repository = InMemoryChapterRunRepository()
    factory = _OpeningPipelineFactory(pipeline)
    RunStore(
        pipeline_factory=factory,
        repository=repository,
        generated_session_opening_enabled=True,
    ).create(
        character_uid=ACTIVE_CHARACTER_UID,
        chapter_uid=ACTIVE_CH1_UID,
        run_id="run_opening_pipeline",
    )
    generator = _TypedOpeningTextGenerator(
        repository,
        factory,
        source,
    )
    job = GenerationJob(
        job_id="job_opening_pipeline",
        run_id="run_opening_pipeline",
        turn_no=0,
        client_message_id="open-1",
        user_text="",
    )
    return generator, job


def test_pipeline_text_generator_builds_opening_input_and_marks_repair_reconciliation() -> None:
    pipeline = _OpeningPipeline(repaired=True)
    generator, job = _opening_text_generator(pipeline)
    heard: list[str] = []
    deltas: list[str] = []

    generated = generator.generate_opening(
        job,
        on_sentence=lambda segment: heard.append(segment.text),
        on_text_delta=deltas.append,
    )

    assert generated.dialogue == _OPENING
    assert [segment.text for segment in generated.segments] == [_OPENING]
    assert generated.draft_reconciliation_required is True
    assert heard == [_OPENING]
    assert deltas == [_OPENING]
    assert len(pipeline.inputs) == 1
    assert not hasattr(pipeline.inputs[0], "current_user_message")


def test_pipeline_text_generator_streams_opening_without_user_history() -> None:
    async def scenario() -> None:
        pipeline = _OpeningPipeline()
        generator, job = _opening_text_generator(pipeline)
        events = [event async for event in generator.stream_opening(job)]

        assert events[0] == _OPENING[:3]
        completed = events[-1]
        assert completed.dialogue == _OPENING
        assert [segment.text for segment in completed.segments] == [_OPENING]
        assert completed.draft_reconciliation_required is False
        assert not hasattr(pipeline.inputs[0], "current_user_message")

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))
