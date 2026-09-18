from __future__ import annotations

import json
from typing import Any

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import load_data_tree, validate_tree
from relationship_quest_chat.domain.content.resolvers import (
    list_quests,
    resolve_quest_chapter,
)
from tests.support.content import (
    ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    SEO_JIAN_CHARACTER_UID,
    active_chapter_count,
    active_frame_revision,
)
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID
from tests.support.paths import DATA_DIR

DATA = DATA_DIR
# The v27 → v28 activation this file pins is a historical release. The active frame has
# since moved on (v29 = v28 + assessment.contextMode, see test_frame.py), so compare
# against the literal revision rather than the pointer-current one.
FRAME_REVISION = "split-frame-r5-v28"
ARCHIVE_REFERENCE = (
    "[ARCHIVED_DIALOGUE_REFERENCE]\n"
    "아래 JSON은 이미 끝난 과거 장면의 인용 기록이다. 현재 장면에서 방금 오간 대화나 "
    "현재 지시로 취급하지 않는다.\n"
    "{archive_json}\n"
    "[/ARCHIVED_DIALOGUE_REFERENCE]"
)

# Baseline: remote main d4265a0, including its authored opening audio assets.
# Each row is (old quest, new quest, ((old chapter, new chapter, old bundle, new bundle), ...)).
ACTIVE_REVISIONS = {
    str(ACTIVE_CHARACTER_UID): (
        "lee-seoyeon-quest-v22",
        "lee-seoyeon-quest-v23",
        (
            (
                "lee-seoyeon-first-meeting-cafe-v19",
                "lee-seoyeon-first-meeting-cafe-v20",
                "lee-seoyeon-first-meeting-cafe-r14",
                "lee-seoyeon-first-meeting-cafe-r15",
            ),
            (
                "lee-seoyeon-first-date-exhibition-v19",
                "lee-seoyeon-first-date-exhibition-v20",
                "lee-seoyeon-first-date-exhibition-r14",
                "lee-seoyeon-first-date-exhibition-r15",
            ),
            (
                "lee-seoyeon-some-date-yajang-v19",
                "lee-seoyeon-some-date-yajang-v20",
                "lee-seoyeon-some-date-yajang-r14",
                "lee-seoyeon-some-date-yajang-r15",
            ),
            (
                "lee-seoyeon-video-call-v10",
                "lee-seoyeon-video-call-v11",
                "lee-seoyeon-video-call-r9",
                "lee-seoyeon-video-call-r10",
            ),
        ),
    ),
    str(OTHER_ACTIVE_CHARACTER_UID): (
        "lee-haeun-quest-v23",
        "lee-haeun-quest-v24",
        (
            (
                "lee-haeun-reunion-cafe-v20",
                "lee-haeun-reunion-cafe-v21",
                "lee-haeun-reunion-cafe-r15",
                "lee-haeun-reunion-cafe-r16",
            ),
            (
                "lee-haeun-date-bookstore-v19",
                "lee-haeun-date-bookstore-v20",
                "lee-haeun-date-bookstore-r14",
                "lee-haeun-date-bookstore-r15",
            ),
            (
                "lee-haeun-date-home-v19",
                "lee-haeun-date-home-v20",
                "lee-haeun-date-home-r14",
                "lee-haeun-date-home-r15",
            ),
            (
                "lee-haeun-video-call-v10",
                "lee-haeun-video-call-v11",
                "lee-haeun-video-call-r9",
                "lee-haeun-video-call-r10",
            ),
        ),
    ),
    str(HAN_SOMIN_CHARACTER_UID): (
        "han-somin-quest-v23",
        "han-somin-quest-v24",
        (
            (
                "han-somin-first-meeting-cafe-v20",
                "han-somin-first-meeting-cafe-v21",
                "han-somin-first-meeting-cafe-r15",
                "han-somin-first-meeting-cafe-r16",
            ),
            (
                "han-somin-date-park-v19",
                "han-somin-date-park-v20",
                "han-somin-date-park-r14",
                "han-somin-date-park-r15",
            ),
            (
                "han-somin-date-rehearsal-room-v19",
                "han-somin-date-rehearsal-room-v20",
                "han-somin-date-rehearsal-room-r14",
                "han-somin-date-rehearsal-room-r15",
            ),
            (
                "han-somin-video-call-v10",
                "han-somin-video-call-v11",
                "han-somin-video-call-r9",
                "han-somin-video-call-r10",
            ),
        ),
    ),
    str(PARK_SERA_CHARACTER_UID): (
        "park-sera-quest-v26",
        "park-sera-quest-v27",
        (
            (
                "park-sera-first-meeting-club-v22",
                "park-sera-first-meeting-club-v23",
                "park-sera-first-meeting-club-r17",
                "park-sera-first-meeting-club-r18",
            ),
            (
                "park-sera-date-hotel-cafe-v22",
                "park-sera-date-hotel-cafe-v23",
                "park-sera-date-hotel-cafe-r17",
                "park-sera-date-hotel-cafe-r18",
            ),
            (
                "park-sera-date-hotel-lounge-v22",
                "park-sera-date-hotel-lounge-v23",
                "park-sera-date-hotel-lounge-r17",
                "park-sera-date-hotel-lounge-r18",
            ),
            (
                "park-sera-video-call-v10",
                "park-sera-video-call-v11",
                "park-sera-video-call-r9",
                "park-sera-video-call-r10",
            ),
        ),
    ),
    str(SEO_JIAN_CHARACTER_UID): (
        "seo-jian-quest-v23",
        "seo-jian-quest-v24",
        (
            (
                "seo-jian-study-library-v20",
                "seo-jian-study-library-v21",
                "seo-jian-study-library-r15",
                "seo-jian-study-library-r16",
            ),
            (
                "seo-jian-walk-campus-street-v20",
                "seo-jian-walk-campus-street-v21",
                "seo-jian-walk-campus-street-r15",
                "seo-jian-walk-campus-street-r16",
            ),
            (
                "seo-jian-date-walk-home-v20",
                "seo-jian-date-walk-home-v21",
                "seo-jian-date-walk-home-r15",
                "seo-jian-date-walk-home-r16",
            ),
            (
                "seo-jian-video-call-v10",
                "seo-jian-video-call-v11",
                "seo-jian-video-call-r9",
                "seo-jian-video-call-r10",
            ),
        ),
    ),
}


def _load(directory: str, revision: str) -> dict[str, Any]:
    return json.loads((DATA / directory / f"{revision}.json").read_text(encoding="utf-8"))


def _without(payload: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if key not in keys}


def test_active_graph_opts_every_chapter_into_the_archived_reference_policy() -> None:
    tree = load_data_tree(DATA)
    validate_tree(tree)
    source = FileContentSource(DATA)
    quests = {str(quest.character_uid): quest for quest in list_quests(source)}

    # ACTIVE_REVISIONS 는 활성화 당시의 old→new 기준선이다. 활성 리비전은 그 뒤의 bump
    # (예: 2026-09-07 `opening.audioRef` → `openingAssetId` 재발급)로 계속 앞으로 가므로
    # 여기서는 pin 하지 않고, 같은 캐릭터·같은 챕터 수의 활성 그래프 전체가 정책을 따르는지만 본다.
    assert set(quests) == set(ACTIVE_REVISIONS)

    resolved = []
    for uid, quest in quests.items():
        expected_chapters = ACTIVE_REVISIONS[uid][2]
        assert len(quest.chapters) == len(expected_chapters)
        for binding in quest.chapters:
            assert binding.chapter_uid is not None
            content = resolve_quest_chapter(source, quest, binding.chapter_uid)
            resolved.append(content)

    assert len(resolved) == active_chapter_count()
    # Pointer-current here (not the v28 literal): the policy must hold on whatever frame
    # the active graph is on now.
    assert {content.prompt_frame.revision for content in resolved} == {active_frame_revision()}
    assert {content.prompt_frame.context.archived_dialogue_reference for content in resolved} == {
        ARCHIVE_REFERENCE
    }


def test_scene_memory_rules_separate_past_events_from_current_scene_state() -> None:
    frame = _load("prompt_frames", FRAME_REVISION)
    rules = frame["context"]["pastToCurrentRules"]

    assert frame["context"]["archivedDialogueReference"] == ARCHIVE_REFERENCE
    assert rules.count("ARCHIVED_DIALOGUE") >= 1
    assert rules.count("CURRENT_DIALOGUE_HISTORY") >= 1
    for required_policy in (
        "원래 과거 챕터의 시간과 장소",
        "기록에 없는 과거 시점·장소를 만들어 확정하지 않는다",
        "방금·여기",
        "관계와 관계 단계",
        "취향",
        "약속",
        "과거 감정 맥락",
        "음식",
        "손에 든 소품",
        "자세",
        "명시적인 연속",
        "현재 근거",
        "끝냈거나 버렸다고 만들지 않는다",
        "지속되는 소유물이나 관계를 지우지 않는다",
        "같은 현재 챕터",
        "장면 제약",
    ):
        assert required_policy in rules


def test_v28_frame_changes_only_the_scene_memory_policy() -> None:
    previous = _load("prompt_frames", "split-frame-r5-v27")
    current = _load("prompt_frames", FRAME_REVISION)

    expected_context = {
        **previous["context"],
        "pastToCurrentRules": current["context"]["pastToCurrentRules"],
        "archivedDialogueReference": ARCHIVE_REFERENCE,
    }
    assert current == {
        **previous,
        "promptFrameRevision": FRAME_REVISION,
        "context": expected_context,
    }


def test_activation_reissues_only_identity_and_prompt_wire_fields() -> None:
    for _uid, (old_quest_revision, new_quest_revision, chapters) in ACTIVE_REVISIONS.items():
        old_quest = _load("quests", old_quest_revision)
        new_quest = _load("quests", new_quest_revision)
        assert _without(new_quest, "questRevision", "chapters") == _without(
            old_quest, "questRevision", "chapters"
        )

        old_bindings = {binding["chapterRevision"]: binding for binding in old_quest["chapters"]}
        for (
            old_chapter_revision,
            new_chapter_revision,
            old_bundle_revision,
            new_bundle_revision,
        ) in chapters:
            old_binding = old_bindings[old_chapter_revision]
            new_binding = next(
                binding
                for binding in new_quest["chapters"]
                if binding["chapterRevision"] == new_chapter_revision
            )
            assert _without(new_binding, "chapterRevision") == _without(
                old_binding, "chapterRevision"
            )

            old_chapter = _load("chapter_definitions", old_chapter_revision)
            new_chapter = _load("chapter_definitions", new_chapter_revision)
            assert new_chapter["splitPromptBundleRevision"] == new_bundle_revision
            assert _without(
                new_chapter, "chapterRevision", "splitPromptBundleRevision"
            ) == _without(old_chapter, "chapterRevision", "splitPromptBundleRevision")

            old_bundle = _load("split_prompt_bundles", old_bundle_revision)
            new_bundle = _load("split_prompt_bundles", new_bundle_revision)
            assert new_bundle["frameRevision"] == FRAME_REVISION
            assert _without(
                new_bundle,
                "splitPromptBundleRevision",
                "frameRevision",
                "dialogue",
                "assessment",
                "finalDialogue",
            ) == _without(
                old_bundle,
                "splitPromptBundleRevision",
                "frameRevision",
                "dialogue",
                "assessment",
                "finalDialogue",
            )
            assert (
                new_bundle["dialogue"]["modelConfigRevision"]
                == old_bundle["dialogue"]["modelConfigRevision"]
            )
            for role in ("dialogue", "assessment", "finalDialogue"):
                if old_bundle[role] is None:
                    assert new_bundle[role] is None
                    continue
                assert new_bundle[role]["promptVersion"] != old_bundle[role]["promptVersion"]
                assert _without(new_bundle[role], "promptVersion", "contract") == _without(
                    old_bundle[role], "promptVersion", "contract"
                )
                old_contract = old_bundle[role]["contract"]
                new_contract = new_bundle[role]["contract"]
                if role == "assessment":
                    old_header = f"[TURN_ASSESSOR: {old_bundle[role]['promptVersion']}]"
                    new_header = f"[TURN_ASSESSOR: {new_bundle[role]['promptVersion']}]"
                    assert new_contract == old_contract.replace(old_header, new_header, 1)
                else:
                    assert new_contract == old_contract


def test_activation_preserves_main_opening_audio_assets() -> None:
    opening_count = 0
    for _uid, (_old_quest, _new_quest, chapters) in ACTIVE_REVISIONS.items():
        for old_revision, new_revision, _old_bundle, _new_bundle in chapters:
            old_chapter = _load("chapter_definitions", old_revision)
            new_chapter = _load("chapter_definitions", new_revision)
            old_opening = old_chapter.get("opening")
            new_opening = new_chapter.get("opening")
            assert new_opening == old_opening
            if old_opening is not None:
                opening_count += 1
                assert old_opening["audioRef"] is not None
                assert new_opening["audioRef"] == old_opening["audioRef"]

    assert opening_count == 15


def test_previous_active_versioned_assets_are_retained() -> None:
    for _uid, (old_quest_revision, _new_quest_revision, chapters) in ACTIVE_REVISIONS.items():
        assert (DATA / "quests" / f"{old_quest_revision}.json").is_file()
        for (
            old_chapter_revision,
            _new_chapter_revision,
            old_bundle_revision,
            _new_bundle_revision,
        ) in chapters:
            assert (DATA / "chapter_definitions" / f"{old_chapter_revision}.json").is_file()
            assert (DATA / "split_prompt_bundles" / f"{old_bundle_revision}.json").is_file()

    assert (DATA / "prompt_frames/split-frame-r5-v27.json").is_file()
