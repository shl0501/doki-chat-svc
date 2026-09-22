"""Legacy slug-keyed release materialisation for bump/release tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from tests.support.active_content import active_quest_revision_by_slug, quest_revisions_after
from tests.support.content import ACTIVE_CHARACTER_UID_STRINGS as ACTIVE_CHARACTER_UID_STRINGS
from tests.support.paths import DATA_DIR

# slug → (레거시 slug-key 릴리스의 quest, 지금 활성인 UID-key quest). 활성 쪽은 pin 하지 않는다.
LEGACY_ACTIVE_QUESTS = {
    slug: (legacy, active_quest_revision_by_slug(slug))
    for slug, legacy in {
        "lee-seoyeon": "lee-seoyeon-quest-v4",
        "lee-haeun": "lee-haeun-quest-v4",
        "han-somin": "han-somin-quest-v4",
        "park-sera": "park-sera-quest-v5",
        "seo-jian": "seo-jian-quest-v5",
    }.items()
}


def copy_data_tree(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    shutil.copytree(DATA_DIR, root, ignore=shutil.ignore_patterns("evaluation", "evaluators"))
    from tests.support.pointer_manifest import materialize_ko_v1

    materialize_ko_v1(root)
    return root


def materialize_legacy_slug_release(tmp_path: Path) -> Path:
    root = copy_data_tree(tmp_path)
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
        for superseded in quest_revisions_after(slug, legacy_revision):
            if superseded != generated_revision:
                (root / "quests" / f"{superseded}.json").unlink()
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return root
