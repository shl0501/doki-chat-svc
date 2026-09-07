"""저작된 첫 마디(`chapterDefinition.opening`) — 문장과 음성 키를 한 단위로 저작한다."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

import pytest

from relationship_quest_chat.domain.chapter.definitions import (
    AuthoredOpening,
    ChapterDefinitionError,
    is_opening_asset_id,
    parse_chapter_definition,
)
from tests.support.active_content import active_chapter_revisions

DATA = Path(__file__).resolve().parents[1] / "data"
_ACTIVE_CH1 = active_chapter_revisions("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")[0]


def _payload() -> dict:
    return json.loads(
        (DATA / "chapter_definitions" / f"{_ACTIVE_CH1}.json").read_text(encoding="utf-8")
    )


def test_active_chapter_authors_its_opening_with_audio() -> None:
    """활성 정의의 음성 참조는 voice-svc 오프닝 자산 UUID 다 — 값을 pin 하지 않고 모양만 본다."""
    definition = parse_chapter_definition(_ACTIVE_CH1, _payload(), "digest")

    assert isinstance(definition.opening, AuthoredOpening)
    assert definition.opening.text.strip()
    assert definition.opening.audio_ref is not None
    assert str(UUID(definition.opening.audio_ref)) == definition.opening.audio_ref
    assert is_opening_asset_id(definition.opening.audio_ref)


def test_legacy_media_key_audio_ref_reads_as_no_audio() -> None:
    """옛 배치(D2 이전)의 객체 키는 음성 없음으로 읽는다 — 객체는 삭제됐고 옛 run 은 폐기 대상이다.

    거부하면 과거 리비전 전부를 검증하는 `apply_bump` 와 옛 run 재수화가 같이 깨진다.
    `bump --opening` 은 이 모양을 거절하므로 새 콘텐츠로는 들어오지 않는다(test_content_bump).
    """
    payload = _payload()
    payload["opening"] = {
        "text": "어서 와요.",
        "audioRef": "api-svc/characters/2/openings/stage-1.mp3",
    }

    opening = parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening
    assert opening == AuthoredOpening(text="어서 와요.", audio_ref=None)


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
        r"characters\2\openings\stage-1.mp3",
        " characters/2/openings/stage-1.mp3",
        # UUID 변형 — canonical 소문자만 UUID 다. 옛 키 모양으로도 통과하지 못하는 것만 여기.
        " 3da9908e-7876-4fca-a515-dafd50a459af",
        "/3da9908e-7876-4fca-a515-dafd50a459af",
    ],
)
def test_audio_ref_must_be_a_uuid_or_a_legacy_relative_key(audio_ref: str) -> None:
    """URL 로 푸는 쪽(플랫폼)은 모양을 다시 검사하지 않는다 — 정본 검증은 저작 시점이다."""
    payload = _payload()
    payload["opening"] = {"text": "어서 와요.", "audioRef": audio_ref}
    with pytest.raises(ChapterDefinitionError, match="opening.audioRef"):
        parse_chapter_definition(_ACTIVE_CH1, payload, "digest")
