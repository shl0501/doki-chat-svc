"""Durable models for asynchronously produced character turns."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import cast


def _freeze_json(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    return value


class GenerationStatus(StrEnum):
    PENDING = "PENDING"
    GENERATING_TEXT = "GENERATING_TEXT"
    TEXT_COMMITTED = "TEXT_COMMITTED"
    PREPARING_TURN_OUTPUT = "PREPARING_TURN_OUTPUT"
    READY = "READY"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class TextSegment:
    segment_id: str
    text: str

    def __post_init__(self) -> None:
        if not self.segment_id.strip():
            raise ValueError("segment_id must not be empty")


@dataclass(frozen=True, slots=True)
class GenerationJob:
    job_id: str
    run_id: str
    turn_no: int
    client_message_id: str
    user_text: str
    status: GenerationStatus = GenerationStatus.PENDING
    attempts: int = 0
    context_ref: str | None = None
    preset_id: str | None = None
    committed_turn_no: int | None = None
    committed_segments: tuple[TextSegment, ...] = ()


@dataclass(frozen=True, slots=True)
class TurnOutput:
    run_id: str
    turn_no: int
    segments: tuple[TextSegment, ...]
    audio_refs: tuple[str | None, ...]
    preset_ref: str | None
    video_ref: str | None

    @classmethod
    def ready(
        cls,
        *,
        run_id: str,
        turn_no: int,
        segments: tuple[TextSegment, ...],
        audio_refs: tuple[str | None, ...],
        preset_ref: str | None,
        video_ref: str | None,
    ) -> TurnOutput:
        if not segments or any(not segment.text.strip() for segment in segments):
            raise ValueError("ready output requires non-empty text segments")
        if len(audio_refs) != len(segments):
            raise ValueError("ready output requires one audio_refs entry per text segment")
        if video_ref is None and preset_ref is None:
            raise ValueError("ready output requires video_ref or preset_ref")
        return cls(
            run_id=run_id,
            turn_no=turn_no,
            segments=segments,
            audio_refs=audio_refs,
            preset_ref=preset_ref,
            video_ref=video_ref,
        )

    @property
    def audio_fallback(self) -> bool:
        return any(audio_ref is None for audio_ref in self.audio_refs)

    @property
    def presentation_ref(self) -> str:
        if self.video_ref is not None:
            return self.video_ref
        assert self.preset_ref is not None
        return self.preset_ref


@dataclass(frozen=True, slots=True)
class TurnOutputEvent:
    event_id: int
    job_id: str
    run_id: str
    turn_no: int
    event_type: str
    payload: Mapping[str, object]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", cast(Mapping[str, object], _freeze_json(self.payload)))
