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

#: CJK full-width terminals (Chinese/Cantonese/Japanese) end a sentence without a
#: following space, so they split on their own. A run such as "？！" stays together.
_FULLWIDTH_TERMINALS = "。！？"
#: Closing brackets/quotes that belong to the sentence they close (「你好。」).
_CJK_CLOSERS = "」』）】”’"
_CJK_CHAR = r"\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff"
_SENTENCE_SPLIT = re.compile(
    rf"(?<=[.!?…~।॥\n])\s+"
    rf"|(?<=[{_FULLWIDTH_TERMINALS}])(?![{_FULLWIDTH_TERMINALS}!?{_CJK_CLOSERS}])\s*"
    rf"|(?<=[{_FULLWIDTH_TERMINALS}][{_CJK_CLOSERS}])(?![{_CJK_CLOSERS}])\s*"
    # A half-width terminal typed straight before a Han/kana character (你好呀!我嚟緊).
    rf"|(?<=[!?])(?=[{_CJK_CHAR}])"
)
_MIN_TTS_CHARS = 4


def generation_user_text_equal(left: str, right: str) -> bool:
    """Canonical idempotency comparison used before and inside attempt creation."""

    return " ".join(left.split()) == " ".join(right.split())


GENERATION_USER_TEXT_FINGERPRINT_PATTERN = r"^[0-9a-f]{64}$"


def generation_user_text_fingerprint(text: str) -> str:
    """The message identity Platform API keeps instead of the raw text.

    Same whitespace canonicalization as `generation_user_text_equal`, then SHA-256.
    Platform API computes the identical value, so a caller holding only this digest
    can still name the message.
    """

    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()


def generation_same_message(
    stored_text: str,
    stored_fingerprint: str | None,
    *,
    text: str | None = None,
    fingerprint: str | None = None,
) -> bool:
    """Whether an incoming message (raw text or fingerprint) is the stored job's message.

    A stored fingerprint is authoritative because a fingerprint-only job keeps an
    empty `user_text`. Older rows have no fingerprint and compare by text as before.
    """

    if (text is None) == (fingerprint is None):
        raise ValueError("exactly one of text or fingerprint is required")
    if fingerprint is None and stored_fingerprint is None:
        return generation_user_text_equal(stored_text, text or "")
    incoming = (
        fingerprint if fingerprint is not None else generation_user_text_fingerprint(text or "")
    )
    stored = (
        stored_fingerprint
        if stored_fingerprint is not None
        else generation_user_text_fingerprint(stored_text)
    )
    return incoming == stored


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
        candidate = _join_fragments(pending, part) if pending else part
        if len(candidate) < _MIN_TTS_CHARS:
            pending = candidate
            continue
        merged.append(candidate)
        pending = ""
    if pending:
        if merged:
            merged[-1] = _join_fragments(merged[-1], pending)
        else:
            merged.append(pending)
    return tuple(merged)


def _join_fragments(left: str, right: str) -> str:
    """Re-join split fragments; CJK sentences carry no space after a full-width terminal."""

    no_space = left.endswith(tuple(_FULLWIDTH_TERMINALS + _CJK_CLOSERS)) or (
        left.endswith(("!", "?")) and re.match(rf"[{_CJK_CHAR}]", right) is not None
    )
    separator = "" if no_space else " "
    return f"{left}{separator}{right}".strip()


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


class GenerationAttemptDisposition(StrEnum):
    STARTED = "STARTED"
    READY_REPLAY = "READY_REPLAY"
    #: 준비된 첫 마디(생성 시도 없이 `output_ready` 하나가 terminal)를 **이 회선에 읽어 줘야** 한다.
    #: 두 경우다 — 저작(pin)된 첫 마디를 지금 커밋했을 때, 그리고 준비된 첫 마디를 **새 회선**
    #: (`tts_client_id` 가 바뀜 = 다음 통화)이 다시 열었을 때. 같은 회선의 재요청은 READY_REPLAY 로
    #: 텍스트만 재전송한다 — 재시도로 첫 마디가 두 번 나면 안 된다.
    READY_SPEAK = "READY_SPEAK"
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
    #: `generation_user_text_fingerprint` of the message. None on rows created before
    #: the column existed; a fingerprint-only fenced job has this and `user_text == ""`.
    user_text_fingerprint: str | None = None

    def same_message(self, *, text: str | None = None, fingerprint: str | None = None) -> bool:
        return generation_same_message(
            self.user_text, self.user_text_fingerprint, text=text, fingerprint=fingerprint
        )

    def message_fingerprint(self) -> str | None:
        """The fingerprint a reader compares against; None for the turn-0 opening."""
        if self.turn_no == 0:
            return None
        return self.user_text_fingerprint or generation_user_text_fingerprint(self.user_text)


#: A fenced attempt: closed as failed without ever being admitted. Retryable, so the
#: same clientMessageId can still be admitted as the next attempt.
GENERATION_NOT_ADMITTED = "GENERATION_NOT_ADMITTED"


@dataclass(frozen=True, slots=True)
class GenerationAttemptStart:
    job: GenerationJob
    disposition: GenerationAttemptDisposition
    accepted: TurnOutputEvent | None = None
    terminal: TurnOutputEvent | None = None


@dataclass(frozen=True, slots=True)
class GenerationResultSnapshot:
    """One message's generation job and terminal event from one repository snapshot."""

    job: GenerationJob
    terminal: TurnOutputEvent | None


@dataclass(frozen=True, slots=True)
class GenerationTextCommit:
    job: GenerationJob
    sentence_events: tuple[TurnOutputEvent, ...]
    output_ready: TurnOutputEvent


@dataclass(frozen=True, slots=True)
class TurnOutputEvent:
    event_id: int
    job_id: str
    run_id: str
    turn_no: int
    event_type: str
    payload: Mapping[str, object]
    created_at: datetime | float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", cast(Mapping[str, object], _freeze_json(self.payload)))
