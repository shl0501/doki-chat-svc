"""Adapter boundaries for asynchronous turn generation."""

from __future__ import annotations

from collections.abc import Callable, Sequence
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
class VoiceChannel:
    """Where an utterance is spoken and as whom.

    `client_id` is the app's gateway channel id (`ttsClientId`, forwarded verbatim —
    a capability, never logged). `voice_id` is the run's pinned canonical Voice
    UUID — the character→voice mapping's authority is the platform api, which pins
    it before the run is created, and chat-svc carries the value verbatim and never
    picks a voice or emotion itself. It is sent on the wire under the same name;
    voice-service accepts neither voice names nor legacy set aliases, so a channel
    without `voice_id` cannot speak — dispatch degrades to the caption fallback.
    `character_uid` / `user_id` remain for tracing.
    """

    client_id: str
    character_uid: UUID
    user_id: str | None = None
    voice_id: str | None = None


@dataclass(frozen=True, slots=True)
class EmotionContext:
    """음성 감정 분류(voice-svc jev)가 문장의 속뜻을 읽도록 함께 보내는 맥락.

    `character` 는 대답 생성 프롬프트에 들어가는 캐릭터 설정 글 그대로, `user` 는 이번 턴에
    유저가 한 말이다. 같은 턴의 앞 문장은 `TtsUtterance.previous` 가 따로 든다.
    2026-10-20 60문장 시험: 문장만 72% → 설정 전체 + 직전 대화 90%, 응답 시간은 같음(0.19s).
    """

    character: str
    user: str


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
    emotion_context: EmotionContext | None = None
    # 같은 턴에서 이 문장보다 먼저 보낸 문장들(재생 순서). 감정 분류의 맥락일 뿐 발화하지 않는다.
    previous: tuple[str, ...] = ()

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
        emotion_context: EmotionContext | None = None,
        previous: Sequence[str] = (),
    ) -> TtsUtterance:
        return cls(
            channel=channel,
            run_id=run_id,
            turn_ref=turn_ref,
            seq=seq,
            segment_id=segment_id,
            text=text,
            idempotency_key=tts_idempotency_key(run_id, turn_ref, seq, text),
            emotion_context=emotion_context,
            previous=tuple(previous),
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
