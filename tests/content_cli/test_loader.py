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
from relationship_quest_chat.domain.content.resolvers import quest_for_character_uid
from tests.support.active_content import active_chapter_revisions, active_quest_revision
from tests.support.content import (
    ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    SEO_JIAN_CHARACTER_UID,
)
from tests.support.content_tree import (
    FIXTURE_CHARACTER_ID,
    FIXTURE_QUEST_PAYLOAD,
    FIXTURE_QUEST_REVISION,
    REAL_DATA,
    build_fixture_data_tree,
    write_json,
)
from tests.support.free_chat_ids import PARK_SERA_CHARACTER_UID
from tests.support.pointer_manifest import materialize_ko_v1

LEE_SEOYEON_UID = str(ACTIVE_CHARACTER_UID)
LEE_HAEUN_UID = str(OTHER_ACTIVE_CHARACTER_UID)

_SOURCE = FileContentSource(REAL_DATA)

# 승격 뒤의 활성 캐릭터 카탈로그와, revision 없이 명시적으로 내려간 donor 캐릭터.
ACTIVE_CHARACTER_UIDS = (
    ACTIVE_CHARACTER_UID,
    OTHER_ACTIVE_CHARACTER_UID,
    HAN_SOMIN_CHARACTER_UID,
    PARK_SERA_CHARACTER_UID,
    SEO_JIAN_CHARACTER_UID,
)
RETIRED_CHARACTER_IDS = ("han-seoyun", "wang-dagyeong", "moon-haewon")


def test_loads_the_repository_data_tree_and_validates_it() -> None:
    # `data/quests/`는 Phase 3에서 저작됐다 — PDF 정본 5인 quest가 정의 집합에 들어온다.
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
    assert all(kind != "chapter_asset" for kind, _, _, _ in tree.pointers)
    # pointer-현행 quest revision에서 파생한다 — 다음 콘텐츠 재발급이 이 리터럴을
    # 다시 건드리지 않아도 되게 한다.
    for character_uid in ACTIVE_CHARACTER_UIDS:
        revision = quest_for_character_uid(_SOURCE, character_uid).quest_revision
        assert ("quest", str(character_uid), "ko", revision) in tree.pointers
    # 내려간 donor 캐릭터는 manifest에서 사라지는 것이 아니라 RETIRED로 남는다 —
    # publish가 조용한 pointer 삭제를 거부하기 때문이다.
    for character_id in RETIRED_CHARACTER_IDS:
        assert ("quest", character_id, "ko") in tree.retired_pointers
        assert all(pointer[1] != character_id for pointer in tree.pointers if pointer[0] == "quest")


def test_loader_publishes_the_reset_quest_tree() -> None:
    """The binary-outcome reset removed quest-v1 payloads. Immutable quest-v2/v3
    revisions may accumulate as content pointers advance.
    """

    tree = load_data_tree(REAL_DATA)
    validate_tree(tree)

    quest_revisions = {d.revision for d in tree.definitions if d.kind == "quest"}
    assert {
        quest_for_character_uid(_SOURCE, character_uid).quest_revision
        for character_uid in ACTIVE_CHARACTER_UIDS
    } <= quest_revisions
    assert all(
        definition.payload["schemaVersion"]
        in {
            "character-quest-v2",
            "character-quest-v3",
            "character-quest-v4",
        }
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

    assert ("quest", FIXTURE_CHARACTER_ID, "ko", FIXTURE_QUEST_REVISION) in tree.pointers
    assert sum(1 for kind, _, _, _ in tree.pointers if kind == "chapter_asset") == 3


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
    """Without chapterRevision, bindings are archive-only — no runtime gate."""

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
    materialize_ko_v1(data_dir)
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
    materialize_ko_v1(data_dir)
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
    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    materialize_ko_v1(data_dir)
    quest_path = data_dir / "quests" / f"{active_quest_revision(LEE_SEOYEON_UID)}.json"
    quest = json.loads(quest_path.read_text(encoding="utf-8"))
    quest["chapters"] = quest["chapters"][:2]
    write_json(quest_path, quest)
    with pytest.raises(ContentLoadError, match="exactly 3 gated chapters"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_active_quests_that_share_a_chapter_uid(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    materialize_ko_v1(data_dir)
    first = json.loads(
        (data_dir / "quests" / f"{active_quest_revision(LEE_SEOYEON_UID)}.json").read_text(
            encoding="utf-8"
        )
    )
    other_path = data_dir / "quests" / f"{active_quest_revision(LEE_HAEUN_UID)}.json"
    other = json.loads(other_path.read_text(encoding="utf-8"))
    other["chapters"][0]["chapterUid"] = first["chapters"][0]["chapterUid"]
    write_json(other_path, other)
    with pytest.raises(ContentLoadError, match="duplicate chapterUid"):
        validate_tree(load_data_tree(data_dir))


@pytest.mark.parametrize("kind", ("quest", "chapter_asset"))
@pytest.mark.parametrize(
    "invalid_key",
    (
        "C6FCA6BA-406F-4EC2-A3DD-9677F7215DFE",
        "c6fca6ba406f4ec2a3dd9677f7215dfe",
        "{c6fca6ba-406f-4ec2-a3dd-9677f7215dfe}",
        "not-a-uuid",
    ),
)
def test_rejects_a_noncanonical_active_uuid_pointer_key(
    tmp_path: Path, kind: str, invalid_key: str
) -> None:
    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    materialize_ko_v1(data_dir)
    manifest_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if kind == "chapter_asset":
        manifest["pointers"].append(
            {
                "kind": "chapter_asset",
                "key": invalid_key,
                "state": "ACTIVE",
                "revision": "first-meeting-cafe-context-v2",
            }
        )
    else:
        target = next(
            item
            for item in manifest["pointers"]
            if item["kind"] == kind and item["state"] == "ACTIVE"
        )
        target["key"] = invalid_key
    write_json(manifest_path, manifest)

    with pytest.raises(
        ContentLoadError, match=f"active {kind} pointer key must be a canonical UUID"
    ):
        validate_tree(load_data_tree(data_dir))


def test_rejects_an_active_pre_v4_quest(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    materialize_ko_v1(data_dir)
    manifest_path = data_dir / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    target = next(
        item
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "ACTIVE"
    )
    target["revision"] = "han-somin-quest-v4"
    write_json(manifest_path, manifest)

    with pytest.raises(ContentLoadError, match="active quest must use character-quest-v4"):
        validate_tree(load_data_tree(data_dir))


@pytest.mark.parametrize("slug_variant", ("omitted", "null", "duplicate", "changed"))
def test_validate_tree_accepts_slug_variants_across_all_active_quests(
    tmp_path: Path, slug_variant: str
) -> None:
    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    materialize_ko_v1(data_dir)
    manifest = json.loads(
        (data_dir / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    revisions = [
        item["revision"]
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "ACTIVE"
    ]
    for index, revision in enumerate(revisions):
        path = data_dir / "quests" / f"{revision}.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        if slug_variant == "omitted":
            payload.pop("characterSlug", None)
            for binding in payload["chapters"]:
                binding.pop("chapterSlug", None)
        elif slug_variant == "null":
            payload["characterSlug"] = None
            for binding in payload["chapters"]:
                binding["chapterSlug"] = None
        elif slug_variant == "duplicate":
            payload["characterSlug"] = "duplicate-character-slug"
            for binding in payload["chapters"]:
                binding["chapterSlug"] = "duplicate-chapter-slug"
        else:
            payload["characterSlug"] = f"changed-character-{index}"
            for chapter_index, binding in enumerate(payload["chapters"]):
                binding["chapterSlug"] = f"changed-chapter-{index}-{chapter_index}"
        write_json(path, payload)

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


# ---------------------------------------------------------------------------
# FREE_CHAT(박세라 영상통화) 교차 참조 — 완화된 quest 형태와 배경 자산의 음성 경로.
# ---------------------------------------------------------------------------

_VIDEO_CALL_DEFINITION = (
    quest_for_character_uid(FileContentSource(REAL_DATA), ACTIVE_CHARACTER_UIDS[3])
    .chapters[-1]
    .chapter_revision
)
_VIDEO_CALL_BUNDLE = "park-sera-video-call-r12"
_VIDEO_CALL_LOUNGE_ASSET = "park-sera-video-call-hotel-lounge-context-r2"


def _real_tree_copy(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    shutil.copytree(REAL_DATA, data_dir)
    materialize_ko_v1(data_dir)
    return data_dir


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_rejects_a_background_that_pins_an_unknown_chapter_asset(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    path = data_dir / "chapter_definitions" / f"{_VIDEO_CALL_DEFINITION}.json"
    payload = _load_json(path)
    payload["scene"]["backgrounds"]["CLUB"] = "park-sera-video-call-club-context-r99"
    write_json(path, payload)

    with pytest.raises(ContentLoadError, match="background CLUB pins an unknown"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_background_asset_that_targets_another_chapter(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    path = data_dir / "chapters" / "park-sera-video-call-club-context-r2.json"
    payload = _load_json(path)
    payload["chapterId"] = "PARK_SERA_FIRST_MEETING_CLUB"
    write_json(path, payload)

    with pytest.raises(ContentLoadError, match="background CLUB targets a different chapter key"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_free_chat_chapter_bound_to_a_bundle_that_keeps_an_assessor(
    tmp_path: Path,
) -> None:
    data_dir = _real_tree_copy(tmp_path)
    path = data_dir / "split_prompt_bundles" / f"{_VIDEO_CALL_BUNDLE}.json"
    payload = _load_json(path)
    donor = _load_json(data_dir / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r11.json")
    # 번들 파서는 assessment/finalDialogue를 함께 null이거나 함께 실체로만 받는다 —
    # 두 역할을 모두 되돌려야 "정의는 FREE_CHAT인데 번들은 평가를 갖는다"에 도달한다.
    payload["assessment"] = donor["assessment"]
    payload["finalDialogue"] = donor["finalDialogue"]
    write_json(path, payload)

    with pytest.raises(ContentLoadError, match="mode and bundle .* roles disagree"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_chapter_mode_chapter_bound_to_a_bundle_without_an_assessor(
    tmp_path: Path,
) -> None:
    data_dir = _real_tree_copy(tmp_path)
    path = data_dir / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r11.json"
    payload = _load_json(path)
    payload["assessment"] = None
    payload["finalDialogue"] = None
    write_json(path, payload)

    with pytest.raises(ContentLoadError, match="mode and bundle .* roles disagree"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_free_chat_bundle_without_an_opening_block(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    path = data_dir / "split_prompt_bundles" / f"{_VIDEO_CALL_BUNDLE}.json"
    payload = _load_json(path)
    payload["dialogue"].pop("openingBlock")
    write_json(path, payload)

    with pytest.raises(ContentLoadError, match="needs dialogue.turnBlock and openingBlock"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_chapter_mode_bundle_that_overrides_the_turn_block(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    free_chat = _load_json(data_dir / "split_prompt_bundles" / f"{_VIDEO_CALL_BUNDLE}.json")
    path = data_dir / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r11.json"
    payload = _load_json(path)
    payload["dialogue"]["turnBlock"] = free_chat["dialogue"]["turnBlock"]
    write_json(path, payload)

    with pytest.raises(ContentLoadError, match="turn block overrides are FREE_CHAT only"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_a_chapter_mode_bundle_that_overrides_the_opening_block(tmp_path: Path) -> None:
    """openingBlock도 turnBlock과 같은 규칙이다 — 컴파일러가 mode가 아니라 유무로
    분기하므로 CHAPTER 번들에 실리면 frame의 세션 오프닝 블록이 조용히 대체된다."""

    data_dir = _real_tree_copy(tmp_path)
    free_chat = _load_json(data_dir / "split_prompt_bundles" / f"{_VIDEO_CALL_BUNDLE}.json")
    path = data_dir / "split_prompt_bundles" / "park-sera-date-hotel-lounge-r11.json"
    payload = _load_json(path)
    payload["dialogue"]["openingBlock"] = free_chat["dialogue"]["openingBlock"]
    write_json(path, payload)

    with pytest.raises(ContentLoadError, match="turn block overrides are FREE_CHAT only"):
        validate_tree(load_data_tree(data_dir))


def test_rejects_an_active_quest_whose_trailing_chapter_still_has_a_gate(
    tmp_path: Path,
) -> None:
    """완화는 "gate 없는 챕터가 뒤에 붙는다"뿐이다 — 4번째가 게이트 챕터면 거부한다.

    4번째 자리를 게이트 챕터로 만들되 stage chain·profile·번들 교차 참조는 모두
    맞춰 둔다. 그래야 형태 규칙이 아닌 다른 검사가 먼저 걸려 통과 사유가 흐려지지 않는다.
    """

    data_dir = _real_tree_copy(tmp_path)
    gated = _load_json(data_dir / "chapter_definitions" / "park-sera-date-hotel-lounge-v22.json")
    gated["chapterRevision"] = _VIDEO_CALL_DEFINITION
    gated["chapterId"] = "PARK_SERA_VIDEO_CALL"
    gated["scene"]["sceneKey"] = "PARK_SERA_VIDEO_CALL"
    gated["scene"]["chapterAssetRevision"] = _VIDEO_CALL_LOUNGE_ASSET
    gated["runtime"]["entryStage"] = "DATING"
    gated["runtime"]["targetStage"] = "DATING"
    gated["runtime"]["completionEvents"] = ["CHAPTER_SETTLED:PARK_SERA_VIDEO_CALL"]
    gated["splitPromptBundleRevision"] = "park-sera-date-hotel-lounge-r19"
    write_json(
        data_dir / "chapter_definitions"
        / f"{active_chapter_revisions(PARK_SERA_CHARACTER_UID)[-1]}.json",
        gated,
    )

    with pytest.raises(ContentLoadError, match="exactly 3 gated chapters"):
        validate_tree(load_data_tree(data_dir))


def test_accepts_the_real_tree_with_the_trailing_free_chat_chapter() -> None:
    """양성 방향 — 통화 챕터가 붙은 현행 트리는 그대로 통과한다."""

    tree = load_data_tree(REAL_DATA)
    validate_tree(tree)
    quest = quest_for_character_uid(FileContentSource(REAL_DATA), ACTIVE_CHARACTER_UIDS[3])
    assert quest.chapters[-1].chapter_revision == (
        active_chapter_revisions(PARK_SERA_CHARACTER_UID)[-1]
    )
    assert _VIDEO_CALL_LOUNGE_ASSET in {
        definition.revision for definition in tree.definitions if definition.kind == "chapter_asset"
    }


# --- pointer manifest v2: (kind, key, locale) ---------------------------------
#
# v2는 아직 저장소 data/ 트리에 없다(정본은 v1). 아래 테스트는 전부 tmp 트리에 v2를 써서
# 로더 분기만 시험하고, ko 트리 동작이 한 글자도 달라지지 않는지 함께 지킨다.

_V1_MANIFEST_NAME = "content-pointers-v1.json"
_V2_MANIFEST_NAME = "content-pointers-v2.json"


def _v1_entries(data_dir: Path) -> list[dict]:
    manifest = _load_json(data_dir / "pointers" / _V1_MANIFEST_NAME)
    return list(manifest["pointers"])


def _write_v2_manifest(data_dir: Path, entries: list[dict], *, drop_v1: bool = True) -> None:
    write_json(
        data_dir / "pointers" / _V2_MANIFEST_NAME,
        {"schemaVersion": "content-pointer-manifest-v2", "pointers": entries},
    )
    if drop_v1:
        (data_dir / "pointers" / _V1_MANIFEST_NAME).unlink()


def _localize_v1_entries(data_dir: Path, locale: str) -> list[dict]:
    """v1 항목에 locale만 얹은 v2 항목 목록 — 나머지 필드는 그대로다."""

    return [{**entry, "locale": locale} for entry in _v1_entries(data_dir)]


def _add_ja_quest_definition(data_dir: Path, character_uid: str) -> str:
    """같은 characterUid를 가리키는 ja quest 정의 파일 하나를 만든다."""

    revision = active_quest_revision(character_uid)
    payload = _load_json(data_dir / "quests" / f"{revision}.json")
    ja_revision = f"{revision}-ja-v1"
    payload["questRevision"] = ja_revision
    write_json(data_dir / "quests" / f"{ja_revision}.json", payload)
    return ja_revision


def test_v1_manifest_reads_as_ko(tmp_path: Path) -> None:
    tree = load_data_tree(_real_tree_copy(tmp_path))

    assert tree.locales == ("ko",)
    assert all(locale == "ko" for _, _, locale, _ in tree.pointers)
    assert all(locale == "ko" for _, _, locale in tree.retired_pointers)


def test_v2_manifest_same_key_two_locales(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    ja_revision = _add_ja_quest_definition(data_dir, LEE_SEOYEON_UID)
    entries = _localize_v1_entries(data_dir, "ko")
    entries.append(
        {
            "kind": "quest",
            "key": LEE_SEOYEON_UID,
            "locale": "ja",
            "state": "ACTIVE",
            "revision": ja_revision,
        }
    )
    _write_v2_manifest(data_dir, entries)

    tree = load_data_tree(data_dir)

    assert tree.locales == ("ja", "ko")
    assert ("quest", LEE_SEOYEON_UID, "ja", ja_revision) in tree.pointers
    assert (
        "quest",
        LEE_SEOYEON_UID,
        "ko",
        active_quest_revision(LEE_SEOYEON_UID),
    ) in tree.pointers


def test_v2_manifest_rejects_missing_locale(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    _write_v2_manifest(data_dir, _v1_entries(data_dir))

    with pytest.raises(ContentLoadError, match="fields differ"):
        load_data_tree(data_dir)


def test_v2_manifest_rejects_duplicate_kind_key_locale(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    entries = _localize_v1_entries(data_dir, "ko")
    duplicate = next(entry for entry in entries if entry["kind"] == "quest")
    entries.append(dict(duplicate))
    _write_v2_manifest(data_dir, entries)

    with pytest.raises(ContentLoadError, match="repeats"):
        load_data_tree(data_dir)


def test_v2_manifest_rejects_unsupported_locale_token(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    _write_v2_manifest(data_dir, _localize_v1_entries(data_dir, "xx-INVALID!"))

    with pytest.raises(ContentLoadError, match="locale"):
        load_data_tree(data_dir)


def test_rejects_a_tree_that_carries_both_manifest_versions(tmp_path: Path) -> None:
    data_dir = _real_tree_copy(tmp_path)
    _write_v2_manifest(data_dir, _localize_v1_entries(data_dir, "ko"), drop_v1=False)

    with pytest.raises(ContentLoadError, match="two pointer manifests"):
        load_data_tree(data_dir)


def test_v2_manifest_tree_passes_cross_reference_validation(tmp_path: Path) -> None:
    """ko만 담은 v2는 v1과 같은 트리다 — 교차 참조 검증도 그대로 통과한다."""

    data_dir = _real_tree_copy(tmp_path)
    _write_v2_manifest(data_dir, _localize_v1_entries(data_dir, "ko"))

    tree = load_data_tree(data_dir)
    validate_tree(tree)

    assert tree.locales == ("ko",)
    assert tree.pointers == tuple(p for p in load_data_tree(REAL_DATA).pointers if p[2] == "ko")
