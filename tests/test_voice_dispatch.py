"""tests/test_voice_dispatch.py — 커밋된 segments를 음성 채널로 보내는 규약."""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from relationship_quest_chat.application.voice_dispatch import (
    speak_committed_segments,
    speak_final_dialogue,
)
from relationship_quest_chat.domain.turn_output import TextSegment, TtsDispatchMode
from relationship_quest_chat.ports.turn_output import AudioResult, TtsUtterance, VoiceChannel

_CHANNEL = VoiceChannel(
    client_id="client-1",
    character_uid=UUID("00000000-0000-0000-0000-000000000001"),
    user_id="user-1",
    voice_set="voice-uuid",
)
_SEGMENTS = (TextSegment("segment-0", "첫 문장."), TextSegment("segment-1", "둘째 문장."))


@dataclass
class _RecordingTts:
    utterances: list[TtsUtterance] = field(default_factory=list)

    def speak(self, utterance: TtsUtterance) -> AudioResult:
        self.utterances.append(utterance)
        return AudioResult(f"audio/{utterance.segment_id}")


class _FailingTts:
    def speak(self, utterance: TtsUtterance) -> AudioResult:
        raise RuntimeError("tts unavailable")


def test_sentence_mode_sends_one_request_per_segment_in_order() -> None:
    tts = _RecordingTts()
    accepted = speak_committed_segments(
        tts, channel=_CHANNEL, run_id="run-1", turn_ref="3", segments=_SEGMENTS
    )
    assert accepted == 2
    assert [(u.turn_ref, u.seq, u.segment_id, u.text) for u in tts.utterances] == [
        ("3", 0, "segment-0", "첫 문장."),
        ("3", 1, "segment-1", "둘째 문장."),
    ]


def test_utterance_mode_sends_whole_line_once() -> None:
    tts = _RecordingTts()
    accepted = speak_committed_segments(
        tts,
        channel=_CHANNEL,
        run_id="run-1",
        turn_ref="3",
        segments=_SEGMENTS,
        mode=TtsDispatchMode.UTTERANCE,
    )
    assert accepted == 1
    assert tts.utterances[0].seq == 0
    assert tts.utterances[0].segment_id == "utterance"
    assert tts.utterances[0].text == "첫 문장.\n둘째 문장."


def test_no_client_or_channel_or_segments_returns_zero() -> None:
    assert speak_committed_segments(
        None, channel=_CHANNEL, run_id="r", turn_ref="1", segments=_SEGMENTS
    ) == 0
    assert speak_committed_segments(
        _RecordingTts(), channel=None, run_id="r", turn_ref="1", segments=_SEGMENTS
    ) == 0
    assert speak_committed_segments(
        _RecordingTts(), channel=_CHANNEL, run_id="r", turn_ref="1", segments=()
    ) == 0


def test_failure_never_raises_and_counts_only_accepted() -> None:
    accepted = speak_committed_segments(
        _FailingTts(), channel=_CHANNEL, run_id="r", turn_ref="1", segments=_SEGMENTS
    )
    assert accepted == 0


def test_speak_final_dialogue_still_uses_final_turn_ref() -> None:
    tts = _RecordingTts()
    accepted = speak_final_dialogue(
        tts, channel=_CHANNEL, run_id="run-1", dialogue="마지막 문장."
    )
    assert accepted == 1
    assert tts.utterances[0].turn_ref == "final"
