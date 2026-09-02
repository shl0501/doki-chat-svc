"""Durable models for asynchronously produced character turns."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import cast

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…~\n])\s+")
_MIN_TTS_CHARS = 4


def generation_user_text_equal(left: str, right: str) -> bool:
    """Canonical idempotency comparison used before and inside attempt creation."""

    return " ".join(left.split()) == " ".join(right.split())


def segment_dialogue(text: str) -> tuple[str, ...]:
    """Split committed dialogue into TTS-sized sentences, keeping punctuation.

    Fragments shorter than four characters are merged into the following sentence
    so acknowledgements like "네." do not become their own synthesis calls.
    """

    stripped = text.strip()
    if not stripped:
        return ()
    parts = [part.strip() for part in _SENTENCE_SPLIT.split(stripped) if part.strip()]
    if not parts:
        return (stripped,)
    merged: list[str] = []
    pending = ""
    for part in parts:
        candidate = f"{pending} {part}".strip() if pending else part
        if len(candidate) < _MIN_TTS_CHARS:
            pending = candidate
            continue
        merged.append(candidate)
        pending = ""
    if pending:
        if merged:
            merged[-1] = f"{merged[-1]} {pending}".strip()
        else:
            merged.append(pending)
    return tuple(merged)


def character_text_segments(text: str) -> tuple[TextSegment, ...]:
    parts = segment_dialogue(text)
    if not parts:
        stripped = text.strip()
        return (TextSegment("character-0", stripped),) if stripped else ()
    return tuple(TextSegment(f"character-{index}", part) for index, part in enumerate(parts))


def tts_idempotency_key(run_id: str, turn_ref: str, seq: int, text: str) -> str:
    """Voice-channel dedupe key: same sentence at the same slot dedupes (worker
    reclaim), a repaired sentence at the same slot does not (content hash)."""

    normalized = " ".join(text.split())
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
    return f"rqc:{run_id}:{turn_ref}:{seq}:{digest}"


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


class GenerationExecutionMode(StrEnum):
    WORKER = "worker"
    INLINE = "inline"


class OpeningSource(StrEnum):
    GENERATED = "generated"
    FALLBACK = "fallback"
    PINNED = "pinned"


class PresentationStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class TerminalDeliveryStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class GenerationAttemptDisposition(StrEnum):
    STARTED = "STARTED"
    READY_REPLAY = "READY_REPLAY"
    FAILED_REPLAY = "FAILED_REPLAY"


_PUBLIC_IN_FLIGHT = frozenset(
    {
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
    }
)


def public_generation_status(status: GenerationStatus | str) -> str:
    """Fold worker-internal in-flight states into the public GENERATING token."""

    resolved: GenerationStatus | str = status
    if isinstance(status, str):
        try:
            resolved = GenerationStatus(status)
        except ValueError:
            return status
    if resolved in _PUBLIC_IN_FLIGHT:
        return "GENERATING"
    return resolved.value


class GenerationEventType(StrEnum):
    ACCEPTED = "accepted"
    SENTENCE = "sentence"
    AUDIO = "audio"
    VIDEO = "video"
    OUTPUT_READY = "output_ready"
    FAILED = "failed"


TERMINAL_GENERATION_EVENTS = frozenset(
    {GenerationEventType.OUTPUT_READY, GenerationEventType.FAILED}
)


class TtsDispatchMode(StrEnum):
    """How a character line reaches the app's voice channel.

    `SENTENCE`: each sentence is sent the moment it closes in the writer stream —
    first audio as early as possible, at the price of a discarded repair prefix
    still being spoken. `UTTERANCE`: the whole line is sent once, after it has been
    validated and committed — nothing unspoken-for is ever voiced, first audio waits
    for the full generation. Both use the same tts-svc route; only *when* and *how
    much text per request* differ.
    """

    SENTENCE = "sentence"
    UTTERANCE = "utterance"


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
    tts_client_id: str | None = None
    committed_turn_no: int | None = None
    committed_segments: tuple[TextSegment, ...] = ()
    execution_mode: GenerationExecutionMode = GenerationExecutionMode.WORKER
    last_error_code: str | None = None
    last_error_retryable: bool | None = None
    lease_expires_at: datetime | float | None = None


@dataclass(frozen=True, slots=True)
class GenerationAttemptStart:
    job: GenerationJob
    disposition: GenerationAttemptDisposition
    accepted: TurnOutputEvent | None = None
    terminal: TurnOutputEvent | None = None


@dataclass(frozen=True, slots=True)
class PresentationJob:
    job_id: str
    run_id: str
    turn_no: int
    generation_attempt: int
    segments: tuple[TextSegment, ...]
    tts_client_id: str | None
    preset_id: str | None
    status: PresentationStatus
    attempts: int
    claim_version: int
    created_at: datetime | float | None = None


@dataclass(frozen=True, slots=True)
class TerminalDeliveryJob:
    """One terminal generation event (output_ready/failed) owed to the platform api.

    Outbox row keyed by the terminal `generation_events.event_id`. The worker pushes
    it to api-svc so the SSE relay never has to persist history itself; identity
    for the platform side is `(user_id, client_message_id)`.
    """

    event_id: int
    job_id: str
    run_id: str
    turn_no: int
    user_id: str
    client_message_id: str
    event_type: str
    generation_attempt: int
    execution_mode: GenerationExecutionMode
    payload: Mapping[str, object]
    status: TerminalDeliveryStatus
    attempts: int
    claim_version: int
    created_at: datetime | float | None = None


@dataclass(frozen=True, slots=True)
class GenerationTextCommit:
    job: GenerationJob
    sentence_events: tuple[TurnOutputEvent, ...]
    output_ready: TurnOutputEvent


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
