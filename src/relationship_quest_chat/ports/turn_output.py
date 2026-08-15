"""Adapter boundaries for asynchronous turn generation."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from relationship_quest_chat.domain.turn_output import GenerationJob, TextSegment


@dataclass(frozen=True, slots=True)
class AudioResult:
    audio_ref: str


@dataclass(frozen=True, slots=True)
class VideoResult:
    video_ref: str


class TextGenerator(Protocol):
    def generate(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
    ) -> tuple[TextSegment, ...]: ...


class TtsClient(Protocol):
    def synthesize(self, segment_id: str, text: str) -> AudioResult: ...


class MediaClient(Protocol):
    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history: tuple[Mapping[str, str], ...] = (),
    ) -> VideoResult: ...
