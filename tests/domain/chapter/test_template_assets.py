from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.chapter_files import load_chapter_assets
from relationship_quest_chat.domain.chapter.template_assets import parse_chapter_assets
from tests.support.paths import REPO_ROOT

REPO = REPO_ROOT
_UNUSED_DIGEST = "0" * 64

# 출하되는 chapter asset 전량의 `chapterId -> chapterAssetId들` 매트릭스. 활성
# 자산을 새 revision으로 올릴 때도 불변인 이전 파일을 보존하므로 한 chapterId에
# 여러 revision이 존재할 수 있다. definition의 명시적 revision 참조가 실제 선택자다.
SHIPPED_CHAPTER_ASSETS: dict[str, tuple[str, ...]] = {
    "FIRST_DATE_MUSICAL": ("first-date-musical-context-v1",),
    "FIRST_MEETING_CAFE": ("first-meeting-cafe-context-v2",),
    "SOME_DATE_YAJANG": ("some-date-yajang-context-v1",),
    "MOON_FIRST_DATE_MUSICAL": ("moon-first-date-musical-context-v2",),
    "MOON_FIRST_MEETING_CAFE": ("moon-first-meeting-cafe-context-v2",),
    "MOON_SOME_DATE_YAJANG": ("moon-some-date-yajang-context-v2",),
    "WANG_FIRST_DATE_PHOTO_BOOTH": ("wang-first-date-photo-booth-context-r3",),
    "WANG_FIRST_MEETING_NIGHT_STORE": ("wang-first-meeting-night-store-context-r3",),
    "WANG_SOME_DATE_POJANG": ("wang-some-date-pojang-context-r3",),
    "LEE_SEOYEON_FIRST_MEETING_CAFE": (
        "lee-seoyeon-first-meeting-cafe-context-en-r4",
        "lee-seoyeon-first-meeting-cafe-context-en-r5",
        "lee-seoyeon-first-meeting-cafe-context-r2",
        "lee-seoyeon-first-meeting-cafe-context-r3",
        "lee-seoyeon-first-meeting-cafe-context-r4",
    ),
    "LEE_SEOYEON_FIRST_DATE_EXHIBITION": (
        "lee-seoyeon-first-date-exhibition-context-en-r4",
        "lee-seoyeon-first-date-exhibition-context-en-r5",
        "lee-seoyeon-first-date-exhibition-context-r2",
        "lee-seoyeon-first-date-exhibition-context-r3",
        "lee-seoyeon-first-date-exhibition-context-r4",
    ),
    "LEE_SEOYEON_SOME_DATE_YAJANG": (
        "lee-seoyeon-some-date-yajang-context-en-r4",
        "lee-seoyeon-some-date-yajang-context-en-r5",
        "lee-seoyeon-some-date-yajang-context-r2",
        "lee-seoyeon-some-date-yajang-context-r3",
        "lee-seoyeon-some-date-yajang-context-r4",
    ),
    "LEE_HAEUN_REUNION_CAFE": (
        "lee-haeun-reunion-cafe-context-r2",
        "lee-haeun-reunion-cafe-context-r3",
        "lee-haeun-reunion-cafe-context-r4",
    ),
    "LEE_HAEUN_DATE_BOOKSTORE": (
        "lee-haeun-date-bookstore-context-r2",
        "lee-haeun-date-bookstore-context-r3",
        "lee-haeun-date-bookstore-context-r4",
    ),
    "LEE_HAEUN_DATE_HOME": (
        "lee-haeun-date-home-context-r2",
        "lee-haeun-date-home-context-r3",
        "lee-haeun-date-home-context-r4",
    ),
    "HAN_SOMIN_FIRST_MEETING_CAFE": (
        "han-somin-first-meeting-cafe-context-r2",
        "han-somin-first-meeting-cafe-context-r3",
        "han-somin-first-meeting-cafe-context-r4",
    ),
    "HAN_SOMIN_DATE_PARK": (
        "han-somin-date-park-context-r2",
        "han-somin-date-park-context-r3",
        "han-somin-date-park-context-r4",
    ),
    "HAN_SOMIN_DATE_REHEARSAL_ROOM": (
        "han-somin-date-rehearsal-room-context-r2",
        "han-somin-date-rehearsal-room-context-r3",
        "han-somin-date-rehearsal-room-context-r4",
    ),
    "PARK_SERA_FIRST_MEETING_CLUB": (
        "park-sera-first-meeting-club-context-r4",
        "park-sera-first-meeting-club-context-r5",
        "park-sera-first-meeting-club-context-r6",
    ),
    "PARK_SERA_DATE_HOTEL_CAFE": (
        "park-sera-date-hotel-cafe-context-r4",
        "park-sera-date-hotel-cafe-context-r5",
        "park-sera-date-hotel-cafe-context-r6",
    ),
    "PARK_SERA_DATE_HOTEL_LOUNGE": (
        "park-sera-date-hotel-lounge-context-r4",
        "park-sera-date-hotel-lounge-context-r5",
        "park-sera-date-hotel-lounge-context-r6",
    ),
    "SEO_JIAN_STUDY_LIBRARY": (
        "seo-jian-study-library-context-r2",
        "seo-jian-study-library-context-r3",
        "seo-jian-study-library-context-r4",
    ),
    "SEO_JIAN_WALK_CAMPUS_STREET": (
        "seo-jian-walk-campus-street-context-r2",
        "seo-jian-walk-campus-street-context-r3",
        "seo-jian-walk-campus-street-context-r4",
    ),
    "SEO_JIAN_DATE_WALK_HOME": (
        "seo-jian-date-walk-home-context-r2",
        "seo-jian-date-walk-home-context-r3",
        "seo-jian-date-walk-home-context-r4",
    ),
}

# FREE_CHAT 챕터는 배경마다 자산이 하나씩이라 한 chapterId를 여러 파일이 나눠 갖는다 —
# chapterId 유일성(그리고 그 규칙에 기대는 `load_chapter_assets`)의 유일한 예외다.
# 이 챕터의 자산은 chapterId가 아니라 definition의 `scene.backgrounds`가 고른다.
SHIPPED_FREE_CHAT_BACKGROUND_ASSETS: dict[str, tuple[str, ...]] = {
    "LEE_SEOYEON_VIDEO_CALL": (
        "lee-seoyeon-video-call-cafe-context-en-r1",
        "lee-seoyeon-video-call-cafe-context-r1",
        "lee-seoyeon-video-call-cafe-context-r2",
        "lee-seoyeon-video-call-exhibition-context-en-r1",
        "lee-seoyeon-video-call-exhibition-context-r1",
        "lee-seoyeon-video-call-exhibition-context-r2",
        "lee-seoyeon-video-call-yajang-context-en-r1",
        "lee-seoyeon-video-call-yajang-context-r1",
        "lee-seoyeon-video-call-yajang-context-r2",
    ),
    "LEE_HAEUN_VIDEO_CALL": (
        "lee-haeun-video-call-bookstore-context-r1",
        "lee-haeun-video-call-bookstore-context-r2",
        "lee-haeun-video-call-bookstore-context-r3",
        "lee-haeun-video-call-cafe-context-r1",
        "lee-haeun-video-call-cafe-context-r2",
        "lee-haeun-video-call-home-context-r1",
        "lee-haeun-video-call-home-context-r2",
    ),
    "HAN_SOMIN_VIDEO_CALL": (
        "han-somin-video-call-cafe-context-r1",
        "han-somin-video-call-cafe-context-r2",
        "han-somin-video-call-park-context-r1",
        "han-somin-video-call-park-context-r2",
        "han-somin-video-call-rehearsal-room-context-r1",
        "han-somin-video-call-rehearsal-room-context-r2",
    ),
    "PARK_SERA_VIDEO_CALL": (
        "park-sera-video-call-club-context-r1",
        "park-sera-video-call-club-context-r2",
        "park-sera-video-call-hotel-cafe-context-r1",
        "park-sera-video-call-hotel-cafe-context-r2",
        "park-sera-video-call-hotel-lounge-context-r1",
        "park-sera-video-call-hotel-lounge-context-r2",
    ),
    "SEO_JIAN_VIDEO_CALL": (
        "seo-jian-video-call-campus-street-context-r1",
        "seo-jian-video-call-campus-street-context-r2",
        "seo-jian-video-call-library-context-r1",
        "seo-jian-video-call-library-context-r2",
        "seo-jian-video-call-walk-home-context-r1",
        "seo-jian-video-call-walk-home-context-r2",
    ),
}


def test_load_chapter_assets_raises_for_unknown_chapter_id(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no chapter asset file found"):
        load_chapter_assets("SOME_UNKNOWN_CHAPTER", directory=tmp_path)


def test_load_chapter_assets_loads_first_date_musical_v1() -> None:
    assets = load_chapter_assets("FIRST_DATE_MUSICAL")

    assert assets.chapter_asset_id == "first-date-musical-context-v1"
    assert assets.chapter_key == "FIRST_DATE_MUSICAL"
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
    assert assets.chapter_key == "SOME_DATE_YAJANG"
    assert assets.activity_candidates == ()
    assert assets.relationship_canon != ()
    joined = " ".join(assets.scene_facts)
    assert "야장" in joined
    # 취기 절제: the scene canon must forbid glamorizing heavy drinking outright.
    # (이 legacy 자산은 causal-challenge 데이터셋 digest에 고정돼 있어 fact/boundary
    # 분리를 적용하지 않았다 — 제약이 아직 sceneFacts 안에 있다.)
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


def test_load_chapter_assets_refuses_an_ambiguous_chapter_id(tmp_path: Path) -> None:
    """한 chapterId를 여러 파일이 가지면(= FREE_CHAT 배경) 조용히 하나를 고르지 않는다."""

    for name, asset_id in (("a.json", "call-club-r1"), ("b.json", "call-lounge-r1")):
        (tmp_path / name).write_text(
            json.dumps(
                {
                    "chapterAssetId": asset_id,
                    "chapterId": "SYNTHETIC_VIDEO_CALL",
                    "sceneFacts": ["synthetic scene fact"],
                    "relationshipCanon": [],
                    "activityCandidates": [],
                }
            ),
            encoding="utf-8",
        )

    with pytest.raises(ValueError, match="multiple chapter asset files found") as error:
        load_chapter_assets("SYNTHETIC_VIDEO_CALL", directory=tmp_path)

    assert "a.json" in str(error.value)
    assert "b.json" in str(error.value)


def test_parse_chapter_assets_matches_the_file_loader_for_every_shipped_asset() -> None:
    """파일 IO를 벗긴 순수 파서가 로더와 같은 스펙을 만든다 — Phase 2의 pg adapter가
    같은 함수를 재사용해도 `data/`와 byte 동일한 결과를 내는 근거다(설계 §8.1)."""

    listed_asset_ids = {
        asset_id
        for matrix in (SHIPPED_CHAPTER_ASSETS, SHIPPED_FREE_CHAT_BACKGROUND_ASSETS)
        for asset_ids in matrix.values()
        for asset_id in asset_ids
    }
    all_paths = sorted(
        path
        for path in (REPO / "data" / "chapters").glob("*.json")
        # 과거 미발행 EN 초안만 제외한다. locale 메타데이터를 갖춘 정식 자산은 검사한다.
        if not re.search(r"-en-r[0-9]+[.]json$", path.name)
        or json.loads(path.read_text()).get("locale") == "en"
    )
    # locale 팩(`bump --localized-pack`)이 발행한 en·ja 자산은 한국어 자산과 같은 chapterId를
    # 쓰므로 고정 매트릭스 대신 locale별 수량과 파싱 가능 여부로 확인한다.
    locale_pack_counts: dict[str, int] = {}
    paths = []
    for path in all_paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["chapterAssetId"] in listed_asset_ids:
            paths.append(path)
            continue
        locale = payload.get("locale")
        assert locale in {"en", "ja"}, path.name
        assert (
            payload["chapterId"] in SHIPPED_CHAPTER_ASSETS
            or payload["chapterId"] in SHIPPED_FREE_CHAT_BACKGROUND_ASSETS
        ), path.name
        parse_chapter_assets(payload["chapterAssetId"], payload, _UNUSED_DIGEST)
        locale_pack_counts[locale] = locale_pack_counts.get(locale, 0) + 1
    # 활성 5명 × (gated 3챕터 자산 + 통화 배경 3개) = locale마다 30개.
    assert locale_pack_counts == {"en": 30, "ja": 30}
    background_count = sum(len(item) for item in SHIPPED_FREE_CHAT_BACKGROUND_ASSETS.values())
    asset_count = sum(len(item) for item in SHIPPED_CHAPTER_ASSETS.values())
    assert len(paths) == asset_count + background_count == 94
    seen: dict[str, tuple[str, ...]] = {}
    backgrounds: dict[str, tuple[str, ...]] = {}
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        parsed = parse_chapter_assets(payload["chapterAssetId"], payload, _UNUSED_DIGEST)
        chapter_id = payload["chapterId"]
        if chapter_id in SHIPPED_FREE_CHAT_BACKGROUND_ASSETS:
            backgrounds[chapter_id] = backgrounds.get(chapter_id, ()) + (
                payload["chapterAssetId"],
            )
            continue
        expected = SHIPPED_CHAPTER_ASSETS[chapter_id]
        if len(expected) == 1:
            assert parsed == load_chapter_assets(chapter_id)
        seen[chapter_id] = seen.get(chapter_id, ()) + (payload["chapterAssetId"],)
    assert seen == SHIPPED_CHAPTER_ASSETS
    assert backgrounds == SHIPPED_FREE_CHAT_BACKGROUND_ASSETS
    # 여러 revision 또는 배경을 가진 자산은 chapterId만으로 고를 수 없다 — 로더가
    # 조용히 하나를 집는 대신 멈춘다.
    ambiguous_chapter_ids = {
        chapter_id
        for chapter_id, revisions in SHIPPED_CHAPTER_ASSETS.items()
        if len(revisions) > 1
    } | set(SHIPPED_FREE_CHAT_BACKGROUND_ASSETS)
    for chapter_id in ambiguous_chapter_ids:
        with pytest.raises(ValueError, match="multiple chapter asset files found"):
            load_chapter_assets(chapter_id)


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
