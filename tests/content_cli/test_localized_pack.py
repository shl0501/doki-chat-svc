"""새 locale 팩의 실제 파일 등록과 실패 원자성."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from relationship_quest_chat.adapters.content.file_source import KIND_DIRECTORIES
from relationship_quest_chat.content_cli.bump import (
    ContentBumpError,
    apply_bump,
    plan_localized_pack,
)
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.content_cli.publish import (
    locale_incomplete_characters,
    shared_default_locale_assets,
    structural_mismatch_chapters,
)
from relationship_quest_chat.domain.content.aggregates import (
    CompiledReleaseChapter,
    GenerationModelConfigSelection,
)
from tests.support.content import ACTIVE_CHARACTER_UID
from tests.support.legacy_release import copy_data_tree
from tests.support.paths import DATA_DIR


def _pack():
    tree = load_data_tree(DATA_DIR)
    release = AggregateCompiler(DATA_DIR).compile(tree, GenerationModelConfigSelection.defaults())
    wanted = set()
    generations = {
        m.generation_profile_revision
        for m in release.memberships
        if isinstance(m, CompiledReleaseChapter) and m.locale == "en"
    }
    for uid, locales in release.locales_by_character().items():
        if "en" in locales:
            wanted.update(release.character(uid, locale="en").sources)
    for member in release.memberships:
        if isinstance(member, CompiledReleaseChapter) and member.locale == "en":
            wanted.update(release.chapter(member.chapter_uid, locale="en").sources)
    for generation in release.generation_profiles:
        if generation.revision in generations:
            wanted.update(generation.sources)
    return {
        "definitions": [
            {"kind": d.kind, "revision": d.revision, "payload": d.payload}
            for d in tree.definitions
            if (d.kind, d.revision) in wanted and d.payload.get("locale") == "en"
        ]
    }


def _uninstalled_tree(tmp_path, pack):
    root = copy_data_tree(tmp_path)
    # 과거 EN quest도 공유 persona를 참조하므로 EN 자산 전체가 없는 설치 전 트리를 만든다.
    for definition in load_data_tree(root).definitions:
        if definition.payload.get("locale") == "en":
            (root / KIND_DIRECTORIES[definition.kind] / (definition.revision + ".json")).unlink()
    return root


def test_localized_pack_promotes_v1_preserving_ko_and_passes_release_gates(tmp_path):
    pack = _pack()
    root = _uninstalled_tree(tmp_path, pack)
    before = json.loads((root / "pointers/content-pointers-v1.json").read_text())
    apply_bump(plan_localized_pack(root, pack, locale="en"), root)
    after = json.loads((root / "pointers/content-pointers-v2.json").read_text())
    assert [
        {k: v for k, v in e.items() if k != "locale"}
        for e in after["pointers"]
        if e["locale"] == "ko"
    ] == before["pointers"]
    release = AggregateCompiler(root).compile(
        load_data_tree(root), GenerationModelConfigSelection.defaults()
    )
    assert release.locales_by_character()[ACTIVE_CHARACTER_UID] == ("en", "ko")
    assert not locale_incomplete_characters(
        [m for m in release.memberships if isinstance(m, CompiledReleaseChapter)]
    )
    assert not shared_default_locale_assets(release)
    assert not structural_mismatch_chapters(release)


def test_invalid_pack_leaves_pointer_and_new_files_untouched(tmp_path):
    pack = deepcopy(_pack())
    root = _uninstalled_tree(tmp_path, pack)
    manifest = root / "pointers/content-pointers-v1.json"
    before = manifest.read_bytes()
    quest = next(e for e in pack["definitions"] if e["kind"] == "quest")
    quest["payload"]["personaRevision"] = "missing-persona-r1"
    plan = plan_localized_pack(root, pack, locale="en")
    with pytest.raises(ContentBumpError, match="does not validate"):
        apply_bump(plan, root)
    assert manifest.read_bytes() == before
    assert all(not w.path.exists() for w in plan.writes)


def test_pack_rejects_path_escape_and_wrong_locale(tmp_path):
    pack = deepcopy(_pack())
    pack["definitions"][0]["revision"] = "../escape"
    with pytest.raises(ContentBumpError, match="revision name"):
        plan_localized_pack(tmp_path, pack, locale="en")
    pack = deepcopy(_pack())
    pack["definitions"][0]["payload"]["locale"] = "ja"
    with pytest.raises(ContentBumpError, match="declare locale en"):
        plan_localized_pack(tmp_path, pack, locale="en")


def test_declared_asset_locale_cannot_be_relabelled_by_manifest(tmp_path):
    import shutil

    from relationship_quest_chat.content_cli.compiler import AggregateCompileError

    root = tmp_path / "data"
    shutil.copytree(DATA_DIR, root)
    pack = _pack()
    frame = next(item for item in pack["definitions"] if item["kind"] == "prompt_frame")
    path = root / "prompt_frames" / (frame["revision"] + ".json")
    payload = json.loads(path.read_text())
    payload["locale"] = "ja"
    path.write_text(json.dumps(payload, ensure_ascii=False))
    with pytest.raises(AggregateCompileError, match="locale mismatch"):
        AggregateCompiler(root).compile(
            load_data_tree(root), GenerationModelConfigSelection.defaults()
        )
