"""pointer-현행 챕터의 서빙 wire는 fixture와 byte-동일해야 한다.

불일치 = wire가 바뀌었다는 뜻이다. 의도한 변경이면
`uv run python scripts/freeze_served_wire.py`로 fixture를 다시 쓰고 diff를 PR에 포함한다.
"""

from __future__ import annotations

import json
from uuid import UUID

import pytest

import tests.support.served_wire as served_wire_support
from relationship_quest_chat.domain.prompting.models import ChatMessage
from tests.support.served_wire import (
    FIXTURE_PATH,
    served_chapters,
    served_wire_hashes,
)

_EXPECTED_WIRE_FIELDS = {
    "activeTextDialogueRequestCount",
    "activeTextRepairRequestCount",
    "assessment",
    "dialogue",
    "final",
    "legacyJsonRepair",
    "userFinalMessage",
}


def _fixture() -> dict[str, dict[str, str | int | None]]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def test_fixture_covers_exactly_the_served_chapters() -> None:
    expected = {f"{c}/{ch}" for c, ch in served_chapters()}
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
        for field in ("assessment", "final", "legacyJsonRepair", "userFinalMessage"):
            value = wire[field]
            assert value is None or (isinstance(value, str) and len(value) == 64)


@pytest.mark.parametrize(
    "character_id,chapter_id",
    (
        (
            UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"),
            UUID("495aea8d-fd46-474b-a1b3-62d718020e03"),
        ),
        (
            UUID("481c1c0e-d1c8-46c1-bd9c-823660c1e39a"),
            UUID("4a0d2292-c644-42ad-852f-97a892854fdd"),
        ),
        (
            UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"),
            UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166"),
        ),
        (
            UUID("79a8a81a-aa02-4a97-b4de-36e37bd923ae"),
            UUID("8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9"),
        ),
        (
            UUID("d52fae6c-e439-4b47-beb7-8c00485be58f"),
            UUID("d999f04d-58ec-47d5-863f-551d92f977b2"),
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

    legacy_repair_messages = captured[0]
    rendered = "\n".join(message.content for message in legacy_repair_messages)
    assert "meeting_context=ARRANGED_INTRODUCTION" not in rendered
    assert "두 사람은 소개를 통해 이 카페에서 처음 만나기로 약속했다." not in rendered


@pytest.mark.parametrize("character_id,chapter_id", served_chapters())
def test_served_wire_matches_fixture(character_id: UUID, chapter_id: UUID) -> None:
    actual = served_wire_hashes(character_id, chapter_id)
    expected = _fixture()[f"{character_id}/{chapter_id}"]
    assert actual == expected, (
        "served wire changed; if intended run `uv run python scripts/freeze_served_wire.py`"
    )
