from __future__ import annotations

import pytest

from relationship_quest_chat.domain.reply_suggestions import (
    REPLY_SUGGESTIONS_JSON_SCHEMA,
    REPLY_SUGGESTIONS_MAX_CHARS,
    REPLY_SUGGESTIONS_SCHEMA_VERSION,
    InvalidReplySuggestions,
    validate_based_on_turn_no,
    validate_reply_texts,
)


def test_valid_three_replies_keep_order() -> None:
    assert validate_reply_texts(
        {"replies": ["반가워요.", "여기 자주 오세요?", "편하게 이야기해요."]}
    ) == (
        "반가워요.",
        "여기 자주 오세요?",
        "편하게 이야기해요.",
    )


def test_trimmed_duplicate_is_rejected() -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["안녕하세요", " 안녕하세요 ", "반가워요"]})


def test_unicode_normalized_duplicate_is_rejected() -> None:
    # "café" (NFC) and "cafe" + combining acute (NFD) are the same text.
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["café에 가요", "cafe\u0301에 가요", "다른 말"]})


def test_trimmed_text_is_returned_normalized_by_stripping_only() -> None:
    assert validate_reply_texts({"replies": ["  하나  ", "둘", "셋"]}) == ("하나", "둘", "셋")


@pytest.mark.parametrize(
    "payload",
    [
        {"replies": ["하나", "둘"]},
        {"replies": ["하나", "둘", "셋", "넷"]},
        {"replies": []},
    ],
)
def test_wrong_candidate_count_is_rejected(payload: object) -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts(payload)


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_blank_after_trim_is_rejected(blank: str) -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["하나", blank, "셋"]})


def test_eighty_one_characters_is_rejected() -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["가" * 81, "둘", "셋"]})


def test_exactly_eighty_characters_is_accepted() -> None:
    longest = "가" * REPLY_SUGGESTIONS_MAX_CHARS
    assert validate_reply_texts({"replies": [longest, "둘", "셋"]})[0] == longest


def test_newline_inside_text_is_rejected() -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["하나\n둘", "셋", "넷"]})


@pytest.mark.parametrize("control", ["\u0000", "\u200b", "\u0007"])
def test_control_characters_are_rejected(control: str) -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": [f"하나{control}", "둘", "셋"]})


@pytest.mark.parametrize(
    "payload",
    [
        '{"replies":["하나","둘","셋"]}',
        ["하나", "둘", "셋"],
        None,
        0,
    ],
)
def test_non_object_root_is_rejected(payload: object) -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts(payload)


def test_missing_replies_key_is_rejected() -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({})


def test_unknown_root_field_is_rejected() -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["하나", "둘", "셋"], "reasonCode": "LEAK"})


def test_unknown_field_alone_is_rejected() -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"suggestions": ["하나", "둘", "셋"]})


@pytest.mark.parametrize("bad", [None, 1, True, {"text": "하나"}, ["하나"]])
def test_non_string_candidate_is_rejected(bad: object) -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": ["하나", bad, "셋"]})


def test_schema_routes_the_adapter_to_three_capped_strings() -> None:
    assert REPLY_SUGGESTIONS_SCHEMA_VERSION == "reply-suggestions-v1"
    replies = REPLY_SUGGESTIONS_JSON_SCHEMA["properties"]["replies"]
    assert REPLY_SUGGESTIONS_JSON_SCHEMA["additionalProperties"] is False
    assert REPLY_SUGGESTIONS_JSON_SCHEMA["required"] == ["replies"]
    assert replies["minItems"] == 3
    assert replies["maxItems"] == 3
    assert replies["items"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": REPLY_SUGGESTIONS_MAX_CHARS,
    }


@pytest.mark.parametrize(("value", "expected"), [(0, 0), (1, 1), (7, 7), (10_000, 10_000)])
def test_nonnegative_turn_numbers_are_accepted(value: object, expected: int) -> None:
    assert validate_based_on_turn_no(value) == expected


@pytest.mark.parametrize(
    "value",
    [-1, -100, True, False, 0.0, 1.5, "0", "1", None, [0], {"value": 0}],
)
def test_invalid_based_on_turn_no_is_rejected(value: object) -> None:
    with pytest.raises(InvalidReplySuggestions):
        validate_based_on_turn_no(value)


@pytest.mark.parametrize("value", [2**31, 2**63])
def test_turn_number_must_fit_storage_integer(value):
    with pytest.raises(InvalidReplySuggestions):
        validate_based_on_turn_no(value)


@pytest.mark.parametrize("text", ["\nhello", "hello\n", "hi\u2028there", "hi\u2029there"])
def test_raw_newlines_cannot_disappear_during_trimming(text):
    with pytest.raises(InvalidReplySuggestions):
        validate_reply_texts({"replies": [text, "둘", "셋"]})
