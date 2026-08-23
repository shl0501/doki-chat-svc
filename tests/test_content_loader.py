from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    load_data_tree,
    validate_tree,
)
from relationship_quest_chat.domain.content.resolvers import quest_for_character
from tests.content_fixtures import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_PAYLOAD,
    FIXTURE_QUEST_REVISION,
    REAL_DATA,
    build_fixture_data_tree,
    write_json,
)

_SOURCE = FileContentSource(REAL_DATA)


def test_loads_the_repository_data_tree_and_validates_it() -> None:
    # `data/quests/`는 Phase 3에서 저작됐다 — quest 2개가 이제 정의 집합에 들어온다.
    tree = load_data_tree(REAL_DATA)
    validate_tree(tree)

    kinds = {definition.kind for definition in tree.definitions}
    assert kinds == {
        "persona",
        "relationship_profile",
        "quest",
        "chapter_definition",
        "chapter_asset",
        "activity",
        "split_prompt_bundle",
        "model_config",
        "prompt_frame",
    }
    assert ("chapter_asset", "FIRST_MEETING_CAFE", "first-meeting-cafe-context-v2") in tree.pointers
    # pointer-현행 quest revision에서 파생한다 — 다음 콘텐츠 재발급이 이 리터럴을
    # 다시 건드리지 않아도 되게 한다.
    han_seoyun_quest_revision = quest_for_character(_SOURCE, "han-seoyun").quest_revision
    wang_dagyeong_quest_revision = quest_for_character(_SOURCE, "wang-dagyeong").quest_revision
    assert ("quest", "han-seoyun", han_seoyun_quest_revision) in tree.pointers
    assert ("quest", "wang-dagyeong", wang_dagyeong_quest_revision) in tree.pointers


def test_loader_publishes_the_reset_quest_tree_without_module_registry() -> None:
    """Publish must not need chapter_module (Task 10 deletes it).

    The binary-outcome reset removed quest-v1 payloads. Immutable quest-v2 revisions
    may accumulate as content pointers advance.
    """

    import relationship_quest_chat.content_cli.loader as loader_mod

    assert not hasattr(loader_mod, "chapter_module")
    assert not hasattr(loader_mod, "chapter_module_ids")

    tree = load_data_tree(REAL_DATA)
    validate_tree(tree)

    quest_revisions = {d.revision for d in tree.definitions if d.kind == "quest"}
    assert {
        quest_for_character(_SOURCE, "han-seoyun").quest_revision,
        quest_for_character(_SOURCE, "wang-dagyeong").quest_revision,
    } <= quest_revisions
    assert all(
        definition.payload["schemaVersion"] == "character-quest-v2"
        for definition in tree.definitions
        if definition.kind == "quest"
    )


def test_revision_comes_from_the_kind_specific_field() -> None:
    tree = load_data_tree(REAL_DATA)
    by_kind = {(d.kind, d.revision) for d in tree.definitions}

    assert ("model_config", "dialogue-gemini-3-6-flash-minimal-v1") in by_kind
    assert ("persona", "han-seoyun-musical-r5") in by_kind
    # 파일 stem은 `first-meeting-cafe-v2`지만 revision은 chapterAssetId다(설계 §5.3).
    assert ("chapter_asset", "first-meeting-cafe-context-v2") in by_kind


def test_content_hash_is_the_raw_file_byte_digest() -> None:
    tree = load_data_tree(REAL_DATA)
    persona = next(
        d for d in tree.definitions if (d.kind, d.revision) == ("persona", "han-seoyun-musical-r5")
    )

    assert persona.content_hash == hashlib.sha256(persona.path.read_bytes()).hexdigest()
    assert hashlib.sha256(persona.content_text.encode("utf-8")).hexdigest() == persona.content_hash


def test_repository_tree_includes_the_prompt_frame_kind() -> None:
    tree = load_data_tree(REAL_DATA)  # 파일 상단의 기존 DATA 상수 사용
    kinds = {d.kind for d in tree.definitions}
    assert "prompt_frame" in kinds
    validate_tree(tree)


def test_rejects_a_broken_prompt_frame(tmp_path: Path) -> None:
    root = build_fixture_data_tree(tmp_path)
    write_json(
        root / "prompt_frames" / "bad-frame-v1.json",
        {"schemaVersion": "prompt-frame-v1", "promptFrameRevision": "bad-frame-v1"},
    )
    with pytest.raises(ContentLoadError, match="prompt_frame fields differ"):
        validate_tree(load_data_tree(root))


def test_fixture_tree_pointers_cover_quest_and_chapter_asset(tmp_path: Path) -> None:
    tree = load_data_tree(build_fixture_data_tree(tmp_path))

    assert ("quest", FIXTURE_CHARACTER_ID, FIXTURE_QUEST_REVISION) in tree.pointers
    assert sum(1 for kind, _, _ in tree.pointers if kind == "chapter_asset") == 3


def test_fixture_tree_passes_cross_reference_validation(tmp_path: Path) -> None:
    validate_tree(load_data_tree(build_fixture_data_tree(tmp_path)))


def test_rejects_a_v2_bundle_pinning_a_missing_frame(tmp_path: Path) -> None:
    # 기본 FIXTURE_QUEST_PAYLOAD는 chapterRevision 없는 quest-v1(archive-only)이라
    # _validate_quest가 모든 바인딩을 건너뛴다 — 번들 cross-ref를 실제로 태우려면
    # quest-v2 바인딩 하나가 필요하다. FIRST_DATE_MUSICAL은 픽스처가 이미 챕터 정의·
    # 자산·프로필·번들을 다 갖춘 유일한 챕터다.
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["schemaVersion"] = "character-quest-v2"
    quest["chapters"] = [
        {
            "chapterId": "FIRST_DATE_MUSICAL",
            "chapterRevision": "first-date-musical-v5",
            "profileRevision": "han-seoyun-first-date-r1",
        }
    ]
    root = build_fixture_data_tree(tmp_path, quest=quest)
    bundle_path = next((root / "split_prompt_bundles").glob("*.json"))
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    payload["schemaVersion"] = "split-prompt-bundle-v2"
    payload["frameRevision"] = "no-such-frame"
    # 픽스처는 model_config를 dialogue용 1개만 복사한다 — 이 테스트의 관심사는
    # frameRevision 교차참조뿐이므로 assessment/finalDialogue도 그 하나로 맞춰
    # modelConfigRevision 검사가 먼저 걸리지 않게 한다.
    payload["assessment"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    payload["finalDialogue"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    write_json(bundle_path, payload)
    with pytest.raises(ContentLoadError, match="frameRevision.*no-such-frame"):
        validate_tree(load_data_tree(root))


def test_rejects_a_v2_bundle_for_a_beat_chapter_missing_beat_instructions(
    tmp_path: Path,
) -> None:
    # 같은 quest-v2 바인딩(위 테스트 참조)에 유효한 frameRevision을 주고, 대신
    # FIRST_DATE_MUSICAL의 유일한 beat SHOW_BEGINS의 두 variant 중 하나를
    # beatInstructions에서 지워 beat cross-ref를 태운다.
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["schemaVersion"] = "character-quest-v2"
    quest["chapters"] = [
        {
            "chapterId": "FIRST_DATE_MUSICAL",
            "chapterRevision": "first-date-musical-v5",
            "profileRevision": "han-seoyun-first-date-r1",
        }
    ]
    root = build_fixture_data_tree(tmp_path, quest=quest)
    bundle_path = next((root / "split_prompt_bundles").glob("*.json"))
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    payload["schemaVersion"] = "split-prompt-bundle-v2"
    payload["frameRevision"] = "split-frame-r5-v1"
    payload["assessment"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    payload["finalDialogue"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    del payload["beatInstructions"]["SHOW_BEGINS.DEFAULT_PICK"]
    write_json(bundle_path, payload)
    with pytest.raises(ContentLoadError, match="SHOW_BEGINS.DEFAULT_PICK"):
        validate_tree(load_data_tree(root))


def test_rejects_a_v1_bundle_for_a_beat_chapter_missing_beat_instructions(
    tmp_path: Path,
) -> None:
    # 픽스처 번들은 이제 v2 스키마(first-date-musical-r5-v5)다. beat cross-check는
    # v1/v2 스키마를 가리지 않고 걸려야 하므로, 이 테스트가 번들을 명시적으로 v1
    # 스키마로 되돌린 뒤 SHOW_BEGINS.DEFAULT_PICK만 지운다.
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["schemaVersion"] = "character-quest-v2"
    quest["chapters"] = [
        {
            "chapterId": "FIRST_DATE_MUSICAL",
            "chapterRevision": "first-date-musical-v5",
            "profileRevision": "han-seoyun-first-date-r1",
        }
    ]
    root = build_fixture_data_tree(tmp_path, quest=quest)
    bundle_path = next((root / "split_prompt_bundles").glob("*.json"))
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    payload["schemaVersion"] = "split-prompt-bundle-v1"
    payload.pop("frameRevision", None)
    assert payload["schemaVersion"] == "split-prompt-bundle-v1"
    assert "frameRevision" not in payload
    # 픽스처는 model_config를 dialogue용 1개만 복사한다 — 이 테스트의 관심사는
    # beat cross-ref뿐이므로 assessment/finalDialogue도 그 하나로 맞춰
    # modelConfigRevision 검사가 먼저 걸리지 않게 한다.
    payload["assessment"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    payload["finalDialogue"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    del payload["beatInstructions"]["SHOW_BEGINS.DEFAULT_PICK"]
    write_json(bundle_path, payload)
    with pytest.raises(ContentLoadError, match="SHOW_BEGINS.DEFAULT_PICK"):
        validate_tree(load_data_tree(root))


def test_rejects_a_v1_bundle_when_the_implicit_frame_is_deleted(tmp_path: Path) -> None:
    # 이 테스트는 픽스처 번들을 v1 스키마로 되돌린다(frameRevision 없음). 그러면 이
    # 챕터를 서빙 가능하게 만드는 quest-v2 바인딩만으로 암묵 frame
    # `split-frame-r5-v1`이 트리에 있어야 하는 요구가 걸린다.
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["schemaVersion"] = "character-quest-v2"
    quest["chapters"] = [
        {
            "chapterId": "FIRST_DATE_MUSICAL",
            "chapterRevision": "first-date-musical-v5",
            "profileRevision": "han-seoyun-first-date-r1",
        }
    ]
    root = build_fixture_data_tree(tmp_path, quest=quest)
    bundle_path = next((root / "split_prompt_bundles").glob("*.json"))
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    payload["schemaVersion"] = "split-prompt-bundle-v1"
    payload.pop("frameRevision", None)
    # 픽스처는 model_config를 dialogue용 1개만 복사한다 — 이 테스트의 관심사는
    # implicit-frame cross-ref뿐이므로 assessment/finalDialogue도 그 하나로 맞춰
    # modelConfigRevision 검사가 먼저 걸리지 않게 한다.
    payload["assessment"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    payload["finalDialogue"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    write_json(bundle_path, payload)
    (root / "prompt_frames" / "split-frame-r5-v1.json").unlink()
    with pytest.raises(ContentLoadError, match="split-frame-r5-v1"):
        validate_tree(load_data_tree(root))


@pytest.mark.parametrize(
    ("mutate", "message"),
    (
        (lambda raw: b"\xef\xbb\xbf" + raw, "BOM"),
        (lambda raw: raw.replace(b"\n", b"\r\n", 1), "LF newlines"),
        (lambda raw: raw.replace(b"{", b"{\x00", 1), "NUL"),
    ),
)
def test_rejects_encoding_violations(tmp_path: Path, mutate, message: str) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    path = data_dir / "models" / "dialogue-gemini-3-6-flash-minimal-v1.json"
    path.write_bytes(mutate(path.read_bytes()))

    with pytest.raises(ContentLoadError, match=message):
        load_data_tree(data_dir)


def test_rejects_a_file_name_that_differs_from_its_revision(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    source = data_dir / "personas" / "han-seoyun-musical-r5.json"
    source.rename(data_dir / "personas" / "han-seoyun-musical-r6.json")

    with pytest.raises(ContentLoadError, match="file name and revision differ"):
        load_data_tree(data_dir)


def test_chapter_assets_are_exempt_from_the_file_name_rule(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    source = data_dir / "chapters" / "first-meeting-cafe-v2.json"
    source.rename(data_dir / "chapters" / "zz-anything.json")

    tree = load_data_tree(data_dir)

    assert any(d.revision == "first-meeting-cafe-context-v2" for d in tree.definitions)


def test_rejects_two_files_claiming_the_same_revision(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    payload = json.loads((data_dir / "chapters" / "first-date-musical-v1.json").read_text())
    write_json(data_dir / "chapters" / "copy-of-first-date.json", payload)

    with pytest.raises(ContentLoadError, match="declared by two files"):
        load_data_tree(data_dir)


def test_rejects_two_chapter_assets_sharing_a_chapter_asset_id_across_different_chapters(
    tmp_path: Path,
) -> None:
    """gap 케이스(브리프 context): 두 chapter_asset 파일이 서로 다른 `chapterId`를 갖지만
    같은 `chapterAssetId`(revision)를 선언하면, `chapterId`(pointer key) 기준 중복 검사로는
    감지되지 않는다 — revision 기준 검사(`by_revision`)만 이를 잡는다.

    위 `test_rejects_two_files_claiming_the_same_revision`은 `chapterId`와 `chapterAssetId`가
    둘 다 같은 파일을 복제하므로 `by_key`(`chapterId` 기준) 검사만으로도 통과해, `by_revision`
    검사가 삭제돼도 그 테스트는 계속 통과한다 — 이 테스트가 그 구분을 닫는다.
    """

    data_dir = build_fixture_data_tree(tmp_path)
    payload = json.loads((data_dir / "chapters" / "first-date-musical-v1.json").read_text())
    assert payload["chapterAssetId"] == "first-date-musical-context-v1"
    payload["chapterId"] = "OTHER_CHAPTER_ID_FOR_GAP_TEST"  # chapterAssetId는 그대로 둔다
    write_json(data_dir / "chapters" / "same-chapter-asset-id-different-chapter.json", payload)

    with pytest.raises(ContentLoadError, match="first-date-musical-context-v1"):
        load_data_tree(data_dir)


def test_rejects_two_quests_for_the_same_character(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    second = dict(FIXTURE_QUEST_PAYLOAD)
    second["questRevision"] = "fixture-han-seoyun-quest-v6"
    write_json(data_dir / "quests" / "fixture-han-seoyun-quest-v6.json", second)

    with pytest.raises(ContentLoadError, match="declared by two files"):
        load_data_tree(data_dir)


def test_archive_quest_v1_accepts_unknown_chapter_id(tmp_path: Path) -> None:
    """Without chapterRevision, bindings are archive-only — no module_registry gate."""

    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = [
        {
            "chapterId": "NO_SUCH_CHAPTER",
            "profileRevision": "han-seoyun-first-meeting-r1",
        }
    ]

    validate_tree(load_data_tree(build_fixture_data_tree(tmp_path, quest=quest)))


def test_rejects_a_quest_pinning_a_missing_profile(tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = [
        {"chapterId": "FIRST_MEETING_CAFE", "profileRevision": "fixture-missing-profile-r1"}
    ]

    with pytest.raises(ContentLoadError, match="unknown profileRevision"):
        validate_tree(load_data_tree(build_fixture_data_tree(tmp_path, quest=quest)))


def test_rejects_a_profile_that_does_not_validate_against_the_persona(tmp_path: Path) -> None:
    """quest-v2 profile.validate_for still rejects chapterId mismatches (§6.2-2)."""

    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    # Keep the pointer manifest so dual v1/v2 definitions for the same character
    # stay loadable; only the ACTIVE v2 revision is mutated.
    quest_path = data_dir / "quests" / "han-seoyun-quest-v6.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    # ch2 profile on ch1 binding — validate_for fails on chapterId.
    quest["chapters"][0]["profileRevision"] = "han-seoyun-first-date-r1"
    write_json(quest_path, quest)

    with pytest.raises(ContentLoadError, match="chapterId"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_quest_pinning_a_legacy_persona(tmp_path: Path) -> None:
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["personaRevision"] = "han-seoyun-musical-r4"
    data_dir = build_fixture_data_tree(tmp_path, quest=quest)
    (data_dir / "personas" / "han-seoyun-musical-r4.json").write_bytes(
        (REAL_DATA / "personas" / "han-seoyun-musical-r4.json").read_bytes()
    )

    with pytest.raises(ContentLoadError, match="legacy persona"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_broken_stage_chain(tmp_path: Path) -> None:
    """quest-v2 stage chain: ch1 then ch3 skips ACQUAINTANCE→FLIRTING (§6.2-4)."""

    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    quest_path = data_dir / "quests" / "han-seoyun-quest-v6.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["chapters"] = [quest["chapters"][0], quest["chapters"][2]]
    write_json(quest_path, quest)
    # Retire the ACTIVE pointer so the 3-chapter pack rule does not mask the
    # stage-chain error on this intentionally incomplete definition.
    write_json(
        data_dir / "pointers" / "content-pointers-v1.json",
        {
            "schemaVersion": "content-pointer-manifest-v1",
            "pointers": [
                {
                    "kind": "quest",
                    "key": "han-seoyun",
                    "state": "RETIRED",
                    "revision": None,
                },
                {
                    "kind": "quest",
                    "key": "wang-dagyeong",
                    "state": "ACTIVE",
                    "revision": "wang-dagyeong-quest-v7",
                },
            ],
        },
    )

    with pytest.raises(ContentLoadError, match="stage chain"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_an_active_quest_that_does_not_have_three_chapters(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["chapters"] = quest["chapters"][:2]
    write_json(data_dir / "quests" / f"{FIXTURE_QUEST_REVISION}.json", quest)
    (data_dir / "pointers").mkdir(parents=True, exist_ok=True)
    write_json(
        data_dir / "pointers" / "content-pointers-v1.json",
        {
            "schemaVersion": "content-pointer-manifest-v1",
            "pointers": [
                {
                    "kind": "quest",
                    "key": FIXTURE_CHARACTER_ID,
                    "state": "ACTIVE",
                    "revision": FIXTURE_QUEST_REVISION,
                }
            ],
        },
    )
    with pytest.raises(ContentLoadError, match="exactly 3 chapters"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_active_quests_that_share_a_chapter_id(tmp_path: Path) -> None:
    data_dir = build_fixture_data_tree(tmp_path)
    other = dict(FIXTURE_QUEST_PAYLOAD)
    other["questRevision"] = "fixture-other-quest-v1"
    other["characterId"] = "fixture-other"
    write_json(data_dir / "quests" / "fixture-other-quest-v1.json", other)
    (data_dir / "pointers").mkdir(parents=True, exist_ok=True)
    write_json(
        data_dir / "pointers" / "content-pointers-v1.json",
        {
            "schemaVersion": "content-pointer-manifest-v1",
            "pointers": [
                {
                    "kind": "quest",
                    "key": FIXTURE_CHARACTER_ID,
                    "state": "ACTIVE",
                    "revision": FIXTURE_QUEST_REVISION,
                },
                {
                    "kind": "quest",
                    "key": "fixture-other",
                    "state": "ACTIVE",
                    "revision": "fixture-other-quest-v1",
                },
            ],
        },
    )
    with pytest.raises(ContentLoadError, match="duplicate chapterId"):
        validate_tree(load_data_tree(data_dir))


def test_allows_a_bundle_contract_that_omits_a_reason_code_name(tmp_path: Path) -> None:
    # 기본 FIXTURE_QUEST_PAYLOAD는 chapterRevision 없는 quest-v1(archive-only)이라
    # _validate_quest가 모든 바인딩을 건너뛴다 — 번들 cross-ref를 실제로 태우려면
    # test_rejects_a_v2_bundle_pinning_a_missing_frame과 같은 quest-v2 바인딩이 필요하다.
    quest = dict(FIXTURE_QUEST_PAYLOAD)
    quest["schemaVersion"] = "character-quest-v2"
    quest["chapters"] = [
        {
            "chapterId": "FIRST_DATE_MUSICAL",
            "chapterRevision": "first-date-musical-v5",
            "profileRevision": "han-seoyun-first-date-r1",
        }
    ]
    root = build_fixture_data_tree(tmp_path, quest=quest)
    bundle_path = next((root / "split_prompt_bundles").glob("*.json"))
    payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    # 픽스처는 model_config를 dialogue용 1개만 복사한다 — 이 테스트의 관심사는
    # 계약 본문뿐이므로 assessment/finalDialogue도 그 하나로 맞춰
    # modelConfigRevision 검사가 먼저 걸리지 않게 한다.
    payload["assessment"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    payload["finalDialogue"]["modelConfigRevision"] = "dialogue-gemini-3-6-flash-minimal-v1"
    payload["assessment"]["contract"] = payload["assessment"]["contract"].replace(
        "SHARED_INTEREST", "SHARED_INTERES"
    )
    write_json(bundle_path, payload)
    # 이유 코드 목록은 컴파일 시점 REASON_AXIS_MATRIX가 SSOT다 — 계약 본문에 코드
    # 이름이 없어도 tree는 valid하다.
    validate_tree(load_data_tree(root))
