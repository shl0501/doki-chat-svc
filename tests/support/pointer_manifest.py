"""현행 v1/v2를 읽고 과거 ko-only fixture를 명시적으로 구성한다."""

from __future__ import annotations

import json
from pathlib import Path

from relationship_quest_chat.adapters.content.file_source import existing_pointer_manifests


def ko_manifest(data_dir: Path) -> dict:
    paths = existing_pointer_manifests(data_dir)
    if len(paths) != 1:
        raise ValueError("expected one pointer manifest")
    manifest = json.loads(paths[0].read_text(encoding="utf-8"))
    return {
        "schemaVersion": "content-pointer-manifest-v1",
        "pointers": [
            {key: value for key, value in item.items() if key != "locale"}
            for item in manifest["pointers"]
            if item.get("locale", "ko") == "ko"
        ],
    }


def materialize_ko_v1(data_dir: Path) -> None:
    manifest = ko_manifest(data_dir)
    for path in existing_pointer_manifests(data_dir):
        path.unlink()
    (data_dir / "pointers" / "content-pointers-v1.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def load_ko_tree(data_dir: Path):
    """과거 ko-only 릴리스 회귀 테스트의 명시적 입력."""
    from dataclasses import replace

    from relationship_quest_chat.content_cli.loader import load_data_tree

    tree = load_data_tree(data_dir)
    return replace(
        tree,
        pointers=tuple(p for p in tree.pointers if p[2] == "ko"),
        retired_pointers=tuple(p for p in tree.retired_pointers if p[2] == "ko"),
    )
