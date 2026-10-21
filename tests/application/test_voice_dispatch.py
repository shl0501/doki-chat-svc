"""tests/test_voice_dispatch.py — 커밋된 segments를 음성 채널로 보내는 규약."""

from __future__ import annotations

from uuid import UUID

from relationship_quest_chat.application.voice_dispatch import (
    speak_committed_segments,
    speak_final_dialogue,
)
from relationship_quest_chat.domain.turn_output import TextSegment, TtsDispatchMode
from relationship_quest_chat.ports.turn_output import EmotionContext, VoiceChannel
from tests.support.tts_fakes import FailingTts, RecordingTts

_CHANNEL = VoiceChannel(
    client_id="client-1",
    character_uid=UUID("00000000-0000-0000-0000-000000000001"),
    user_id="user-1",
    voice_id="voice-uuid",
)
_SEGMENTS = (TextSegment("segment-0", "첫 문장."), TextSegment("segment-1", "둘째 문장."))


def test_sentence_mode_sends_one_request_per_segment_in_order() -> None:
    tts = RecordingTts()
    accepted = speak_committed_segments(
        tts, channel=_CHANNEL, run_id="run-1", turn_ref="3", segments=_SEGMENTS
    )
    assert accepted == 2
    assert [(u.turn_ref, u.seq, u.segment_id, u.text) for u in tts.utterances] == [
        ("3", 0, "segment-0", "첫 문장."),
        ("3", 1, "segment-1", "둘째 문장."),
    ]


def test_utterance_mode_sends_whole_line_once() -> None:
    tts = RecordingTts()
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
        RecordingTts(), channel=None, run_id="r", turn_ref="1", segments=_SEGMENTS
    ) == 0
    assert speak_committed_segments(
        RecordingTts(), channel=_CHANNEL, run_id="r", turn_ref="1", segments=()
    ) == 0


def test_failure_never_raises_and_counts_only_accepted() -> None:
    accepted = speak_committed_segments(
        FailingTts(), channel=_CHANNEL, run_id="r", turn_ref="1", segments=_SEGMENTS
    )
    assert accepted == 0


def test_speak_final_dialogue_still_uses_final_turn_ref() -> None:
    tts = RecordingTts()
    accepted = speak_final_dialogue(
        tts, channel=_CHANNEL, run_id="run-1", dialogue="마지막 문장."
    )
    assert accepted == 1
    assert tts.utterances[0].turn_ref == "final"


def test_speak_final_dialogue_carries_the_emotion_context() -> None:
    """마지막 대사도 다른 턴처럼 감정 맥락을 싣는다 — 이 경로만 빠지면 voice-svc 가 문장만 본다."""
    tts = RecordingTts()
    context = EmotionContext(character="# 캐릭터", user="우리 사귀자.")
    speak_final_dialogue(
        tts, channel=_CHANNEL, run_id="run-1", dialogue="마지막 문장.", emotion_context=context
    )
    assert tts.utterances[0].emotion_context == context


def test_each_sentence_carries_the_emotion_context_and_the_sentences_before_it() -> None:
    tts = RecordingTts()
    context = EmotionContext(character="# 캐릭터", user="안녕?")
    speak_committed_segments(
        tts,
        channel=_CHANNEL,
        run_id="run-1",
        turn_ref="3",
        segments=_SEGMENTS,
        emotion_context=context,
    )
    assert [(u.emotion_context, u.previous) for u in tts.utterances] == [
        (context, ()),
        (context, ("첫 문장.",)),
    ]
