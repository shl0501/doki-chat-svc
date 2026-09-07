"""Pinned source-selection policy for short spoken character dialogue."""

from __future__ import annotations

import re
from dataclasses import dataclass

SPEECH_EDIT_SCHEMA_VERSION = "character-dialogue-selection-v1"
SPEECH_EDIT_PROMPT_VERSION = "spoken-dialogue-selection-v1"

_SPEECH_LEVEL_NEGOTIATION = re.compile(r"(?:말(?:을)?\s*놓|존댓말|반말)")
_DIRECT_NEGATIVE_IMPERATIVE = re.compile(
    r"(?:지(?:는)?\s*(?:마(?:세요)?|말아\s*(?:줘(?:요)?|주세요)))(?!\w)"
)

_POLICY_FIELDS = frozenset(
    {
        "instruction",
        "targetSentenceCount",
        "targetCharacters",
        "maxSentenceCount",
        "maxCharacters",
    }
)


@dataclass(frozen=True, slots=True)
class SpeechEditPolicy:
    instruction: str
    target_sentence_count: int
    target_characters: int
    max_sentence_count: int
    max_characters: int

    def should_edit(self, draft: str) -> bool:
        return (
            count_spoken_sentences(draft) > self.target_sentence_count
            or len(draft) > self.target_characters
        )


@dataclass(frozen=True, slots=True)
class SpeechEditValidationIssue:
    code: str
    path: str
    message: str


class SpeechEditValidationError(ValueError):
    def __init__(self, *issues: SpeechEditValidationIssue) -> None:
        self.issues = issues
        self.codes = tuple(issue.code for issue in issues)
        super().__init__(", ".join(self.codes))


def parse_speech_edit_policy(payload: object) -> SpeechEditPolicy:
    if not isinstance(payload, dict):
        raise ValueError("speechEdit must be an object")
    actual = frozenset(payload)
    if actual != _POLICY_FIELDS:
        raise ValueError(
            "speechEdit fields differ; "
            f"missing={sorted(_POLICY_FIELDS - actual)}, "
            f"unknown={sorted(actual - _POLICY_FIELDS)}"
        )
    instruction = payload["instruction"]
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError("speechEdit.instruction must be non-empty text")
    for key in (
        "targetSentenceCount",
        "targetCharacters",
        "maxSentenceCount",
        "maxCharacters",
    ):
        value = payload[key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"speechEdit.{key} must be an integer")
        if value <= 0:
            raise ValueError(f"speechEdit.{key} must be positive")
    if payload["targetSentenceCount"] > payload["maxSentenceCount"]:
        raise ValueError("speechEdit target sentence count exceeds maximum")
    if payload["targetCharacters"] > payload["maxCharacters"]:
        raise ValueError("speechEdit target characters exceeds maximum")
    if payload["maxSentenceCount"] > 4:
        raise ValueError("speechEdit.maxSentenceCount exceeds application ceiling 4")
    if payload["maxCharacters"] > 400:
        raise ValueError("speechEdit.maxCharacters exceeds application ceiling 400")
    return SpeechEditPolicy(
        instruction=instruction,
        target_sentence_count=payload["targetSentenceCount"],
        target_characters=payload["targetCharacters"],
        max_sentence_count=payload["maxSentenceCount"],
        max_characters=payload["maxCharacters"],
    )


def count_spoken_sentences(text: str) -> int:
    """Count with the same conservative boundaries used for source selection."""

    return len(split_spoken_sentences(text))


def split_spoken_sentences(text: str) -> tuple[str, ...]:
    """Split spoken text while retaining every selected source sentence verbatim.

    A single non-decimal period, an exclamation/question run, or a newline ends a
    sentence. ASCII and Unicode ellipses remain pauses. Surrounding inter-sentence
    whitespace is discarded because selected sentences are later joined by one space.
    """

    if not isinstance(text, str) or not text.strip():
        return ()
    sentences: list[str] = []
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in "\r\n":
            boundary_end = index + 1
            while boundary_end < len(text) and text[boundary_end] in "\r\n":
                boundary_end += 1
            _append_source_sentence(sentences, text[start:index])
            start = boundary_end
            index = boundary_end
            continue
        if char == ".":
            run_end = index + 1
            while run_end < len(text) and text[run_end] == ".":
                run_end += 1
            is_decimal = (
                run_end == index + 1
                and index > 0
                and run_end < len(text)
                and text[index - 1].isdigit()
                and text[run_end].isdigit()
            )
            if not is_decimal and run_end == index + 1:
                boundary_end = _include_closing_quotes(text, run_end)
                _append_source_sentence(sentences, text[start:boundary_end])
                start = boundary_end
                index = boundary_end
                continue
            index = run_end
            continue
        if char in "!?":
            run_end = index + 1
            while run_end < len(text) and text[run_end] in "!?":
                run_end += 1
            boundary_end = _include_closing_quotes(text, run_end)
            _append_source_sentence(sentences, text[start:boundary_end])
            start = boundary_end
            index = boundary_end
            continue
        index += 1
    _append_source_sentence(sentences, text[start:])
    return tuple(sentences)


def _append_source_sentence(sentences: list[str], source: str) -> None:
    sentence = source.strip()
    if sentence:
        sentences.append(sentence)


def _include_closing_quotes(text: str, index: int) -> int:
    while index < len(text) and text[index] in "\"'”’":
        index += 1
    return index


def required_speech_level_sentence_ids(source_sentences: tuple[str, ...]) -> tuple[int, ...]:
    """Return IDs carrying protected speech-level or negative-imperative boundaries."""

    return tuple(
        index
        for index, sentence in enumerate(source_sentences, start=1)
        if _SPEECH_LEVEL_NEGOTIATION.search(sentence)
        or _DIRECT_NEGATIVE_IMPERATIVE.search(sentence)
    )


def speech_selection_response_schema(
    source_sentences: tuple[str, ...], policy: SpeechEditPolicy
) -> dict[str, object]:
    """Build a native structured-output schema limited to actual source IDs."""

    if not source_sentences:
        raise ValueError("speech selection requires at least one source sentence")
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["sentence_ids"],
        "properties": {
            "sentence_ids": {
                "type": "array",
                "minItems": 1,
                "maxItems": policy.max_sentence_count,
                "items": {
                    "type": "integer",
                    "enum": list(range(1, len(source_sentences) + 1)),
                },
            }
        },
    }


def validate_speech_selection_payload(
    payload: object,
    *,
    policy: SpeechEditPolicy,
    source_sentences: tuple[str, ...],
    required_sentence_ids: tuple[int, ...],
) -> str:
    if not isinstance(payload, dict) or frozenset(payload) != {"sentence_ids"}:
        raise SpeechEditValidationError(
            SpeechEditValidationIssue(
                "SPEECH_SELECTION_FIELDS_DIFFER",
                "$",
                "root must contain only sentence_ids",
            )
        )
    sentence_ids = payload["sentence_ids"]
    if (
        not isinstance(sentence_ids, list)
        or not 1 <= len(sentence_ids) <= policy.max_sentence_count
    ):
        raise SpeechEditValidationError(
            SpeechEditValidationIssue(
                "SPEECH_SELECTION_ID_COUNT_INVALID",
                "$.sentence_ids",
                f"must contain 1-{policy.max_sentence_count} IDs",
            )
        )
    for index, sentence_id in enumerate(sentence_ids):
        if type(sentence_id) is not int:
            raise SpeechEditValidationError(
                SpeechEditValidationIssue(
                    "SPEECH_SELECTION_ID_INVALID",
                    f"$.sentence_ids[{index}]",
                    "must be a plain integer",
                )
            )
    if sentence_ids != sorted(set(sentence_ids)):
        raise SpeechEditValidationError(
            SpeechEditValidationIssue(
                "SPEECH_SELECTION_IDS_NOT_UNIQUE_ASCENDING",
                "$.sentence_ids",
                "IDs must be unique and ascending",
            )
        )
    invalid_ids = [
        sentence_id
        for sentence_id in sentence_ids
        if sentence_id < 1 or sentence_id > len(source_sentences)
    ]
    if invalid_ids:
        raise SpeechEditValidationError(
            SpeechEditValidationIssue(
                "SPEECH_SELECTION_ID_UNKNOWN",
                "$.sentence_ids",
                f"unknown source IDs: {invalid_ids}",
            )
        )
    missing_required = sorted(set(required_sentence_ids) - set(sentence_ids))
    if missing_required:
        raise SpeechEditValidationError(
            SpeechEditValidationIssue(
                "SPEECH_SELECTION_REQUIRED_ID_MISSING",
                "$.sentence_ids",
                f"required source IDs missing: {missing_required}",
            )
        )
    result = " ".join(source_sentences[sentence_id - 1] for sentence_id in sentence_ids)
    actual_sentence_count = count_spoken_sentences(result)
    if actual_sentence_count > policy.max_sentence_count:
        raise SpeechEditValidationError(
            SpeechEditValidationIssue(
                "SPEECH_SELECTION_SENTENCE_COUNT_EXCEEDED",
                "$.sentence_ids",
                f"selected dialogue has {actual_sentence_count} sentences",
            )
        )
    if len(result) > policy.max_characters:
        raise SpeechEditValidationError(
            SpeechEditValidationIssue(
                "SPEECH_SELECTION_CHARACTERS_EXCEEDED",
                "$.sentence_ids",
                f"selected dialogue exceeds {policy.max_characters} characters",
            )
        )
    for index, sentence_id in enumerate(sentence_ids):
        if count_spoken_sentences(source_sentences[sentence_id - 1]) != 1:
            raise SpeechEditValidationError(
                SpeechEditValidationIssue(
                    "SPEECH_SELECTION_SOURCE_SENTENCE_INVALID",
                    f"$.sentence_ids[{index}]",
                    "selected source item must contain exactly one sentence",
                )
            )
    return result


__all__ = [
    "SPEECH_EDIT_PROMPT_VERSION",
    "SPEECH_EDIT_SCHEMA_VERSION",
    "SpeechEditPolicy",
    "SpeechEditValidationError",
    "SpeechEditValidationIssue",
    "count_spoken_sentences",
    "parse_speech_edit_policy",
    "required_speech_level_sentence_ids",
    "speech_selection_response_schema",
    "split_spoken_sentences",
    "validate_speech_selection_payload",
]
