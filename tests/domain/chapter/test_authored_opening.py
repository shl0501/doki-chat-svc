"""저작된 첫 마디(`chapterDefinition.opening`) — 문장과 음성 참조를 한 단위로 저작한다.

음성 참조의 이름은 `openingAssetId`(voice-svc 오프닝 발행 기록 UUID). 옛 이름 `audioRef`(2026-09-07
이전 리비전)는 같은 값이고, 옛 정의 파일과 run 이 pin 한 옛 스냅샷 때문에 파서가 계속 읽는다.
"""

from __future__ import annotations

import json
from uuid import UUID

import pytest

from relationship_quest_chat.domain.chapter.definitions import (
    AuthoredOpening,
    ChapterDefinitionError,
    is_opening_asset_id,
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


def test_active_chapter_authors_its_opening_with_audio() -> None:
    """활성 정의의 음성 참조는 voice-svc 오프닝 발행 기록 UUID 다 — 값을 pin 하지 않는다."""
    payload = _payload()
    assert set(payload["opening"]) == {"text", "openingAssetId"}, "활성 리비전은 정본 이름을 쓴다"
    definition = parse_chapter_definition(_ACTIVE_CH1, payload, "digest")

    assert isinstance(definition.opening, AuthoredOpening)
    assert definition.opening.text.strip()
    assert definition.opening.opening_asset_id is not None
    assert str(UUID(definition.opening.opening_asset_id)) == definition.opening.opening_asset_id
    assert is_opening_asset_id(definition.opening.opening_asset_id)


def test_legacy_audio_ref_name_reads_as_the_same_value() -> None:
    """옛 이름 `audioRef` 는 같은 값이다 — 옛 리비전 파일과 pin 된 스냅샷을 위해 계속 읽는다.

    `apply_bump` 가 과거 정의 전부를 검증하고 run 복원이 `chapter_versions.payload` 를 매번
    재파싱하므로, 이름을 거부하면 둘 다 깨진다. 새 저작은 `bump --opening` 이 정본 이름만 받는다.
    """
    payload = _payload()
    payload["opening"] = {"text": "어서 와요.", "audioRef": _OPENING_ID}

    opening = parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening
    assert opening == AuthoredOpening(text="어서 와요.", opening_asset_id=_OPENING_ID)


def test_legacy_media_key_reads_as_no_audio() -> None:
    """옛 배치(D2 이전)의 객체 키는 음성 없음으로 읽는다 — 객체는 삭제됐고 옛 run 은 폐기 대상이다.

    `bump --opening` 은 이 모양을 거절하므로 새 콘텐츠로는 들어오지 않는다(test_content_bump).
    """
    for key in ("openingAssetId", "audioRef"):
        payload = _payload()
        payload["opening"] = {
            "text": "어서 와요.",
            key: "api-svc/characters/2/openings/stage-1.mp3",
        }

        opening = parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening
        assert opening == AuthoredOpening(text="어서 와요.", opening_asset_id=None), key


def test_opening_is_optional_and_absent_means_generated() -> None:
    payload = _payload()
    payload.pop("opening")

    assert parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening is None


def test_opening_may_author_text_without_audio() -> None:
    payload = _payload()
    payload["opening"] = {"text": "어서 와요.", "openingAssetId": None}

    opening = parse_chapter_definition(_ACTIVE_CH1, payload, "digest").opening
    assert opening == AuthoredOpening(text="어서 와요.", opening_asset_id=None)


@pytest.mark.parametrize(
    ("opening", "message"),
    [
        ({"text": "어서 와요."}, "opening fields differ"),
        ({"text": "어서 와요.", "openingAssetId": None, "voice": "1-ai"}, "opening fields differ"),
        # 두 이름을 함께 쓰면 정본 모양 기준으로 거절한다.
        ({"text": "어서 와요.", "openingAssetId": None, "audioRef": None}, "opening fields differ"),
        ({"text": "", "openingAssetId": None}, "opening.text must be non-empty text"),
        (
            {"text": "어서 와요.", "openingAssetId": ""},
            "opening.openingAssetId must be non-empty text",
        ),
        ({"text": "어서 와요.", "audioRef": ""}, "opening.audioRef must be non-empty text"),
    ],
)
def test_opening_shape_is_exact(opening: dict, message: str) -> None:
    payload = _payload()
    payload["opening"] = opening
    with pytest.raises(ChapterDefinitionError, match=message):
        parse_chapter_definition(_ACTIVE_CH1, payload, "digest")


@pytest.mark.parametrize(
    "opening_asset_id",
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
def test_opening_asset_id_must_be_a_uuid_or_a_legacy_relative_key(opening_asset_id: str) -> None:
    """URL 로 푸는 쪽(플랫폼)은 모양을 다시 검사하지 않는다 — 정본 검증은 저작 시점이다."""
    payload = _payload()
    payload["opening"] = {"text": "어서 와요.", "openingAssetId": opening_asset_id}
    with pytest.raises(ChapterDefinitionError, match="opening.openingAssetId"):
        parse_chapter_definition(_ACTIVE_CH1, payload, "digest")
