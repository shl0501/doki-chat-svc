"""Adapter boundaries for asynchronous turn generation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from relationship_quest_chat.domain.turn_output import (
    GenerationJob,
    TextSegment,
    tts_idempotency_key,
)


@dataclass(frozen=True, slots=True)
class AudioResult:
    audio_ref: str


@dataclass(frozen=True, slots=True)
class VideoResult:
    video_ref: str


@dataclass(frozen=True, slots=True)
class VoiceChannel:
    """Where an utterance is spoken and as whom.

    `client_id` is the app's gateway channel id (`ttsClientId`, forwarded verbatim —
    a capability, never logged). `voice_set` is the run's pinned voice-service set
    ("1-ai" 등) — the character→actor mapping's authority is the platform api, which
    resolves it before the run is created; chat-svc carries the value verbatim and
    never picks a set or emotion itself. tts-svc accepts direct `set` only (its
    contract: "성우는 set 직접 지정으로만"), so a channel without `voice_set` cannot
    speak — dispatch degrades to the caption fallback. `character_uid` / `user_id`
    remain for tracing.
    """

    client_id: str
    character_uid: UUID
    user_id: str | None = None
    voice_set: str | None = None


@dataclass(frozen=True, slots=True)
class TtsUtterance:
    """One request's worth of text for the app's voice channel — a sentence in
    `TtsDispatchMode.SENTENCE`, the whole committed line (seq 0) in `UTTERANCE`.

    `segment_id` is local correlation only (never sent to tts-svc). `turn_ref` is
    the turn number as a string, or ``"final"`` for the chapter's last line; it
    reaches tts-svc only inside `idempotency_key`.
    """

    channel: VoiceChannel
    run_id: str
    turn_ref: str
    seq: int
    segment_id: str
    text: str
    idempotency_key: str

    @classmethod
    def build(
        cls,
        *,
        channel: VoiceChannel,
        run_id: str,
        turn_ref: str,
        seq: int,
        segment_id: str,
        text: str,
    ) -> TtsUtterance:
        return cls(
            channel=channel,
            run_id=run_id,
            turn_ref=turn_ref,
            seq=seq,
            segment_id=segment_id,
            text=text,
            idempotency_key=tts_idempotency_key(run_id, turn_ref, seq, text),
        )


class TextGenerator(Protocol):
    def generate(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> tuple[TextSegment, ...]: ...

    def generate_opening(
        self,
        job: GenerationJob,
        *,
        on_sentence: Callable[[TextSegment], None] | None = None,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> tuple[TextSegment, ...]: ...


class TtsClient(Protocol):
    def speak(self, utterance: TtsUtterance) -> AudioResult: ...


class MediaClient(Protocol):
    def render_turn(
        self,
        run_id: str,
        turn_no: int,
        preset_id: str,
        character_text: str,
        *,
        history: tuple[Mapping[str, str], ...] = (),
        idempotency_key: str | None = None,
    ) -> VideoResult: ...
