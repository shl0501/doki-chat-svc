"""활성 콘텐츠 체인을 포인터 매니페스트에서 읽는다 — 테스트가 리비전 이름을 pin 하지 않게.

`bump` 가 정의·quest 리비전을 재발급할 때마다 테스트 열 개가 이름을 바꿔 달아야 했다. 활성
리비전의 정본은 `data/pointers/content-pointers-v1.json`(ACTIVE quest, key = characterUid) →
quest JSON → `chapters[].chapterRevision` 이므로 여기서 그 걸음을 한 번만 구현한다.

일부러 pin 을 남기는 곳도 있다 — 특정 리비전의 본문을 검사하는 테스트나 `outputs/` 의 발행
기록은 이 헬퍼를 쓰지 않는다. 헬퍼는 "지금 활성인 것" 을 묻는 테스트만 위한 것이다.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Any
from uuid import UUID

DATA = Path(__file__).resolve().parents[2] / "data"
_TRAILING_NUMBER = re.compile(r"-v(\d+)$")


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def _active_quest_revisions(data_dir: Path) -> dict[str, str]:
    manifest = _read(data_dir / "pointers" / "content-pointers-v1.json")
    return {
        item["key"]: item["revision"]
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "ACTIVE"
    }


def active_quest_revisions(data_dir: Path = DATA) -> dict[str, str]:
    """characterUid → ACTIVE quest 리비전."""
    return dict(_active_quest_revisions(data_dir))


def active_quest_revision(character_uid: UUID | str, data_dir: Path = DATA) -> str:
    return _active_quest_revisions(data_dir)[str(character_uid)]


def active_quest(character_uid: UUID | str, data_dir: Path = DATA) -> dict[str, Any]:
    return _read(data_dir / "quests" / f"{active_quest_revision(character_uid, data_dir)}.json")


def active_quest_revision_by_slug(character_slug: str, data_dir: Path = DATA) -> str:
    for character_uid in _active_quest_revisions(data_dir):
        quest = active_quest(character_uid, data_dir)
        if quest.get("characterSlug") == character_slug:
            return str(quest["questRevision"])
    raise KeyError(f"no ACTIVE quest for characterSlug={character_slug!r}")


def active_persona_revision(character_uid: UUID | str, data_dir: Path = DATA) -> str:
    return str(active_quest(character_uid, data_dir)["personaRevision"])


def active_chapter_revisions(character_uid: UUID | str, data_dir: Path = DATA) -> tuple[str, ...]:
    """quest 바인딩 순서대로의 chapter_definition 리비전(통화 챕터 포함)."""
    return tuple(
        str(binding["chapterRevision"])
        for binding in active_quest(character_uid, data_dir)["chapters"]
    )


def active_profile_revisions(character_uid: UUID | str, data_dir: Path = DATA) -> tuple[str, ...]:
    return tuple(
        str(binding["profileRevision"])
        for binding in active_quest(character_uid, data_dir)["chapters"]
    )


def quest_revisions_after(
    character_slug: str, legacy_revision: str, data_dir: Path = DATA
) -> tuple[str, ...]:
    """`<slug>-quest-vN` 중 legacy 번호보다 큰 것 전부(번호순). 레거시 릴리스 재현 때 지운다."""
    legacy_number = int(_TRAILING_NUMBER.search(legacy_revision).group(1))  # type: ignore[union-attr]
    found: list[tuple[int, str]] = []
    for path in (data_dir / "quests").glob(f"{character_slug}-quest-v*.json"):
        match = _TRAILING_NUMBER.search(path.stem)
        if match and int(match.group(1)) > legacy_number:
            found.append((int(match.group(1)), path.stem))
    return tuple(name for _, name in sorted(found))
