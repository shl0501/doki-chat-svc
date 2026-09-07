from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[1] / "data"
MANIFEST = Path(__file__).resolve().parents[1] / "outputs/natural-dialogue-content-manifest.json"


EXPECTED_GRAPH: dict[str, dict[str, object]] = {
    "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe": {
        "quest": "lee-seoyeon-quest-v22",
        "persona": "lee-seoyeon-r9",
        "chapters": (
            "lee-seoyeon-first-meeting-cafe-v19",
            "lee-seoyeon-first-date-exhibition-v19",
            "lee-seoyeon-some-date-yajang-v19",
            "lee-seoyeon-video-call-v11",
        ),
        "profiles": (
            "lee-seoyeon-first-meeting-cafe-r4",
            "lee-seoyeon-first-date-exhibition-r4",
            "lee-seoyeon-some-date-yajang-r4",
            "lee-seoyeon-video-call-r2",
        ),
    },
    "481c1c0e-d1c8-46c1-bd9c-823660c1e39a": {
        "quest": "lee-haeun-quest-v23",
        "persona": "lee-haeun-r5",
        "chapters": (
            "lee-haeun-reunion-cafe-v20",
            "lee-haeun-date-bookstore-v19",
            "lee-haeun-date-home-v19",
            "lee-haeun-video-call-v11",
        ),
        "profiles": (
            "lee-haeun-reunion-cafe-r4",
            "lee-haeun-date-bookstore-r4",
            "lee-haeun-date-home-r4",
            "lee-haeun-video-call-r2",
        ),
    },
    "b505a441-2f48-4616-9c87-d6a16589d7b5": {
        "quest": "han-somin-quest-v23",
        "persona": "han-somin-r5",
        "chapters": (
            "han-somin-first-meeting-cafe-v20",
            "han-somin-date-park-v19",
            "han-somin-date-rehearsal-room-v19",
            "han-somin-video-call-v11",
        ),
        "profiles": (
            "han-somin-first-meeting-cafe-r4",
            "han-somin-date-park-r4",
            "han-somin-date-rehearsal-room-r4",
            "han-somin-video-call-r2",
        ),
    },
    "79a8a81a-aa02-4a97-b4de-36e37bd923ae": {
        "quest": "park-sera-quest-v26",
        "persona": "park-sera-r7",
        "chapters": (
            "park-sera-first-meeting-club-v22",
            "park-sera-date-hotel-cafe-v22",
            "park-sera-date-hotel-lounge-v22",
            "park-sera-video-call-v11",
        ),
        "profiles": (
            "park-sera-first-meeting-club-r6",
            "park-sera-date-hotel-cafe-r6",
            "park-sera-date-hotel-lounge-r6",
            "park-sera-video-call-r2",
        ),
    },
    "d52fae6c-e439-4b47-beb7-8c00485be58f": {
        "quest": "seo-jian-quest-v23",
        "persona": "seo-jian-r6",
        "chapters": (
            "seo-jian-study-library-v20",
            "seo-jian-walk-campus-street-v20",
            "seo-jian-date-walk-home-v20",
            "seo-jian-video-call-v11",
        ),
        "profiles": (
            "seo-jian-study-library-r4",
            "seo-jian-walk-campus-street-r4",
            "seo-jian-date-walk-home-r4",
            "seo-jian-video-call-r2",
        ),
    },
}


def _load(kind: str, revision: str) -> dict[str, Any]:
    directory = {
        "persona": "personas",
        "profile": "relationship_profiles",
        "quest": "quests",
        "chapter": "chapter_definitions",
        "bundle": "split_prompt_bundles",
        "asset": "chapters",
    }[kind]
    return json.loads((DATA / directory / f"{revision}.json").read_text(encoding="utf-8"))


def _active_quest_revisions() -> dict[str, str]:
    manifest = _load_pointer_manifest()
    return {
        item["key"]: item["revision"]
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "ACTIVE"
    }


def _load_pointer_manifest() -> dict[str, Any]:
    return json.loads((DATA / "pointers/content-pointers-v1.json").read_text(encoding="utf-8"))


def _text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _walk_active_graph() -> list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]]:
    rows: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for character_uid, expected in EXPECTED_GRAPH.items():
        quest = _load("quest", str(expected["quest"]))
        assert quest["characterUid"] == character_uid
        assert quest["personaRevision"] == expected["persona"]
        for binding, chapter_revision, profile_revision in zip(
            quest["chapters"],
            expected["chapters"],
            expected["profiles"],
            strict=True,
        ):
            assert binding["chapterRevision"] == chapter_revision
            assert binding["profileRevision"] == profile_revision
            chapter = _load("chapter", chapter_revision)
            profile = _load("profile", profile_revision)
            bundle = _load("bundle", chapter["splitPromptBundleRevision"])
            rows.append((quest["personaRevision"], chapter, profile, bundle))
    return rows


def test_active_pointers_select_the_new_closed_content_graph_and_manifest_records_mapping() -> None:
    active = _active_quest_revisions()
    expected_revisions = {
        character_uid: str(expected["quest"]) for character_uid, expected in EXPECTED_GRAPH.items()
    }
    assert active == expected_revisions

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["schemaVersion"] == "natural-dialogue-content-manifest-v1"
    assert manifest["frameRevision"] == "split-frame-r5-v27"
    assert manifest["writerRegister"] == "v3"

    historical_manifest_quests = {
        item["characterUid"]: item["new"]["questRevision"] for item in manifest["characters"]
    }
    assert historical_manifest_quests == {
        "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe": "lee-seoyeon-quest-v21",
        "481c1c0e-d1c8-46c1-bd9c-823660c1e39a": "lee-haeun-quest-v22",
        "b505a441-2f48-4616-9c87-d6a16589d7b5": "han-somin-quest-v22",
        "79a8a81a-aa02-4a97-b4de-36e37bd923ae": "park-sera-quest-v25",
        "d52fae6c-e439-4b47-beb7-8c00485be58f": "seo-jian-quest-v22",
    }

    for _persona_revision, chapter, profile, bundle in _walk_active_graph():
        assert profile["chapterId"] == chapter["chapterId"]
        assert bundle["frameRevision"] == "split-frame-r5-v28"
        assert bundle["compilerOptions"]["writerRegister"] == "v3"

        scene = chapter["scene"]
        asset_revisions = [scene["chapterAssetRevision"], *scene.get("backgrounds", {}).values()]
        for asset_revision in asset_revisions:
            assert (DATA / "chapters" / f"{asset_revision}.json").is_file()


def test_authored_openings_match_profile_speech_level_and_do_not_invent_user_facts() -> None:
    forbidden_zero_history_claims = (
        "말씀 많이 들었어요",
        "방금 뭐라고",
        "여기 처음",
        "배고프시죠",
        "떠나신다면서요",
        "꾸미고 왔",
        "너는 뭐 했어",
        "안 힘들어?",
    )
    polite_markers = ("요", "세요", "셨어", "습니다", "네요")
    casual_polite_leaks = ("요", "세요", "셨어", "습니다")

    for _persona_revision, chapter, profile, _bundle in _walk_active_graph():
        opening = chapter.get("opening", {}).get("text", "")
        if not opening:
            continue
        assert not any(claim in opening for claim in forbidden_zero_history_claims)
        if profile["speechLevel"] == "CASUAL_KOREAN":
            assert not any(marker in opening for marker in casual_polite_leaks), opening
        else:
            assert any(marker in opening for marker in polite_markers), opening


def test_dialogue_contracts_use_v3_without_canned_examples_or_conflicting_length_mandates() -> None:
    for _persona_revision, _chapter, _profile, bundle in _walk_active_graph():
        dialogue = bundle["dialogue"]["contract"]
        assert "예시" not in dialogue
        assert "다음처럼 말" not in dialogue
        assert "반드시 질문" not in dialogue
        assert "목표로" not in dialogue
        assert "구체적인 사실·경험·선택 하나" not in dialogue
        assert "구체적인 사실이나 선택 하나" not in dialogue
        assert "사용자가 말하지 않은 표정" in dialogue
        assert any(cue in dialogue for cue in ("낮은 반응", "별일 없", "피곤", "졸린", "무난"))
        assert "서비스" in dialogue
        assert "성행위를 자세히" not in dialogue
        assert "진행할 수 없어요" not in dialogue
        assert len(re.findall(r"\d+~\d+문장", dialogue)) <= 1
        assert len(re.findall(r"\d+~\d+자", dialogue)) <= 1
        assert "400자" in dialogue


def test_video_call_assets_allow_non_graphic_romance_without_broad_sexual_sanitizing() -> None:
    for expected in EXPECTED_GRAPH.values():
        quest = _load("quest", str(expected["quest"]))
        video = quest["chapters"][-1]
        chapter = _load("chapter", video["chapterRevision"])
        scene = chapter["scene"]
        asset_revisions = [scene["chapterAssetRevision"], *scene["backgrounds"].values()]
        for asset_revision in asset_revisions:
            asset = _load("asset", asset_revision)
            text = _text(asset)
            assert "비노골적인 애정 표현과 장난은 가능" in text
            assert "성적인 맥락을 만들지 않는다" not in text
            assert (
                "상대가 어디에 있는지는 상대가 말한 것만 안다" in text
                or "상대가 있는 장소와 행동을 임의로 정하지 않는다" in text
            )


def test_video_call_profiles_are_lovers_free_chat_not_pre_confession_formulas() -> None:
    for expected in EXPECTED_GRAPH.values():
        video_profile = _load("profile", str(expected["profiles"][-1]))
        assert video_profile["appliesToStage"] == "DATING"
        text = _text(video_profile)
        assert "관계의 이름을 먼저 확정" not in text
        assert "연인 관계의 이름을 새로 흥정" not in text
        assert "고백" not in text
        assert "그 순서로 공개" not in text
        assert "상대가 선택을 구체화하면" not in text
        assert "상대가 현재의 선택을 새로 확인해 주면" not in text
        assert "상대가 행동으로 반응하면" not in text


def test_non_sera_video_calls_have_character_specific_boundaries_not_copied_hotel_rules() -> None:
    sera_only_terms = ("호텔 이용", "직원 지시", "차량", "계층", "옷차림·친구")
    for character_uid, expected in EXPECTED_GRAPH.items():
        if expected["persona"] == "park-sera-r7":
            continue
        quest = _load("quest", str(expected["quest"]))
        video = quest["chapters"][-1]
        chapter = _load("chapter", video["chapterRevision"])
        bundle = _load("bundle", chapter["splitPromptBundleRevision"])
        dialogue = bundle["dialogue"]["contract"]
        assert not any(term in dialogue for term in sera_only_terms), (character_uid, dialogue)
        assert quest["display"]["name"] not in ("이서연는", "이하은는", "한소민는", "서지안는")


def test_personas_remove_template_tails_bad_particles_and_known_wrong_emotion_labels() -> None:
    template_tails = (
        "관심을 안전하게 건네려는 변형",
        "거절을 자기 가치의 판결로 읽는 데서 갈라진다",
    )
    bad_particles = ("안도은", "기대은", "장난기은", "신뢰은")
    wrong_label_claims = (
        "감정은 서운함이다. 기쁜 친밀감",
        "감정은 따뜻한 확신이다. 호감의 표현과 자신의 속도를 대신 정하려는 압박",
        "감정은 경계심이다. 완벽하게 정리된 모습이 아니어도",
        "감정은 조심스러운 신뢰이다. 하은은 현재의 거절",
        "감정은 방어적인 장난기이다. 지안은 지적된 행동",
    )
    formula_claims = (
        "상대의 말에 직접 반응한 뒤 자기 이야기 하나를 보탠다",
        "상대의 현재 선택을 다시 들을 수 있는 감정으로 바뀐다",
        "이와 달리 상대가 현재의 선택이나 경계를 명확히 밝히는 발화는",
        "'다시 한 번만요'",
        "'여기서 멈출게요",
        "'나쁘지 않네'",
    )

    for expected in EXPECTED_GRAPH.values():
        persona = _load("persona", str(expected["persona"]))
        text = _text(persona)
        assert not any(tail in text for tail in template_tails)
        assert not any(particle in text for particle in bad_particles)
        assert not any(label in text for label in wrong_label_claims)
        assert not any(formula in text for formula in formula_claims)
        assert "관계 단계와 무관하게 유지" in persona["expression"]["voice"][0]


def test_relationship_profiles_do_not_force_disclosure_recipes_into_ordinary_replies() -> None:
    formula_fragments = (
        "먼저 자신이 실제로 관찰한 한 가지",
        "먼저 지금 장면의 구체적인 기억 하나",
        "먼저 지금 느끼는 감정을 짧게 드러내고",
        "먼저 자신이 실제로 한 실수와 책임 범위",
        "그 순서로 공개",
        "상대가 선택을 구체화하면",
        "상대가 행동으로 반응하면",
    )
    for expected in EXPECTED_GRAPH.values():
        for profile_revision in expected["profiles"]:
            profile = _load("profile", str(profile_revision))
            text = _text(profile)
            assert not any(fragment in text for fragment in formula_fragments)


def test_candidate_r1_specific_defect_sources_are_removed() -> None:
    sera_ch2_profile = _load("profile", "park-sera-date-hotel-cafe-r6")
    sera_ch2_bundle = _load("bundle", "park-sera-date-hotel-cafe-r14")
    sera_text = _text(sera_ch2_profile) + _text(sera_ch2_bundle)
    assert "처음 두 응답 안" not in sera_text
    assert "오늘착장" not in sera_text
    assert "골라주는 대로" not in sera_text
    assert "사용자가 직접 말하지 않은 옷차림" in sera_ch2_bundle["dialogue"]["contract"]

    jian_ch1_profile = _load("profile", "seo-jian-study-library-r4")
    jian_ch1_chapter = _load("chapter", "seo-jian-study-library-v15")
    jian_ch1_bundle = _load("bundle", "seo-jian-study-library-r12")
    jian_ch1_text = _text(jian_ch1_profile) + _text(jian_ch1_chapter) + _text(jian_ch1_bundle)
    assert "열람실과 그 층의 복도, 그리고 잠시 나와 서 있는 도서관 앞" not in jian_ch1_text
    assert "현재 위치는 도서관 앞" in jian_ch1_text
    assert "열람실과 복도는 이전 공부 장소" in jian_ch1_text

    jian_video_bundle = _load("bundle", "seo-jian-video-call-r2")
    assert "이전 존댓말 이력" in jian_video_bundle["dialogue"]["contract"]
    assert "존댓말로 되돌리지 않는다" in jian_video_bundle["dialogue"]["contract"]

    somin_ch1_bundle = _load("bundle", "han-somin-first-meeting-cafe-r12")
    assert "사용자의 다음 만남 제안" in somin_ch1_bundle["dialogue"]["contract"]
    assert "일정이나 시간대를 확정하지 않는다" in somin_ch1_bundle["dialogue"]["contract"]
