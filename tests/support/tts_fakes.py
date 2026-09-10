"""Voice channel doubles: a recording TTS client and one that always fails."""

from __future__ import annotations

from dataclasses import dataclass, field

from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance


@dataclass
class RecordingTts:
    """Records every utterance; `fail_seq` raises on that seq, `ref_format` shapes the ref."""

    utterances: list[TtsUtterance] = field(default_factory=list)
    fail_seq: int | None = None
    ref_format: str = "audio/{segment_id}"

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        if self.fail_seq is not None and utterance.seq == self.fail_seq:
            raise RuntimeError("tts down")
        self.utterances.append(utterance)
        return AudioResult(
            self.ref_format.format(
                segment_id=utterance.segment_id, idempotency_key=utterance.idempotency_key
            )
        )


class FailingTts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        raise RuntimeError("tts unavailable")
