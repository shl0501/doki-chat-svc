from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from uuid import UUID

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

DATA = Path(__file__).resolve().parents[1] / "data"
_SOURCE = FileContentSource(DATA)
ACTIVE_CH1 = "LEE_SEOYEON_FIRST_MEETING_CAFE"
ACTIVE_CHARACTER_UID = UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
ACTIVE_CH1_UID = UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166")
ACTIVE_CHARACTER_UIDS = {
    "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
    "481c1c0e-d1c8-46c1-bd9c-823660c1e39a",
    "b505a441-2f48-4616-9c87-d6a16589d7b5",
    "79a8a81a-aa02-4a97-b4de-36e37bd923ae",
    "d52fae6c-e439-4b47-beb7-8c00485be58f",
}
LEGACY_ACTIVE_QUESTS = {
    "lee-seoyeon": ("lee-seoyeon-quest-v4", "lee-seoyeon-quest-v22"),
    "lee-haeun": ("lee-haeun-quest-v4", "lee-haeun-quest-v23"),
    "han-somin": ("han-somin-quest-v4", "han-somin-quest-v23"),
    "park-sera": ("park-sera-quest-v5", "park-sera-quest-v26"),
    "seo-jian": ("seo-jian-quest-v5", "seo-jian-quest-v23"),
}
# 레거시 릴리스 재현 시 함께 제거해야 하는, 레거시 이후에 발급된 중간 revision들.
# (asset fact/boundary 재발급으로 v5→v6, characterContext frame v10 재발급으로
# v6→v7 등 세대가 더 쌓였다 — 남겨 두면 uid-canonical bump가 계산한 next_revision과
# 파일 이름이 충돌한다.)
LEGACY_SUPERSEDED_QUESTS = {
    "lee-seoyeon": (
        "lee-seoyeon-quest-v5",
        "lee-seoyeon-quest-v6",
        "lee-seoyeon-quest-v7",
        "lee-seoyeon-quest-v8",
        "lee-seoyeon-quest-v9",
        "lee-seoyeon-quest-v10",
        "lee-seoyeon-quest-v11",
        "lee-seoyeon-quest-v12",
        "lee-seoyeon-quest-v13",
        "lee-seoyeon-quest-v14",
        "lee-seoyeon-quest-v15",
        "lee-seoyeon-quest-v16",
        "lee-seoyeon-quest-v17",
        "lee-seoyeon-quest-v18",
        "lee-seoyeon-quest-v19",
        "lee-seoyeon-quest-v20",
        "lee-seoyeon-quest-v21",
    ),
    "lee-haeun": (
        "lee-haeun-quest-v5",
        "lee-haeun-quest-v6",
        "lee-haeun-quest-v7",
        "lee-haeun-quest-v8",
        "lee-haeun-quest-v9",
        "lee-haeun-quest-v10",
        "lee-haeun-quest-v11",
        "lee-haeun-quest-v12",
        "lee-haeun-quest-v13",
        "lee-haeun-quest-v14",
        "lee-haeun-quest-v15",
        "lee-haeun-quest-v16",
        "lee-haeun-quest-v17",
        "lee-haeun-quest-v18",
        "lee-haeun-quest-v19",
        "lee-haeun-quest-v20",
        "lee-haeun-quest-v21",
        "lee-haeun-quest-v22",
    ),
    "han-somin": (
        "han-somin-quest-v5",
        "han-somin-quest-v6",
        "han-somin-quest-v7",
        "han-somin-quest-v8",
        "han-somin-quest-v9",
        "han-somin-quest-v10",
        "han-somin-quest-v11",
        "han-somin-quest-v12",
        "han-somin-quest-v13",
        "han-somin-quest-v14",
        "han-somin-quest-v15",
        "han-somin-quest-v16",
        "han-somin-quest-v17",
        "han-somin-quest-v18",
        "han-somin-quest-v19",
        "han-somin-quest-v20",
        "han-somin-quest-v21",
        "han-somin-quest-v22",
    ),
    "park-sera": (
        "park-sera-quest-v6",
        "park-sera-quest-v7",
        "park-sera-quest-v8",
        "park-sera-quest-v9",
        "park-sera-quest-v10",
        "park-sera-quest-v11",
        "park-sera-quest-v12",
        "park-sera-quest-v13",
        "park-sera-quest-v14",
        "park-sera-quest-v15",
        "park-sera-quest-v16",
        "park-sera-quest-v17",
        "park-sera-quest-v18",
        "park-sera-quest-v19",
        "park-sera-quest-v20",
        "park-sera-quest-v21",
        "park-sera-quest-v22",
        "park-sera-quest-v23",
        "park-sera-quest-v24",
        "park-sera-quest-v25",
    ),
    "seo-jian": (
        "seo-jian-quest-v6",
        "seo-jian-quest-v7",
        "seo-jian-quest-v8",
        "seo-jian-quest-v9",
        "seo-jian-quest-v10",
        "seo-jian-quest-v11",
        "seo-jian-quest-v12",
        "seo-jian-quest-v13",
        "seo-jian-quest-v14",
        "seo-jian-quest-v15",
        "seo-jian-quest-v16",
        "seo-jian-quest-v17",
        "seo-jian-quest-v18",
        "seo-jian-quest-v19",
        "seo-jian-quest-v20",
        "seo-jian-quest-v21",
        "seo-jian-quest-v22",
    ),
}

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


def _copy_data(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    shutil.copytree(DATA, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    return root


def materialize_legacy_slug_release(tmp_path: Path) -> Path:
    root = _copy_data(tmp_path)
    manifest_path = root / "pointers" / "content-pointers-v1.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    active_uid_entries = {
        item["revision"]: item
        for item in manifest["pointers"]
        if item["kind"] == "quest" and item["state"] == "ACTIVE"
    }
    manifest["pointers"] = [
        item
        for item in manifest["pointers"]
        if not (
            item["kind"] == "quest"
            and (item["state"] == "ACTIVE" or item["key"] in LEGACY_ACTIVE_QUESTS)
        )
    ]
    for slug, (legacy_revision, generated_revision) in LEGACY_ACTIVE_QUESTS.items():
        assert generated_revision in active_uid_entries
        manifest["pointers"].append(
            {
                "kind": "quest",
                "key": slug,
                "state": "ACTIVE",
                "revision": legacy_revision,
            }
        )
        (root / "quests" / f"{generated_revision}.json").unlink()
        for superseded in LEGACY_SUPERSEDED_QUESTS.get(slug, ()):
            (root / "quests" / f"{superseded}.json").unlink()
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return root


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
    } == ACTIVE_CHARACTER_UIDS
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
    root = _copy_data(tmp_path)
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

    root = _copy_data(tmp_path)
    target_frame = _author_next_frame(root)

    plan = plan_bump(root, frame=target_frame)
    kinds = [w.kind for w in plan.writes]
    # 15개 gated 챕터 + 다섯 캐릭터의 FREE_CHAT 통화 챕터.
    assert kinds.count("split_prompt_bundle") == 20
    assert kinds.count("chapter_definition") == 20
    assert kinds.count("quest") == 5
    assert {u[1] for u in plan.pointer_updates} == set(ACTIVE_CHARACTER_UIDS)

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
    assert new_bundle["schemaVersion"] == "split-prompt-bundle-v2"
    assert new_bundle["frameRevision"] == target_frame
    # --frame changes all three roles' wire, so 한 이름 = 한 wire requires each promptVersion
    # to move too (and the assessor contract's `[TURN_ASSESSOR: ...]` header with it).
    for role, before in (
        ("dialogue", bundle_before.dialogue),
        ("assessment", bundle_before.assessment),
        ("finalDialogue", bundle_before.final_dialogue),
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

    root = _copy_data(tmp_path)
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
    assert new_bundle["assessment"]["contract"] == bundle_before.assessment.contract


def test_bundle_bump_links_an_authored_bundle(tmp_path: Path) -> None:
    root = _copy_data(tmp_path)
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

    root = _copy_data(tmp_path)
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
    root = _copy_data(tmp_path)
    with pytest.raises(ContentBumpError, match="unknown split_prompt_bundle"):
        plan_bump(root, bundles={ACTIVE_CH1: "nope"})
    with pytest.raises(ContentBumpError, match="unknown prompt_frame"):
        plan_bump(root, frame="nope")


def test_plan_bump_names_the_quest_file_for_a_missing_chapters_key(tmp_path: Path) -> None:
    root = _copy_data(tmp_path)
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
    root = _copy_data(tmp_path)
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
    root = _copy_data(tmp_path)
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
    root = _copy_data(tmp_path)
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
    root = _copy_data(tmp_path)
    current = resolve_quest_chapter(
        _SOURCE, quest_for_character_uid(_SOURCE, ACTIVE_CHARACTER_UID), ACTIVE_CH1_UID
    )
    opening = {"text": "다시 만나서 반가워요.", "audioRef": "5c679de1-1360-433d-9f4d-6a0ca382df6b"}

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
    assert reissued.definition.opening.audio_ref == opening["audioRef"]


def test_opening_bump_rejects_a_malformed_opening_or_unknown_chapter(tmp_path: Path) -> None:
    root = _copy_data(tmp_path)
    with pytest.raises(ContentBumpError, match="exactly text and audioRef"):
        plan_bump(root, openings={ACTIVE_CH1: {"text": "x"}})
    with pytest.raises(ContentBumpError, match="not bound by any active quest"):
        plan_bump(root, openings={"NO_SUCH_CHAPTER": {"text": "x", "audioRef": None}})


@pytest.mark.parametrize(
    "audio_ref",
    [
        # 옛 배치의 객체 키 — 파서는 읽지만 저작은 막는다
        "api-svc/characters/2/openings/stage-1.mp3",
        "chat/openings/ch1/r2.mp3",
        "3DA9908E-7876-4FCA-A515-DAFD50A459AF",
        "https://cdn.example.test/x.mp3",
        42,
    ],
)
def test_opening_bump_accepts_only_voice_svc_opening_asset_uuids(tmp_path: Path, audio_ref) -> None:
    """새 첫 마디의 음성 참조는 voice-svc 오프닝 자산 UUID 뿐이다 — 여기가 유일한 저작 입구다."""
    root = _copy_data(tmp_path)
    with pytest.raises(ContentBumpError, match="voice-svc opening asset UUID"):
        plan_bump(root, openings={ACTIVE_CH1: {"text": "x", "audioRef": audio_ref}})
