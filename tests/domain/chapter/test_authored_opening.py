"""저작된 첫 마디(`chapterDefinition.opening`) — 문장 하나를 저작한다.

소리는 콘텐츠가 참조하지 않는다(2026-09-17). 첫 마디도 다른 턴처럼 voice-svc 발화 발행으로
나가고, voice-svc 가 run 의 `voice_id` 와 이 문장으로 발행본을 찾는다. 옛 리비전의 음성 참조 키
(`openingAssetId`, 그 전의 `audioRef`)는 과거 정의 파일과 run 이 pin 한 스냅샷 때문에 계속
읽되 값은 버린다.
"""

from __future__ import annotations

import json

import pytest

from relationship_quest_chat.domain.chapter.definitions import (
    AuthoredOpening,
    ChapterDefinitionError,
    parse_chapter_definition,
)
from tests.support.active_content import active_chapter_revisions
from tests.support.content import ACTIVE_CHARACTER_UID
from tests.support.paths import DATA_DIR

DATA = DATA_DIR
_ACTIVE_CH1 = active_chapter_revisions(str(ACTIVE_CHARACTER_UID))[0]
_OPENING_ID = "3da9908e-7876-4fca-a515-dafd50a459af"


def _payload() -> dict:
    return json.loads(
        (DATA / "chapter_definitions" / f"{_ACTIVE_CH1}.json").read_text(encoding="utf-8")
    )


def test_active_chapter_authors_its_opening_text() -> None:
    """활성 정의의 첫 마디는 문장이다 — 음성 참조가 남아 있어도 읽지 않는다."""
    payload = _payload()
    definition = parse_chapter_definition(_ACTIVE_CH1, payload, "digest")

    assert isinstance(definition.opening, AuthoredOpening)
    assert definition.opening.text.strip()
    assert not hasattr(definition.opening, "opening_asset_id")


def test_canonical_opening_is_text_only() -> None:
    payload = _payload()
    payload["opening"] = {"text": "어서 와요."}

    opening = parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening
    assert opening == AuthoredOpening(text="어서 와요.")


@pytest.mark.parametrize("key", ["openingAssetId", "audioRef"])
@pytest.mark.parametrize(
    "value", [_OPENING_ID, None, "", "api-svc/characters/2/openings/stage-1.mp3", 42]
)
def test_legacy_voice_reference_keys_are_read_and_discarded(key: str, value) -> None:
    """옛 리비전의 음성 참조는 값과 무관하게 버린다 — `apply_bump` 가 과거 정의 전부를 검증하고
    run 복원이 `chapter_versions.payload` 를 매번 재파싱하므로, 키를 거부하면 둘 다 깨진다."""
    payload = _payload()
    payload["opening"] = {"text": "어서 와요.", key: value}

    opening = parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening
    assert opening == AuthoredOpening(text="어서 와요.")


def test_opening_is_optional_and_absent_means_generated() -> None:
    payload = _payload()
    payload.pop("opening")

    assert parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening is None


@pytest.mark.parametrize(
    ("opening", "message"),
    [
        ({}, "opening fields differ"),
        ({"text": "어서 와요.", "voice": "1-ai"}, "opening fields differ"),
        # 옛 음성 참조 키는 한 개까지만 — 둘 다 있으면 저작 오류다.
        ({"text": "어서 와요.", "openingAssetId": None, "audioRef": None}, "opening fields differ"),
        ({"openingAssetId": _OPENING_ID}, "opening fields differ"),
        ({"text": "", "openingAssetId": None}, "opening.text must be non-empty text"),
        ({"text": ""}, "opening.text must be non-empty text"),
    ],
)
def test_opening_shape_is_exact(opening: dict, message: str) -> None:
    payload = _payload()
    payload["opening"] = opening
    with pytest.raises(ChapterDefinitionError, match=message):
        parse_chapter_definition(_ACTIVE_CH1, payload, "digest")
