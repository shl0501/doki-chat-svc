from __future__ import annotations

import json
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets

REPO = Path(__file__).resolve().parents[1]
_UNUSED_DIGEST = "0" * 64


def test_load_chapter_assets_raises_for_unknown_chapter_id(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no chapter asset file found"):
        load_chapter_assets("SOME_UNKNOWN_CHAPTER", directory=tmp_path)


def test_load_chapter_assets_loads_first_date_musical_v1() -> None:
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")

    assert assets.chapter_asset_id == "first-date-musical-context-v1"
    assert assets.chapter_id == "FIRST_DATE_MUSICAL"
    assert len(assets.activity_candidates) == 2
    default_candidates = [
        candidate for candidate in assets.activity_candidates if candidate.is_default
    ]
    assert len(default_candidates) == 1
    assert {candidate.candidate_id for candidate in assets.activity_candidates} == {
        "moonlight-library",
        "glass-city",
    }


def test_load_chapter_assets_loads_some_date_yajang_v1() -> None:
    """Ch3's assets carry no activity candidates (nothing is chosen in this chapter) but
    do carry a relationship canon, so `ChapterPromptAssets.__post_init__`'s
    exactly-one-default rule must stay satisfied by the empty-candidates path."""
    assets = load_chapter_assets("SOME_DATE_YAJANG")

    assert assets.chapter_asset_id == "some-date-yajang-context-v1"
    assert assets.chapter_id == "SOME_DATE_YAJANG"
    assert assets.activity_candidates == ()
    assert assets.relationship_canon != ()
    joined = " ".join(assets.scene_facts)
    assert "야장" in joined
    # 취기 절제: the scene canon must forbid glamorizing heavy drinking outright.
    assert "과음" in joined


def test_load_chapter_assets_matches_by_chapter_id_field_not_filename(tmp_path: Path) -> None:
    first_meeting_payload = {
        "chapterAssetId": "synthetic-first-meeting-v1",
        "chapterId": "SYNTHETIC_FIRST_MEETING",
        "sceneFacts": ["synthetic first-meeting scene fact"],
        "relationshipCanon": [],
        "activityCandidates": [],
    }
    first_date_payload = {
        "chapterAssetId": "synthetic-first-date-v1",
        "chapterId": "SYNTHETIC_FIRST_DATE",
        "sceneFacts": ["synthetic first-date scene fact"],
        "relationshipCanon": ["synthetic canon fact"],
        "activityCandidates": [
            {
                "candidateId": "synthetic-candidate",
                "title": "Synthetic Candidate",
                "canon": "synthetic candidate canon",
                "isDefault": True,
            }
        ],
    }
    # Deliberately misleading filenames so the test proves the match is by the
    # `chapterId` field inside the JSON, not by filename convention.
    (tmp_path / "zz-not-first-date.json").write_text(
        json.dumps(first_meeting_payload), encoding="utf-8"
    )
    (tmp_path / "aa-not-first-meeting.json").write_text(
        json.dumps(first_date_payload), encoding="utf-8"
    )

    resolved = load_chapter_assets("SYNTHETIC_FIRST_DATE", directory=tmp_path)

    assert resolved.chapter_asset_id == "synthetic-first-date-v1"
    assert resolved.scene_facts == ("synthetic first-date scene fact",)
    assert resolved.relationship_canon == ("synthetic canon fact",)
    assert len(resolved.activity_candidates) == 1
    assert resolved.activity_candidates[0].candidate_id == "synthetic-candidate"


def test_parse_chapter_assets_matches_the_file_loader_for_every_shipped_asset() -> None:
    """파일 IO를 벗긴 순수 파서가 로더와 같은 스펙을 만든다 — Phase 2의 pg adapter가
    같은 함수를 재사용해도 `data/`와 byte 동일한 결과를 내는 근거다(설계 §8.1)."""

    paths = sorted((REPO / "data" / "chapters").glob("*.json"))
    assert len(paths) == 6
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        parsed = parse_chapter_assets(payload["chapterAssetId"], payload, _UNUSED_DIGEST)
        assert parsed == load_chapter_assets(payload["chapterId"])


def test_parse_chapter_assets_rejects_a_key_that_is_not_the_chapter_asset_id() -> None:
    """`chapterAssetId`는 이 설계에서 처음으로 revision 식별자가 된다 — 오타를 잡는
    방어선이 이 검사뿐이다(설계 §5.3·§14-4)."""

    payload = {
        "chapterAssetId": "first-date-musical-context-v1",
        "chapterId": "FIRST_DATE_MUSICAL",
        "sceneFacts": ["장면 사실"],
        "relationshipCanon": ["관계 정본"],
        "activityCandidates": [],
    }

    with pytest.raises(ValueError, match="chapter asset key"):
        parse_chapter_assets("first-date-musical-context-v2", payload, _UNUSED_DIGEST)


def test_parse_chapter_assets_still_enforces_the_exact_field_set() -> None:
    payload = {
        "chapterAssetId": "synthetic-context-v1",
        "chapterId": "SYNTHETIC",
        "sceneFacts": ["장면 사실"],
        "relationshipCanon": [],
        "activityCandidates": [],
        "unexpectedField": 1,
    }

    with pytest.raises(ValueError, match="chapter asset fields differ"):
        parse_chapter_assets("synthetic-context-v1", payload, _UNUSED_DIGEST)
