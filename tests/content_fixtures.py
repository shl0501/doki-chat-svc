"""Phase 2 콘텐츠 테스트용 합성 `data/` 트리.

`data/quests/`는 Phase 3 저작이므로, Phase 2의 quest 테스트는 전부 이 tmp 트리에서 돈다.
실 자산(persona·프로필·모델 설정·챕터 자산)은 **바이트 그대로 복사**해서 digest가 저장소
정본과 같게 유지하고, 새로 만드는 quest만 `fixture-` 접두사를 붙여 실 revision과 충돌하지
않게 한다(설계 §11.3).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import KIND_DIRECTORIES

REAL_DATA = Path(__file__).parents[1] / "data"

FIXTURE_QUEST_REVISION = "fixture-han-seoyun-quest-v1"
FIXTURE_CHARACTER_ID = "fixture-han-seoyun"
FIXTURE_PERSONA_REVISION = "han-seoyun-musical-r5"

COPIED_FILES: dict[str, tuple[str, ...]] = {
    "persona": ("han-seoyun-musical-r5.json",),
    "relationship_profile": (
        "han-seoyun-first-meeting-r1.json",
        "han-seoyun-first-date-r1.json",
        "han-seoyun-some-date-r1.json",
    ),
    "chapter_asset": (
        "first-meeting-cafe-v2.json",
        "first-date-musical-v1.json",
        "some-date-yajang-v1.json",
    ),
    "activity": ("musical-v1.json",),
    "chapter_definition": ("first-date-musical-v1.json",),
    "split_prompt_bundle": ("first-date-musical-r5-v2.json",),
    "model_config": ("dialogue-gemini-3-6-flash-minimal-v1.json",),
    "prompt_frame": ("split-frame-r5-v1.json",),
}

FIXTURE_QUEST_PAYLOAD: dict[str, object] = {
    "schemaVersion": "character-quest-v1",
    "questRevision": FIXTURE_QUEST_REVISION,
    "characterId": FIXTURE_CHARACTER_ID,
    "display": {"name": "한서윤", "tagline": "뮤지컬을 좋아하는 회사원", "order": 1},
    "personaRevision": FIXTURE_PERSONA_REVISION,
    "chapters": [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "han-seoyun-first-meeting-r1"},
        {"chapterId": "FIRST_DATE_MUSICAL", "profileRevision": "han-seoyun-first-date-r1"},
        {"chapterId": "SOME_DATE_YAJANG", "profileRevision": "han-seoyun-some-date-r1"},
    ],
}


def build_fixture_data_tree(root: Path, *, quest: dict[str, object] | None = None) -> Path:
    """`root/data`에 5개 kind 디렉토리를 만들고 픽스처 트리를 채운 뒤 그 경로를 돌려준다."""

    data_dir = root / "data"
    for kind, names in COPIED_FILES.items():
        target = data_dir / KIND_DIRECTORIES[kind]
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            shutil.copyfile(REAL_DATA / KIND_DIRECTORIES[kind] / name, target / name)
    quests = data_dir / KIND_DIRECTORIES["quest"]
    quests.mkdir(parents=True, exist_ok=True)
    payload = FIXTURE_QUEST_PAYLOAD if quest is None else quest
    revision = payload["questRevision"]
    assert isinstance(revision, str)
    write_json(quests / f"{revision}.json", payload)
    return data_dir


def write_json(path: Path, payload: object) -> None:
    """publish의 인코딩 규칙(BOM 없음·LF·NUL 없음)을 만족하는 저작 형식으로 쓴다."""

    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
