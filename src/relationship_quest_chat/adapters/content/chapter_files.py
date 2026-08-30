"""File-backed chapter asset loader. Domain keeps only the pure parser."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from relationship_quest_chat.domain.chapter.template_assets import (
    ChapterPromptAssets,
    parse_chapter_assets,
)

_DEFAULT_CHAPTER_ASSET_DIRECTORY = Path(__file__).resolve().parents[4] / "data" / "chapters"


def load_chapter_assets(
    chapter_key: str, *, directory: Path = _DEFAULT_CHAPTER_ASSET_DIRECTORY
) -> ChapterPromptAssets:
    """Resolve the versioned chapter asset file whose `chapterId` matches `chapter_key`.

    The loader never hardcodes an asset filename; it looks the file up by the stable
    chapter identifier so a new chapter (or a new asset version for an existing chapter)
    only requires adding a JSON file under `directory`, not touching this loader.
    """

    if not chapter_key.strip():
        raise ValueError("chapter_key must not be empty")
    matches = [
        path for path in sorted(directory.glob("*.json")) if _chapter_id_of(path) == chapter_key
    ]
    if not matches:
        raise ValueError(
            f"no chapter asset file found for chapter_key={chapter_key!r} in {directory}"
        )
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise ValueError(
            f"multiple chapter asset files found for chapter_key={chapter_key!r}: {names}"
        )
    payload, digest = _load_json(matches[0])
    key = payload.get("chapterAssetId")
    return parse_chapter_assets(key if isinstance(key, str) else "", payload, digest)


def _chapter_id_of(path: Path) -> str | None:
    payload, _ = _load_json(path)
    value = payload.get("chapterId")
    return value if isinstance(value, str) else None


def _load_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError(f"chapter asset root must be an object: {path}")
    return payload, hashlib.sha256(raw).hexdigest()


__all__ = ["load_chapter_assets"]
