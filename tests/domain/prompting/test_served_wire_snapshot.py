"""pointer-현행 챕터의 서빙 wire는 fixture와 byte-동일해야 한다.

불일치 = wire가 바뀌었다는 뜻이다. 의도한 변경이면
`uv run python scripts/freeze_served_wire.py`로 fixture를 다시 쓰고 diff를 PR에 포함한다.
"""

from __future__ import annotations

import json
from uuid import UUID

import pytest

import relationship_quest_chat.domain.prompting.split_inputs as split_inputs
import tests.support.served_wire as served_wire_support
from relationship_quest_chat.domain.prompting.models import ChatMessage
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CH1_UID,
    HAN_SOMIN_CHARACTER_UID,
    OTHER_ACTIVE_CH1_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    SEO_JIAN_CH1_UID,
    SEO_JIAN_CHARACTER_UID,
)
from tests.support.free_chat_ids import PARK_SERA_CH1_UID, PARK_SERA_CHARACTER_UID
from tests.support.served_wire import (
    FIXTURE_PATH,
    served_locale_chapters,
    served_wire_hashes,
    wire_key,
)

_EXPECTED_WIRE_FIELDS = {
    "activeTextDialogueRequestCount",
    "activeTextRepairRequestCount",
    "assessment",
    "dialogue",
    "final",
    "legacyJsonRepair",
    "userFinalMessage",
    "replySuggestions",
}


def _fixture() -> dict[str, dict[str, str | int | None]]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def test_fixture_covers_exactly_the_served_chapters() -> None:
    expected = {
        wire_key(c, ch, locale=locale)
        for locale, c, ch in served_locale_chapters()
    }
    assert set(_fixture()) == expected


def test_fixture_distinguishes_active_text_no_repair_from_legacy_json_repair() -> None:
    for wire in _fixture().values():
        # 키 집합은 모든 챕터가 같다. 값은 FREE_CHAT 챕터에서 `None`일 수 있다 —
        # assessor·final writer·ghostwriter 역할과 stage별 legacy repair probe가
        # 아예 없는 챕터라 대응되는 wire가 존재하지 않는다.
        assert set(wire) == _EXPECTED_WIRE_FIELDS
        assert wire["activeTextDialogueRequestCount"] == 1
        assert wire["activeTextRepairRequestCount"] == 0
        assert isinstance(wire["dialogue"], str)
        recommendation = wire["replySuggestions"]
        assert recommendation is None or (
            isinstance(recommendation, str) and len(recommendation) == 64
        )
        for field in ("assessment", "final", "legacyJsonRepair", "userFinalMessage"):
            value = wire[field]
            assert value is None or (isinstance(value, str) and len(value) == 64)


@pytest.mark.parametrize(
    "character_id,chapter_id",
    (
        (
            HAN_SOMIN_CHARACTER_UID,
            HAN_SOMIN_CH1_UID,
        ),
        (
            OTHER_ACTIVE_CHARACTER_UID,
            OTHER_ACTIVE_CH1_UID,
        ),
        (
            ACTIVE_CHARACTER_UID,
            ACTIVE_CH1_UID,
        ),
        (
            PARK_SERA_CHARACTER_UID,
            PARK_SERA_CH1_UID,
        ),
        (
            SEO_JIAN_CHARACTER_UID,
            SEO_JIAN_CH1_UID,
        ),
    ),
)
def test_legacy_json_repair_omits_donor_meeting_context_fact(
    monkeypatch: pytest.MonkeyPatch, character_id: UUID, chapter_id: UUID
) -> None:
    """호환성 probe가 donor 카페 약속을 활성 챕터의 사실로 렌더링하면 안 된다."""

    captured: list[tuple[ChatMessage, ...]] = []
    real_hash_messages = served_wire_support.hash_messages

    def capture_messages(messages: tuple[ChatMessage, ...]) -> str:
        captured.append(tuple(messages))
        return real_hash_messages(messages)

    monkeypatch.setattr(served_wire_support, "hash_messages", capture_messages)

    served_wire_hashes(character_id, chapter_id)

    legacy_repair_messages = captured[-2]  # 마지막 ghostwriter 앞의 repair 요청.
    rendered = "\n".join(message.content for message in legacy_repair_messages)
    assert "meeting_context=ARRANGED_INTRODUCTION" not in rendered
    assert "두 사람은 소개를 통해 이 카페에서 처음 만나기로 약속했다." not in rendered


@pytest.mark.parametrize("locale", ("ko", "en", "ja", "hi"))
def test_seo_jian_scene_identifier_sent_to_model_matches_authored_setting(
    monkeypatch: pytest.MonkeyPatch, locale: str
) -> None:
    rendered_prompts: list[str] = []
    real_hash_messages = split_inputs.hash_messages

    def capture_messages(messages: tuple[ChatMessage, ...]) -> str:
        rendered = "\n".join(message.content for message in messages)
        if "[CURRENT_SCENE]" in rendered:
            rendered_prompts.append(rendered)
        return real_hash_messages(messages)

    monkeypatch.setattr(split_inputs, "hash_messages", capture_messages)
    served_wire_hashes(SEO_JIAN_CHARACTER_UID, SEO_JIAN_CH1_UID, locale=locale)

    assert rendered_prompts
    if locale == "ko":
        assert all("SEO_JIAN_NEIGHBOR_DOOR" in prompt for prompt in rendered_prompts)
        assert all("study_library" not in prompt.lower() for prompt in rendered_prompts)
        assert all("study-library" not in prompt.lower() for prompt in rendered_prompts)
    else:
        assert all("SEO_JIAN_LIBRARY_STUDY" in prompt for prompt in rendered_prompts)
        assert all("SEO_JIAN_NEIGHBOR_DOOR" not in prompt for prompt in rendered_prompts)


@pytest.mark.parametrize("locale,character_id,chapter_id", served_locale_chapters())
def test_served_wire_matches_fixture(locale: str, character_id: UUID, chapter_id: UUID) -> None:
    actual = served_wire_hashes(character_id, chapter_id, locale=locale)
    expected = _fixture()[wire_key(character_id, chapter_id, locale=locale)]
    assert actual == expected, (
        "served wire changed; if intended run `uv run python scripts/freeze_served_wire.py`"
    )
