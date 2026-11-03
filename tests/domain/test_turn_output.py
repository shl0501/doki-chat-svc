import hashlib
from uuid import UUID

import pytest

from relationship_quest_chat.domain.turn_output import (
    GenerationJob,
    GenerationStatus,
    TurnOutputEvent,
    generation_same_message,
    generation_user_text_fingerprint,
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


def test_segment_dialogue_splits_full_width_terminals_without_spaces() -> None:
    """Catch Cantonese/Japanese replies reaching TTS as one unsplit block."""
    assert segment_dialogue("係咩？我都唔知。你食咗飯未呀？") == (
        "係咩？我都唔知。",
        "你食咗飯未呀？",
    )
    assert segment_dialogue("そうなんだ。じゃあ、また明日ね！") == (
        "そうなんだ。",
        "じゃあ、また明日ね！",
    )


def test_segment_dialogue_keeps_full_width_terminal_runs_together() -> None:
    """Catch a "？！" run being cut in half or re-joined with an inserted space."""
    assert segment_dialogue("你真係咁講？！我唔信呀。") == ("你真係咁講？！", "我唔信呀。")
    assert segment_dialogue("你真係咁講？!我唔信呀。") == ("你真係咁講？!", "我唔信呀。")


def test_segment_dialogue_keeps_closing_bracket_with_its_sentence() -> None:
    """Catch 」 being voiced at the start of the next sentence."""
    assert segment_dialogue("佢話：「你好。」我就走咗。") == ("佢話：「你好。」", "我就走咗。")


def test_segment_dialogue_splits_half_width_terminal_before_han() -> None:
    """Catch half-width !/? typed between Cantonese sentences leaving one TTS block."""
    assert segment_dialogue("你好呀!我嚟緊呀。") == ("你好呀!", "我嚟緊呀。")


def test_segment_dialogue_keeps_ellipsis_and_wave_dash_inside_cantonese() -> None:
    assert segment_dialogue("好啦……我諗下先。") == ("好啦……我諗下先。",)
    assert segment_dialogue("你好呀～我係瑞妍。") == ("你好呀～我係瑞妍。",)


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


def test_hindi_danda_separates_committed_tts_sentences() -> None:
    assert segment_dialogue("आपसे मिलकर अच्छा लगा। आज का दिन कैसा रहा?") == (
        "आपसे मिलकर अच्छा लगा।", "आज का दिन कैसा रहा?"
    )


def test_user_text_fingerprint_matches_platform_canonicalization() -> None:
    # Platform API: sha256(" ".join(text.split()).encode()).hexdigest()
    expected = hashlib.sha256("안녕 하세요".encode()).hexdigest()
    assert generation_user_text_fingerprint("  안녕\n\t하세요 ") == expected


def test_same_message_prefers_stored_fingerprint_and_falls_back_to_text() -> None:
    fingerprint = generation_user_text_fingerprint("안녕 하세요")
    # A fingerprint-only job keeps an empty text; the fingerprint decides.
    assert generation_same_message("", fingerprint, text="안녕   하세요")
    assert generation_same_message("", fingerprint, fingerprint=fingerprint)
    assert not generation_same_message("", fingerprint, text="다른 말")
    # Rows from before the fingerprint column compare by text, or by its digest.
    assert generation_same_message("안녕 하세요", None, text=" 안녕 하세요")
    assert generation_same_message("안녕 하세요", None, fingerprint=fingerprint)
    assert not generation_same_message("안녕 하세요", None, text="안녕하세요")
    with pytest.raises(ValueError):
        generation_same_message("x", None)
    with pytest.raises(ValueError):
        generation_same_message("x", None, text="x", fingerprint=fingerprint)


def test_job_message_fingerprint_is_absent_for_the_opening() -> None:
    message = GenerationJob("gen", "run", 1, "m", "안녕")
    opening = GenerationJob("gen0", "run", 0, "o", "")
    assert message.message_fingerprint() == generation_user_text_fingerprint("안녕")
    assert opening.message_fingerprint() is None
