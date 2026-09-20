"""Output contract for one reply-suggestion set (design section 4).

The provider's native structured output is only a transport envelope here. This module
owns the JSON schema handed to the model and the validator the application layer calls
on the decoded payload, so exactly three short, distinct user drafts survive and nothing
else. It also pins the based-on turn addressing shared by the internal and public APIs:
0 is the authored opening, and N is the committed character response for user turn N.
Safety-policy assessment is a separate application concern (design section 4).
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

REPLY_SUGGESTIONS_SCHEMA_VERSION = "reply-suggestions-v1"
REPLY_SUGGESTIONS_COUNT = 3
REPLY_SUGGESTIONS_MIN_CHARS = 1
REPLY_SUGGESTIONS_MAX_CHARS = 80

type ReplySuggestionTexts = tuple[str, str, str]

_ALLOWED_ROOT_FIELDS = frozenset({"replies"})
# Cc: control, Cf: format (zero-width joiners/spaces), Cs: surrogate halves. Each one
# breaks a single-line input-draft contract, so none of them may reach the wire.
_REJECTED_CHARACTER_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})

REPLY_SUGGESTIONS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["replies"],
    "properties": {
        "replies": {
            "type": "array",
            "minItems": REPLY_SUGGESTIONS_COUNT,
            "maxItems": REPLY_SUGGESTIONS_COUNT,
            "items": {
                "type": "string",
                "minLength": REPLY_SUGGESTIONS_MIN_CHARS,
                "maxLength": REPLY_SUGGESTIONS_MAX_CHARS,
            },
        }
    },
}

# The pinned model config hands this schema to the model. The task 2 prompt renderer
# imports REPLY_SUGGESTIONS_SCHEMA; the JSON name stays as an explicit wire alias.
REPLY_SUGGESTIONS_JSON_SCHEMA = REPLY_SUGGESTIONS_SCHEMA


class InvalidReplySuggestions(ValueError):
    """The provider payload does not satisfy the reply-suggestions contract."""


@dataclass(frozen=True, slots=True)
class ReplySuggestionSet:
    """The validated, trimmed three drafts for one based-on turn."""

    texts: ReplySuggestionTexts

    @classmethod
    def from_payload(cls, payload: object) -> ReplySuggestionSet:
        return cls(texts=validate_reply_texts(payload))


def validate_reply_texts(payload: object) -> ReplySuggestionTexts:
    """Return the three trimmed drafts, or raise InvalidReplySuggestions.

    Rejects a non-object root, unknown or missing root fields, a non-array 'replies',
    any count other than three, non-string items, blanks after trimming, over-length or
    control-bearing text, and candidates that duplicate each other after Unicode
    normalization.
    """

    if not isinstance(payload, dict):
        raise InvalidReplySuggestions("reply suggestions payload must be a JSON object")
    unknown = sorted(set(payload) - _ALLOWED_ROOT_FIELDS)
    if unknown:
        raise InvalidReplySuggestions(f"reply suggestions payload has unknown fields: {unknown}")
    if "replies" not in payload:
        raise InvalidReplySuggestions("reply suggestions payload is missing replies")
    raw = payload["replies"]
    if not isinstance(raw, list):
        raise InvalidReplySuggestions("reply suggestions replies value must be an array")
    if len(raw) != REPLY_SUGGESTIONS_COUNT:
        raise InvalidReplySuggestions(
            f"reply suggestions must contain exactly {REPLY_SUGGESTIONS_COUNT} items"
        )

    texts: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, str):
            raise InvalidReplySuggestions(f"reply suggestion {index} must be a string")
        if _has_control_character(item):
            raise InvalidReplySuggestions(f"reply suggestion {index} contains a control character")
        text = item.strip()
        if not text:
            raise InvalidReplySuggestions(f"reply suggestion {index} is empty after trimming")
        if len(text) > REPLY_SUGGESTIONS_MAX_CHARS:
            raise InvalidReplySuggestions(
                f"reply suggestion {index} exceeds {REPLY_SUGGESTIONS_MAX_CHARS} characters"
            )
        if _has_control_character(text):
            raise InvalidReplySuggestions(f"reply suggestion {index} contains a control character")
        normalized = unicodedata.normalize("NFC", text)
        if normalized in seen:
            raise InvalidReplySuggestions(
                f"reply suggestion {index} duplicates an earlier suggestion"
            )
        seen.add(normalized)
        texts.append(text)

    first, second, third = texts
    return (first, second, third)


def validate_based_on_turn_no(value: object) -> int:
    """Return the addressed turn number, or raise InvalidReplySuggestions.

    0 addresses the authored opening; N addresses the committed character response to
    user turn N, so a stored suggestion set is unique per run and addressed turn. Only a
    strict non-negative integer qualifies -- booleans, floats, numeric strings and
    negatives are rejected so the integer is never silently coerced from a wire value.
    """

    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 2**31 - 1:
        raise InvalidReplySuggestions("basedOnTurnNo must be an integer in [0, 2147483647]")
    return value


def _has_control_character(text: str) -> bool:
    return any(
        unicodedata.category(character) in _REJECTED_CHARACTER_CATEGORIES for character in text
    )


__all__ = [
    "REPLY_SUGGESTIONS_COUNT",
    "REPLY_SUGGESTIONS_JSON_SCHEMA",
    "REPLY_SUGGESTIONS_MAX_CHARS",
    "REPLY_SUGGESTIONS_MIN_CHARS",
    "REPLY_SUGGESTIONS_SCHEMA",
    "REPLY_SUGGESTIONS_SCHEMA_VERSION",
    "InvalidReplySuggestions",
    "ReplySuggestionSet",
    "ReplySuggestionTexts",
    "validate_based_on_turn_no",
    "validate_reply_texts",
]
