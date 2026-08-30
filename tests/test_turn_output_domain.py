from dataclasses import FrozenInstanceError
from uuid import UUID

import pytest

from relationship_quest_chat.domain.turn_output import (
    GenerationStatus,
    TextSegment,
    TurnOutput,
    TurnOutputEvent,
    public_generation_status,
    segment_dialogue,
)


def test_public_generation_status_folds_in_flight_values() -> None:
    """Catch a public surface that leaks PENDING or TEXT_COMMITTED."""
    for status in (
        GenerationStatus.PENDING,
        GenerationStatus.GENERATING_TEXT,
        GenerationStatus.TEXT_COMMITTED,
        GenerationStatus.PREPARING_TURN_OUTPUT,
        "PENDING",
    ):
        assert public_generation_status(status) == "GENERATING"


def test_public_generation_status_keeps_terminal_values() -> None:
    assert public_generation_status(GenerationStatus.READY) == "READY"
    assert public_generation_status(GenerationStatus.FAILED) == "FAILED"
    assert public_generation_status("READY") == "READY"


def test_segment_dialogue_keeps_punctuation_and_merges_tiny_fragments() -> None:
    """Catch TTS over-splitting short acknowledgements into their own synthesis calls."""
    assert segment_dialogue("반가워요. 네. 오늘 날씨 좋네요.") == (
        "반가워요.",
        "네. 오늘 날씨 좋네요.",
    )


def test_ready_output_keeps_text_when_audio_and_video_fallback() -> None:
    """Catch a ready output that loses its playable text fallback."""
    output = TurnOutput.ready(
        run_id="run_1",
        turn_no=1,
        segments=(TextSegment("s1", "안녕"),),
        audio_refs=(None,),
        preset_ref="preset/cafe",
        video_ref=None,
    )

    assert output.audio_fallback is True
    assert output.presentation_ref == "preset/cafe"


def test_ready_output_rejects_empty_text_segments() -> None:
    """Catch a ready output that exposes an unusable blank dialogue segment."""
    with pytest.raises(ValueError, match="segments"):
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", ""),),
            audio_refs=(None,),
            preset_ref="preset/cafe",
            video_ref=None,
        )


def test_ready_output_requires_a_video_or_static_preset() -> None:
    """Catch a ready output with no presentation asset for the client."""
    with pytest.raises(ValueError, match="video_ref or preset_ref"):
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "안녕"),),
            audio_refs=("audio/s1",),
            preset_ref=None,
            video_ref=None,
        )


def test_ready_output_requires_one_audio_ref_per_text_segment() -> None:
    """Catch output records whose audio ordering cannot align with their text."""
    with pytest.raises(ValueError, match="audio_refs"):
        TurnOutput.ready(
            run_id="run_1",
            turn_no=1,
            segments=(TextSegment("s1", "안녕"),),
            audio_refs=(),
            preset_ref="preset/cafe",
            video_ref=None,
        )


def test_ready_output_is_immutable() -> None:
    """Catch mutable durable output records after they have been finalized."""
    output = TurnOutput.ready(
        run_id="run_1",
        turn_no=1,
        segments=(TextSegment("s1", "안녕"),),
        audio_refs=("audio/s1",),
        preset_ref="preset/cafe",
        video_ref="video/1",
    )

    with pytest.raises(FrozenInstanceError):
        output.video_ref = "video/2"  # type: ignore[misc]


def test_event_payload_is_copied_and_immutable() -> None:
    """Catch events whose persisted payload changes after construction."""
    source_payload = {"turnOutputId": "output_1"}
    event = TurnOutputEvent(
        event_id=1,
        job_id="job_1",
        run_id="run_1",
        turn_no=1,
        event_type="output_ready",
        payload=source_payload,
    )

    source_payload["turnOutputId"] = "output_2"

    assert event.payload == {"turnOutputId": "output_1"}
    with pytest.raises(TypeError):
        event.payload["turnOutputId"] = "output_3"  # type: ignore[index]


def test_event_payload_freezes_nested_json_values() -> None:
    """Catch event snapshots that retain mutable nested JSON containers."""
    source_payload = {"segments": [{"text": "안녕"}]}
    event = TurnOutputEvent(
        event_id=1,
        job_id="job_1",
        run_id="run_1",
        turn_no=1,
        event_type="output_ready",
        payload=source_payload,
    )

    source_payload["segments"][0]["text"] = "변경됨"

    segments = event.payload["segments"]
    assert segments[0]["text"] == "안녕"  # type: ignore[index]
    with pytest.raises(TypeError):
        segments[0]["text"] = "변경됨"  # type: ignore[index]


def test_tts_idempotency_key_is_stable_for_same_sentence_and_differs_by_text() -> None:
    """Catch a key that ignores content (repair sentence deduped away) or that
    changes on whitespace alone (reclaim resend not deduped)."""
    from relationship_quest_chat.domain.turn_output import tts_idempotency_key

    key = tts_idempotency_key("run_1", "3", 0, "반가워요.  오늘 좋네요.")
    assert key.startswith("rqc:run_1:3:0:")
    assert len(key.rsplit(":", 1)[1]) == 12
    assert key == tts_idempotency_key("run_1", "3", 0, "반가워요. 오늘 좋네요.")
    assert key != tts_idempotency_key("run_1", "3", 0, "반가워요. 오늘 흐리네요.")
    assert key != tts_idempotency_key("run_1", "3", 1, "반가워요. 오늘 좋네요.")
    assert key != tts_idempotency_key("run_1", "final", 0, "반가워요. 오늘 좋네요.")


def test_tts_utterance_build_fills_the_key_from_its_own_fields() -> None:
    from relationship_quest_chat.domain.turn_output import tts_idempotency_key
    from relationship_quest_chat.ports.turn_output import TtsUtterance, VoiceChannel

    channel = VoiceChannel(
        client_id="cl_1",
        character_uid=UUID("11111111-1111-4111-8111-111111111111"),
        user_id="user_1",
    )
    utterance = TtsUtterance.build(
        channel=channel,
        run_id="run_1",
        turn_ref="final",
        seq=2,
        segment_id="final-2",
        text="그럼 다음에 봐요.",
    )

    assert utterance.channel == channel
    assert utterance.turn_ref == "final"
    assert utterance.seq == 2
    assert utterance.segment_id == "final-2"
    assert utterance.idempotency_key == tts_idempotency_key(
        "run_1", "final", 2, "그럼 다음에 봐요."
    )
