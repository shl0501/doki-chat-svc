from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

import relationship_quest_chat.content_cli.bump as bump_module
from relationship_quest_chat.adapters.content.file_source import FileContentSource
from relationship_quest_chat.content_cli.bump import (
    ContentBumpError,
    apply_bump,
    next_revision,
    plan_bump,
)
from relationship_quest_chat.content_cli.loader import (
    ContentLoadError,
    load_data_tree,
    validate_tree,
)
from relationship_quest_chat.domain.content.resolvers import (
    quest_for_character_uid,
    resolve_quest_chapter,
)
from tests.support.content import (
    ACTIVE_CH1_UID,
    ACTIVE_CHARACTER_UID,
    ACTIVE_CHARACTER_UIDS,
    active_chapter_count,
)
from tests.support.legacy_release import (
    ACTIVE_CHARACTER_UID_STRINGS,
    LEGACY_ACTIVE_QUESTS,
    copy_data_tree,
    materialize_legacy_slug_release,
)
from tests.support.paths import DATA_DIR

DATA = DATA_DIR
_SOURCE = FileContentSource(DATA)
ACTIVE_CH1 = "LEE_SEOYEON_FIRST_MEETING_CAFE"
# 레거시 릴리스 재현 시 레거시 이후에 발급된 중간 revision 도 전부 지운다 — 남겨 두면
# uid-canonical bump 가 계산한 next_revision 과 파일 이름이 충돌한다. 목록은 pin 하지 않고
# 디스크의 `<slug>-quest-vN` 중 레거시 번호보다 큰 것 전부로 계산한다.

# 어떤 활성 번들도 아직 pin하지 않은, 저작만 해두는 새 번들 revision 이름.
_UNUSED_BUNDLE_REVISION = next_revision(
    resolve_quest_chapter(
        _SOURCE, quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    ).prompt_bundle.revision
)


@pytest.mark.parametrize(
    "current,expected",
    [
        ("first-meeting-generic-r5-v4", "first-meeting-generic-r5-v5"),
        ("wang-first-meeting-night-store-r2", "wang-first-meeting-night-store-r3"),
        ("first-meeting-cafe-han-musical-v2", "first-meeting-cafe-han-musical-v3"),
        ("han-seoyun-quest-v3", "han-seoyun-quest-v4"),
        ("split-frame-r5-v1", "split-frame-r5-v2"),
    ],
)
def test_next_revision_increments_the_trailing_number(current: str, expected: str) -> None:
    assert next_revision(current) == expected


def test_next_revision_rejects_names_without_a_trailing_number() -> None:
    with pytest.raises(ContentBumpError):
        next_revision("musical")


def test_uid_canonical_bump_retires_slug_keys_and_adds_uid_keys(tmp_path: Path) -> None:
    root = materialize_legacy_slug_release(tmp_path)

    plan = plan_bump(root, uid_canonical=True)
    apply_bump(plan, root)

    manifest = json.loads(
        (root / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    pointers = {(item["kind"], item["key"]): item for item in manifest["pointers"]}
    for slug in LEGACY_ACTIVE_QUESTS:
        assert pointers[("quest", slug)]["state"] == "RETIRED"
        assert pointers[("quest", slug)]["revision"] is None
    assert {
        key
        for (kind, key), item in pointers.items()
        if kind == "quest" and item["state"] == "ACTIVE"
    } == ACTIVE_CHARACTER_UID_STRINGS
    validate_tree(load_data_tree(root))


def test_uid_canonical_bump_validates_complete_staging_before_replacing_source(
    tmp_path: Path,
) -> None:
    root = materialize_legacy_slug_release(tmp_path)
    original_manifest = (root / "pointers" / "content-pointers-v1.json").read_bytes()
    plan = plan_bump(root, uid_canonical=True)
    first_write = plan.writes[0]
    invalid_write = replace(
        first_write,
        payload={**first_write.payload, "characterUid": "not-a-uuid"},
    )

    with pytest.raises(ContentBumpError, match="staged migrated tree"):
        apply_bump(replace(plan, writes=(invalid_write, *plan.writes[1:])), root)

    assert (root / "pointers" / "content-pointers-v1.json").read_bytes() == original_manifest
    assert not any(write.path.exists() for write in plan.writes)


def test_uid_canonical_bump_failure_before_manifest_commit_keeps_old_release_and_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = materialize_legacy_slug_release(tmp_path)
    manifest_path = root / "pointers" / "content-pointers-v1.json"
    original_manifest = manifest_path.read_bytes()
    plan = plan_bump(root, uid_canonical=True)
    atomic_replace = bump_module._atomic_replace_file
    placed: list[Path] = []

    def fail_at_manifest(source: Path, target: Path) -> None:
        assert root.is_dir()
        if target == manifest_path:
            assert {write.path for write in plan.writes} == set(placed)
            assert manifest_path.read_bytes() == original_manifest
            raise OSError("injected before manifest commit")
        atomic_replace(source, target)
        placed.append(target)

    monkeypatch.setattr(bump_module, "_atomic_replace_file", fail_at_manifest)
    with pytest.raises(OSError, match="injected before manifest commit"):
        apply_bump(plan, root)

    assert root.is_dir()
    assert manifest_path.read_bytes() == original_manifest
    legacy_source = FileContentSource(root)
    for slug, (legacy_revision, _generated_revision) in LEGACY_ACTIVE_QUESTS.items():
        assert legacy_source.pointer("quest", slug) == legacy_revision

    monkeypatch.setattr(bump_module, "_atomic_replace_file", atomic_replace)
    apply_bump(plan, root)
    assert root.is_dir()
    validate_tree(load_data_tree(root))


def test_uid_canonical_bump_commits_manifest_after_all_immutable_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = materialize_legacy_slug_release(tmp_path)
    manifest_path = root / "pointers" / "content-pointers-v1.json"
    original_manifest = manifest_path.read_bytes()
    plan = plan_bump(root, uid_canonical=True)
    atomic_replace = bump_module._atomic_replace_file
    replacements: list[Path] = []

    def record_replacement(source: Path, target: Path) -> None:
        assert root.is_dir()
        if target != manifest_path:
            assert manifest_path.read_bytes() == original_manifest
        atomic_replace(source, target)
        replacements.append(target)

    monkeypatch.setattr(bump_module, "_atomic_replace_file", record_replacement)
    apply_bump(plan, root)

    assert replacements == [*(write.path for write in plan.writes), manifest_path]
    assert root.is_dir()
    validate_tree(load_data_tree(root))


def _author_next_frame(root: Path) -> str:
    """Author an unused frame revision one past the pointer-current one.

    A `--frame` bump only reissues bundles that pin a *different* frame, so the
    target must be a revision no served bundle pins yet. Deriving it from the
    pointer-current frame keeps these tests from needing an edit every time content
    publishes a new frame (as the reasonSemantics move to split-frame-r5-v2 did).
    """
    current = resolve_quest_chapter(
        _SOURCE, quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    ).prompt_frame.revision
    target = next_revision(current)
    frame_dir = root / "prompt_frames"
    src = json.loads((frame_dir / f"{current}.json").read_text(encoding="utf-8"))
    src["promptFrameRevision"] = target
    (frame_dir / f"{target}.json").write_text(
        json.dumps(src, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return target


def test_active_quest_packs_reject_mixed_prompt_frame_structures(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    current = resolve_quest_chapter(
        _SOURCE, quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    frame_dir = root / "prompt_frames"
    next_frame = next_revision(current.prompt_frame.revision)
    frame = json.loads(
        (frame_dir / f"{current.prompt_frame.revision}.json").read_text(encoding="utf-8")
    )
    frame["promptFrameRevision"] = next_frame
    (frame_dir / f"{next_frame}.json").write_text(
        json.dumps(frame, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    bundle_path = root / "split_prompt_bundles" / f"{current.prompt_bundle.revision}.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle["frameRevision"] = next_frame
    bundle_path.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(ContentLoadError, match="active quest packs must use one prompt frame"):
        validate_tree(load_data_tree(root))


def test_frame_bump_reissues_every_served_bundle_and_its_chain_once_per_quest(
    tmp_path: Path,
) -> None:
    # pointer-현행 quest/번들 revision에서 파생한다 — 다음 콘텐츠 재발급이 이 리터럴을
    # 다시 건드리지 않아도 되게 한다.
    quest_before = quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID)
    bundle_before = resolve_quest_chapter(_SOURCE, quest_before, ACTIVE_CH1_UID).prompt_bundle
    expected_quest_revision = next_revision(quest_before.quest_revision)
    expected_bundle_revision = next_revision(bundle_before.revision)

    root = copy_data_tree(tmp_path)
    target_frame = _author_next_frame(root)

    plan = plan_bump(root, frame=target_frame)
    kinds = [w.kind for w in plan.writes]
    # 15개 gated 챕터 + 다섯 캐릭터의 FREE_CHAT 통화 챕터.
    assert kinds.count("split_prompt_bundle") == active_chapter_count()
    assert kinds.count("chapter_definition") == active_chapter_count()
    assert kinds.count("quest") == len(ACTIVE_CHARACTER_UIDS)
    assert {u[1] for u in plan.pointer_updates} == set(ACTIVE_CHARACTER_UID_STRINGS)

    apply_bump(plan, root)
    tree = load_data_tree(root)
    validate_tree(tree)
    manifest = json.loads(
        (root / "pointers" / "content-pointers-v1.json").read_text(encoding="utf-8")
    )
    quests = {p["key"]: p["revision"] for p in manifest["pointers"] if p["kind"] == "quest"}
    assert quests[str(ACTIVE_CHARACTER_UID)] == expected_quest_revision
    new_bundle = json.loads(
        (root / "split_prompt_bundles" / f"{expected_bundle_revision}.json").read_text(
            encoding="utf-8"
        )
    )
    assert new_bundle["schemaVersion"] == "split-prompt-bundle-v3"
    assert new_bundle["frameRevision"] == target_frame
    # --frame changes all three roles' wire, so 한 이름 = 한 wire requires each promptVersion
    # to move too (and the assessor contract's `[TURN_ASSESSOR: ...]` header with it).
    for role, before in (
        ("dialogue", bundle_before.dialogue),
        ("assessment", bundle_before.assessment),
        ("finalDialogue", bundle_before.final_dialogue),
        ("replySuggestions", bundle_before.reply_suggestions),
    ):
        assert new_bundle[role]["promptVersion"] == next_revision(before.prompt_version)
    old_header = f"[TURN_ASSESSOR: {bundle_before.assessment.prompt_version}]"
    new_header = f"[TURN_ASSESSOR: {new_bundle['assessment']['promptVersion']}]"
    assert bundle_before.assessment.contract.startswith(old_header)
    assert new_bundle["assessment"]["contract"].startswith(new_header)
    assert new_bundle["assessment"]["contract"] == bundle_before.assessment.contract.replace(
        old_header, new_header, 1
    )


def test_frame_bump_with_keep_prompt_versions_leaves_prompt_versions_untouched(
    tmp_path: Path,
) -> None:
    quest_before = quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID)
    bundle_before = resolve_quest_chapter(_SOURCE, quest_before, ACTIVE_CH1_UID).prompt_bundle
    expected_bundle_revision = next_revision(bundle_before.revision)

    root = copy_data_tree(tmp_path)
    target_frame = _author_next_frame(root)

    plan = plan_bump(root, frame=target_frame, keep_prompt_versions=True)
    apply_bump(plan, root)
    validate_tree(load_data_tree(root))
    new_bundle = json.loads(
        (root / "split_prompt_bundles" / f"{expected_bundle_revision}.json").read_text(
            encoding="utf-8"
        )
    )
    assert new_bundle["dialogue"]["promptVersion"] == bundle_before.dialogue.prompt_version
    assert new_bundle["assessment"]["promptVersion"] == bundle_before.assessment.prompt_version
    assert (
        new_bundle["finalDialogue"]["promptVersion"] == bundle_before.final_dialogue.prompt_version
    )
    assert new_bundle["replySuggestions"]["promptVersion"] == (
        bundle_before.reply_suggestions.prompt_version
    )
    assert new_bundle["assessment"]["contract"] == bundle_before.assessment.contract


def test_bundle_bump_links_an_authored_bundle(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    bundle_dir = root / "split_prompt_bundles"
    current = resolve_quest_chapter(
        _SOURCE, quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    target_bundle_revision = _UNUSED_BUNDLE_REVISION
    src = json.loads(
        (bundle_dir / f"{current.prompt_bundle.revision}.json").read_text(encoding="utf-8")
    )
    src["splitPromptBundleRevision"] = target_bundle_revision
    (bundle_dir / f"{target_bundle_revision}.json").write_text(
        json.dumps(src, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    plan = plan_bump(root, bundles={ACTIVE_CH1: target_bundle_revision})
    assert [w.kind for w in plan.writes] == ["chapter_definition", "quest"]
    apply_bump(plan, root)
    validate_tree(load_data_tree(root))


def test_bump_stops_when_the_next_revision_already_exists(tmp_path: Path) -> None:
    # pointer-현행 chapter_definition/번들 revision에서 파생한다.
    quest_before = quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID)
    content_before = resolve_quest_chapter(_SOURCE, quest_before, ACTIVE_CH1_UID)
    expected_chapter_definition_revision = next_revision(content_before.definition.chapter_revision)
    bundle_revision = content_before.prompt_bundle.revision

    root = copy_data_tree(tmp_path)
    (root / "chapter_definitions" / f"{expected_chapter_definition_revision}.json").write_text(
        "{}", encoding="utf-8"
    )
    bundle_dir = root / "split_prompt_bundles"
    target_bundle_revision = _UNUSED_BUNDLE_REVISION
    src = json.loads((bundle_dir / f"{bundle_revision}.json").read_text(encoding="utf-8"))
    src["splitPromptBundleRevision"] = target_bundle_revision
    (bundle_dir / f"{target_bundle_revision}.json").write_text(
        json.dumps(src, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ContentBumpError, match="already exists"):
        plan_bump(root, bundles={ACTIVE_CH1: target_bundle_revision})


def test_bump_rejects_an_unknown_bundle_or_frame(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    with pytest.raises(ContentBumpError, match="unknown split_prompt_bundle"):
        plan_bump(root, bundles={ACTIVE_CH1: "nope"})
    with pytest.raises(ContentBumpError, match="unknown prompt_frame"):
        plan_bump(root, frame="nope")


def test_bump_preserves_other_locales_in_a_v2_pointer_manifest_tree(tmp_path: Path) -> None:
    """ko 체인 재발급은 v2 manifest의 en 항목을 보존한다."""

    root = copy_data_tree(tmp_path)
    manifest_path = root / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["schemaVersion"] = "content-pointer-manifest-v2"
    for entry in manifest["pointers"]:
        entry["locale"] = "ko"
    (root / "pointers" / "content-pointers-v2.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    manifest_path.unlink()

    manifest_path = root / "pointers" / "content-pointers-v2.json"
    manifest["pointers"].append(
        {
            "kind": "quest",
            "key": str(ACTIVE_CHARACTER_UID),
            "locale": "en",
            "state": "RETIRED",
            "revision": None,
        }
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    plan = plan_bump(root, openings={ACTIVE_CH1: {"text": "새 첫 인사예요."}})
    apply_bump(plan, root)
    result = json.loads(manifest_path.read_text())
    assert result["schemaVersion"] == "content-pointer-manifest-v2"
    assert result["pointers"][-1] == manifest["pointers"][-1]
    assert not (root / "pointers" / "content-pointers-v1.json").exists()
    assert plan.pointer_updates


def test_plan_bump_names_the_quest_file_for_a_missing_chapters_key(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    quest_before = quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID)
    quest_path = root / "quests" / f"{quest_before.quest_revision}.json"
    payload = json.loads(quest_path.read_text(encoding="utf-8"))
    del payload["chapters"]
    quest_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(ContentBumpError, match=f"{quest_before.quest_revision}.json"):
        plan_bump(root)


def test_plan_bump_names_the_definition_file_missing_its_chapter_key(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    quest_before = quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID)
    chapter_revision = quest_before.chapters[0].chapter_revision
    assert chapter_revision is not None
    definition_path = root / "chapter_definitions" / f"{chapter_revision}.json"
    payload = json.loads(definition_path.read_text(encoding="utf-8"))
    del payload["chapterId"]
    definition_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(ContentBumpError, match=definition_path.name):
        plan_bump(root)


def test_plan_bump_names_the_chapter_definition_file_for_a_missing_bundle_revision(
    tmp_path: Path,
) -> None:
    root = copy_data_tree(tmp_path)
    quest_before = quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID)
    content_before = resolve_quest_chapter(_SOURCE, quest_before, ACTIVE_CH1_UID)
    chapter_revision = content_before.definition.chapter_revision
    chapter_path = root / "chapter_definitions" / f"{chapter_revision}.json"
    payload = json.loads(chapter_path.read_text(encoding="utf-8"))
    del payload["splitPromptBundleRevision"]
    chapter_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    with pytest.raises(ContentBumpError, match=f"{chapter_revision}.json"):
        plan_bump(root)


def test_apply_bump_refuses_to_write_onto_an_invalid_existing_tree(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    bundle_dir = root / "split_prompt_bundles"
    current = resolve_quest_chapter(
        _SOURCE, quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    target_bundle_revision = _UNUSED_BUNDLE_REVISION
    src = json.loads(
        (bundle_dir / f"{current.prompt_bundle.revision}.json").read_text(encoding="utf-8")
    )
    src["splitPromptBundleRevision"] = target_bundle_revision
    (bundle_dir / f"{target_bundle_revision}.json").write_text(
        json.dumps(src, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    plan = plan_bump(root, bundles={ACTIVE_CH1: target_bundle_revision})

    # Break a file the plan never reads, so plan_bump itself stays a valid plan but the
    # existing tree as a whole does not validate.
    persona_path = root / "personas" / "wang-dagyeong-r1.json"
    persona_path.rename(root / "personas" / "wang-dagyeong-r2.json")

    with pytest.raises(ContentBumpError, match="before bump"):
        apply_bump(plan, root)
    assert not any(write.path.exists() for write in plan.writes)


def test_opening_bump_reissues_the_chapter_chain_with_an_authored_opening(tmp_path: Path) -> None:
    """첫 마디는 정의 파일을 손으로 고치지 않고 `--opening` leaf 로 체인 재발급한다."""
    root = copy_data_tree(tmp_path)
    current = resolve_quest_chapter(
        _SOURCE, quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    opening = {"text": "다시 만나서 반가워요."}

    plan = plan_bump(root, openings={ACTIVE_CH1: opening})

    assert [w.kind for w in plan.writes] == ["chapter_definition", "quest"]
    definition_write = plan.writes[0]
    assert definition_write.revision == next_revision(current.definition.chapter_revision)
    assert definition_write.payload["opening"] == opening
    assert definition_write.payload["splitPromptBundleRevision"] == (current.prompt_bundle.revision)
    apply_bump(plan, root)
    validate_tree(load_data_tree(root))
    reissued = resolve_quest_chapter(
        FileContentSource(root),
        quest_for_character_uid(FileContentSource(root), ACTIVE_CHARACTER_UID),
        ACTIVE_CH1_UID,
    )
    assert reissued.definition.opening is not None
    assert reissued.definition.opening.text == opening["text"]


def test_opening_bump_rejects_a_malformed_opening_or_unknown_chapter(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    with pytest.raises(ContentBumpError, match="exactly text"):
        plan_bump(root, openings={ACTIVE_CH1: {}})
    with pytest.raises(ContentBumpError, match="not bound by any active quest"):
        plan_bump(root, openings={"NO_SUCH_CHAPTER": {"text": "x"}})


def test_settlement_versions_bump_moves_only_the_affinity_gated_definitions(
    tmp_path: Path,
) -> None:
    """버전 문자열도 정의 파일을 손으로 고치지 않고 leaf 로 체인 재발급한다
    (`docs/agents/current-state.md` 함정 1).

    게이트를 저작하지 않은 계약(자유 통화)은 재발급 목록에 아예 들어오지 않아야 한다 —
    그쪽 정산 digest 가 바이트 동일해야 하기 때문이다.
    """
    root = copy_data_tree(tmp_path)
    versions = ("test-settlement-rules-v9", "test-metrics-v9")

    plan = plan_bump(root, settlement_versions=versions)

    definition_writes = [w for w in plan.writes if w.kind == "chapter_definition"]
    assert len(definition_writes) == active_chapter_count() - len(ACTIVE_CHARACTER_UID_STRINGS)
    for write in definition_writes:
        runtime = write.payload["runtime"]
        assert runtime["gate"]["affinity"] is not None
        assert runtime["settlementRuleSetVersion"] == versions[0]
        assert runtime["metricCatalogVersion"] == versions[1]
        assert "splitPromptBundleRevision" in write.payload
    assert [w.kind for w in plan.writes if w.kind == "split_prompt_bundle"] == []

    apply_bump(plan, root)
    validate_tree(load_data_tree(root))
    reissued = resolve_quest_chapter(
        FileContentSource(root),
        quest_for_character_uid(FileContentSource(root), ACTIVE_CHARACTER_UID),
        ACTIVE_CH1_UID,
    )
    assert reissued.definition.settlement_rule_set_version == versions[0]
    assert reissued.definition.metric_catalog_version == versions[1]

    # 같은 쌍으로 다시 돌리면 재발급할 것이 없다.
    assert plan_bump(root, settlement_versions=versions).writes == ()


def test_settlement_versions_bump_rejects_an_incomplete_pair(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    with pytest.raises(ContentBumpError, match="non-empty"):
        plan_bump(root, settlement_versions=("rules-v1", ""))


@pytest.mark.parametrize(
    "legacy",
    [
        # 옛 음성 참조 — 파서는 옛 리비전을 위해 읽어 주지만 새 저작에는 자리가 없다
        # (소리는 voice-svc 가 문장으로 찾는다).
        {"text": "x", "openingAssetId": "5c679de1-1360-433d-9f4d-6a0ca382df6b"},
        {"text": "x", "openingAssetId": None},
        {"text": "x", "audioRef": "5c679de1-1360-433d-9f4d-6a0ca382df6b"},
    ],
)
def test_opening_bump_rejects_voice_reference_keys(tmp_path: Path, legacy) -> None:
    """새 첫 마디는 문장뿐이다 — 여기가 유일한 저작 입구다."""
    root = copy_data_tree(tmp_path)
    with pytest.raises(ContentBumpError, match="exactly text"):
        plan_bump(root, openings={ACTIVE_CH1: legacy})


def test_neutral_speech_bump_preserves_assessor_and_old_files(tmp_path):
    root = copy_data_tree(tmp_path)
    # 현재 pointer가 중립화된 뒤에도 옛 pinned 체인에서 재발급 경로를 검증한다.
    frozen = json.loads(
        (DATA.parent / "tests/fixtures/prompt_hashes/legacy-speech-wire.json").read_text()
    )
    manifest = {
        "schemaVersion": "content-pointer-manifest-v1",
        "pointers": [
            {"kind": kind, "key": key, "state": "ACTIVE", "revision": revision}
            for kind, key, _locale, revision in frozen["pointers"]
        ],
    }
    (root / "pointers/content-pointers-v1.json").write_text(json.dumps(manifest))
    source = FileContentSource(root)
    quest = quest_for_character_uid(source, ACTIVE_CHARACTER_UID)
    before = resolve_quest_chapter(source, quest, ACTIVE_CH1_UID)
    frame_path = root / "prompt_frames" / (before.prompt_frame.revision + ".json")
    old_frame = frame_path.read_bytes()
    original = json.loads(old_frame)
    plan = plan_bump(root, neutralize_speech_level=True)
    assert plan.writes
    apply_bump(plan, root)
    source = FileContentSource(root)
    content = resolve_quest_chapter(
        source, quest_for_character_uid(source, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    assert (
        source.raw("relationship_profile", content.binding.profile_revision)[0]["speechLevel"]
        == "POLITE"
    )
    assert frame_path.read_bytes() == old_frame
    new = json.loads(
        (root / "prompt_frames" / (content.prompt_frame.revision + ".json")).read_text()
    )
    assert new["assessment"] == original["assessment"]
    assert set(new["context"]["characterContext"]["speechLevelBlocks"]) == {
        "POLITE",
        "CASUAL",
        "FLEXIBLE",
    }
    assert plan_bump(root, neutralize_speech_level=True).writes == ()


@pytest.mark.parametrize("neutralize", [False, True])
def test_bump_rejects_locale_without_active_quests(neutralize, tmp_path: Path):
    # 복사본 트리는 ko 포인터만 가진다. 실제 data/에는 ja quest가 활성화돼 있다.
    root = copy_data_tree(tmp_path)
    with pytest.raises(ContentBumpError, match="no active quest pointers for locale ja"):
        plan_bump(root, locale="ja", neutralize_speech_level=neutralize)


def _author_copy(root: Path, directory: str, current: str, new: str, field: str) -> None:
    payload = json.loads((root / directory / f"{current}.json").read_text(encoding="utf-8"))
    payload[field] = new
    (root / directory / f"{new}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def test_persona_profile_and_asset_bump_link_authored_revisions(tmp_path: Path) -> None:
    """persona·관계 프로필·장면 자산도 저작한 revision을 bump leaf로 연결한다."""
    root = copy_data_tree(tmp_path)
    source = FileContentSource(root)
    quest = quest_for_character_uid(source, ACTIVE_CHARACTER_UID)
    current = resolve_quest_chapter(source, quest, ACTIVE_CH1_UID)
    quest_payload = json.loads(
        (root / "quests" / f"{quest.quest_revision}.json").read_text(encoding="utf-8")
    )
    slug = quest_payload["characterSlug"]
    binding = next(
        b
        for b in quest_payload["chapters"]
        if b["chapterRevision"] == current.definition.chapter_revision
    )
    definition = json.loads(
        (root / "chapter_definitions" / f"{current.definition.chapter_revision}.json").read_text(
            encoding="utf-8"
        )
    )
    persona_new = next_revision(quest_payload["personaRevision"]) + "-t"
    profile_new = next_revision(binding["profileRevision"]) + "-t"
    asset_current = definition["scene"]["chapterAssetRevision"]
    asset_new = next_revision(asset_current) + "-t"
    _author_copy(root, "personas", quest_payload["personaRevision"], persona_new, "revision")
    _author_copy(root, "relationship_profiles", binding["profileRevision"], profile_new, "revision")
    _author_copy(root, "chapters", asset_current, asset_new, "chapterAssetId")

    plan = plan_bump(
        root,
        personas={slug: persona_new},
        profiles={ACTIVE_CH1: profile_new},
        assets={ACTIVE_CH1: asset_new},
    )

    assert [w.kind for w in plan.writes] == ["chapter_definition", "quest"]
    definition_write, quest_write = plan.writes
    assert definition_write.payload["scene"]["chapterAssetRevision"] == asset_new
    assert quest_write.payload["personaRevision"] == persona_new
    new_binding = next(
        b
        for b in quest_write.payload["chapters"]
        if b["chapterRevision"] == definition_write.revision
    )
    assert new_binding["profileRevision"] == profile_new
    apply_bump(plan, root)
    validate_tree(load_data_tree(root))


def test_profile_only_bump_reissues_just_the_quest(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    source = FileContentSource(root)
    quest = quest_for_character_uid(source, ACTIVE_CHARACTER_UID)
    current = resolve_quest_chapter(source, quest, ACTIVE_CH1_UID)
    quest_payload = json.loads(
        (root / "quests" / f"{quest.quest_revision}.json").read_text(encoding="utf-8")
    )
    binding = next(
        b
        for b in quest_payload["chapters"]
        if b["chapterRevision"] == current.definition.chapter_revision
    )
    profile_new = next_revision(binding["profileRevision"]) + "-t"
    _author_copy(root, "relationship_profiles", binding["profileRevision"], profile_new, "revision")

    plan = plan_bump(root, profiles={ACTIVE_CH1: profile_new})

    assert [w.kind for w in plan.writes] == ["quest"]
    apply_bump(plan, root)
    validate_tree(load_data_tree(root))


def test_link_bump_rejects_unknown_revisions_and_targets(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    with pytest.raises(ContentBumpError, match="unknown persona revision"):
        plan_bump(root, personas={"lee-seoyeon": "no-such-persona-r1"})
    with pytest.raises(ContentBumpError, match="unknown relationship_profile revision"):
        plan_bump(root, profiles={ACTIVE_CH1: "no-such-profile-r1"})
    with pytest.raises(ContentBumpError, match="unknown chapter_asset revision"):
        plan_bump(root, assets={ACTIVE_CH1: "no-such-asset-r1"})
    quest = quest_for_character_uid(FileContentSource(root), ACTIVE_CHARACTER_UID)
    quest_payload = json.loads(
        (root / "quests" / f"{quest.quest_revision}.json").read_text(encoding="utf-8")
    )
    with pytest.raises(ContentBumpError, match="characters without an active quest"):
        plan_bump(root, personas={"no-such-character": quest_payload["personaRevision"]})


def test_meeting_contexts_bump_replaces_authored_contexts_and_keeps_keys(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    source = FileContentSource(root)
    current = resolve_quest_chapter(
        source, quest_for_character_uid(source, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    definition = json.loads(
        (root / "chapter_definitions" / f"{current.definition.chapter_revision}.json").read_text(
            encoding="utf-8"
        )
    )
    contexts = {key: f"새 문맥 {key}" for key in definition["scene"]["meetingContexts"]}

    plan = plan_bump(root, meeting_contexts={ACTIVE_CH1: contexts})

    assert [w.kind for w in plan.writes] == ["chapter_definition", "quest"]
    assert plan.writes[0].payload["scene"]["meetingContexts"] == contexts
    apply_bump(plan, root)
    validate_tree(load_data_tree(root))
    with pytest.raises(ContentBumpError, match="must keep the keys"):
        plan_bump(copy_data_tree(tmp_path / "b"), meeting_contexts={ACTIVE_CH1: {"X": "y"}})


def test_background_bump_relinks_one_free_chat_background(tmp_path: Path) -> None:
    root = copy_data_tree(tmp_path)
    quest = quest_for_character_uid(FileContentSource(root), ACTIVE_CHARACTER_UID)
    quest_payload = json.loads(
        (root / "quests" / f"{quest.quest_revision}.json").read_text(encoding="utf-8")
    )
    video = json.loads(
        (
            root
            / "chapter_definitions"
            / f"{quest_payload['chapters'][-1]['chapterRevision']}.json"
        ).read_text(encoding="utf-8")
    )
    chapter_id = video["chapterId"]
    key, current = next(iter(video["scene"]["backgrounds"].items()))
    new_asset = next_revision(current) + "-t"
    _author_copy(root, "chapters", current, new_asset, "chapterAssetId")

    plan = plan_bump(root, backgrounds={chapter_id: {key: new_asset}})

    assert [w.kind for w in plan.writes] == ["chapter_definition", "quest"]
    assert plan.writes[0].payload["scene"]["backgrounds"][key] == new_asset
    apply_bump(plan, root)
    validate_tree(load_data_tree(root))
    with pytest.raises(ContentBumpError, match="unknown background keys"):
        plan_bump(root, backgrounds={chapter_id: {"NO_SUCH": new_asset}})
