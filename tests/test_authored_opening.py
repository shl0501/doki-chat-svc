"""저작된 첫 마디(`chapterDefinition.opening`) — 문장과 음성 키를 한 단위로 저작한다."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.domain.chapter.definitions import (
    AuthoredOpening,
    ChapterDefinitionError,
    parse_chapter_definition,
)

DATA = Path(__file__).resolve().parents[1] / "data"
_ACTIVE_CH1 = "lee-seoyeon-first-meeting-cafe-v17"


def _payload() -> dict:
    return json.loads(
        (DATA / "chapter_definitions" / f"{_ACTIVE_CH1}.json").read_text(encoding="utf-8")
    )


def test_active_chapter_authors_its_opening_with_audio() -> None:
    definition = parse_chapter_definition(_ACTIVE_CH1, _payload(), "digest")

    assert isinstance(definition.opening, AuthoredOpening)
    assert definition.opening.text.strip()
    assert definition.opening.audio_ref == "api-svc/characters/2/openings/stage-1.mp3"


def test_opening_is_optional_and_absent_means_generated() -> None:
    payload = _payload()
    payload.pop("opening")

    assert parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening is None


def test_opening_may_author_text_without_audio() -> None:
    payload = _payload()
    payload["opening"] = {"text": "어서 와요.", "audioRef": None}

    opening = parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening
    assert opening == AuthoredOpening(text="어서 와요.", audio_ref=None)


@pytest.mark.parametrize(
    ("opening", "message"),
    [
        ({"text": "어서 와요."}, "opening fields differ"),
        ({"text": "어서 와요.", "audioRef": None, "voice": "1-ai"}, "opening fields differ"),
        ({"text": "", "audioRef": None}, "opening.text must be non-empty text"),
        ({"text": "어서 와요.", "audioRef": ""}, "opening.audioRef must be non-empty text"),
    ],
)
def test_opening_shape_is_exact(opening: dict, message: str) -> None:
    payload = _payload()
    payload["opening"] = opening
    with pytest.raises(ChapterDefinitionError, match=message):
        parse_chapter_definition(_ACTIVE_CH1, payload, "digest")


@pytest.mark.parametrize(
    "audio_ref",
    [
        "https://cdn.example.test/api-svc/characters/2/openings/stage-1.mp3",
        "/characters/2/openings/stage-1.mp3",
        "characters/2/../secret.mp3",
        "characters/2//stage-1.mp3",
        "characters\2\openings\stage-1.mp3",
        " characters/2/openings/stage-1.mp3",
    ],
)
def test_audio_ref_must_be_a_relative_media_key(audio_ref: str) -> None:
    """URL 로 푸는 쪽(플랫폼)은 키 모양을 다시 검사하지 않는다 — 정본 검증은 저작 시점이다."""
    payload = _payload()
    payload["opening"] = {"text": "어서 와요.", "audioRef": audio_ref}
    with pytest.raises(ChapterDefinitionError, match="opening.audioRef"):
        parse_chapter_definition(_ACTIVE_CH1, payload, "digest")
