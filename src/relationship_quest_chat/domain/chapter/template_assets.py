from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_DEFAULT_CHAPTER_ASSET_DIRECTORY = Path(__file__).resolve().parents[4] / "data" / "chapters"

_CHAPTER_ASSET_FIELDS = frozenset(
    {"chapterAssetId", "chapterId", "sceneFacts", "relationshipCanon", "activityCandidates"}
)
_ACTIVITY_CANDIDATE_FIELDS = frozenset({"candidateId", "title", "canon", "isDefault"})


@dataclass(frozen=True, slots=True)
class ActivityCandidate:
    candidate_id: str
    title: str
    canon: str
    is_default: bool

    def __post_init__(self) -> None:
        if not self.candidate_id.strip() or not self.title.strip() or not self.canon.strip():
            raise ValueError("activity candidate identity and canon must not be empty")


@dataclass(frozen=True, slots=True)
class ChapterPromptAssets:
    """Chapter-owned prompt content the compiler renders instead of hardcoding a chapter."""

    chapter_asset_id: str
    chapter_id: str
    scene_facts: tuple[str, ...]
    relationship_canon: tuple[str, ...]
    activity_candidates: tuple[ActivityCandidate, ...]

    def __post_init__(self) -> None:
        if not self.chapter_asset_id.strip() or not self.chapter_id.strip():
            raise ValueError("chapter asset identity fields must not be empty")
        default_count = sum(1 for candidate in self.activity_candidates if candidate.is_default)
        if self.activity_candidates and default_count != 1:
            raise ValueError(
                "chapter assets with activity candidates require exactly one default candidate"
            )


def load_chapter_assets(
    chapter_id: str, *, directory: Path = _DEFAULT_CHAPTER_ASSET_DIRECTORY
) -> ChapterPromptAssets:
    """Resolve the versioned chapter asset file whose `chapterId` matches `chapter_id`.

    The compiler never hardcodes an asset filename; it looks the file up by the stable
    chapter identifier so a new chapter (or a new asset version for an existing chapter)
    only requires adding a JSON file under `directory`, not touching this loader.
    """

    if not chapter_id.strip():
        raise ValueError("chapter_id must not be empty")
    matches = [
        path for path in sorted(directory.glob("*.json")) if _chapter_id_of(path) == chapter_id
    ]
    if not matches:
        raise ValueError(
            f"no chapter asset file found for chapter_id={chapter_id!r} in {directory}"
        )
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise ValueError(
            f"multiple chapter asset files found for chapter_id={chapter_id!r}: {names}"
        )
    payload, _ = _load_json(matches[0])
    return _parse_chapter_assets(payload)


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


def parse_chapter_assets(
    key: str, payload: dict[str, Any], digest: str
) -> ChapterPromptAssets:
    """`(key, payload, digest)` 순수 파서 — 파일 source든 DB source든 같은 스펙을 만든다.

    `key`는 파일 adapter에서는 payload의 `chapterAssetId`, DB adapter에서는
    `(kind, revision)`의 revision이다. 둘의 일치를 여기서 검증하는 이유는 이것이 DB
    경로에서 revision 오타를 잡는 유일한 방어선이기 때문이다(설계 §8.1·§14-4).

    `digest`는 다른 kind의 파서와 시그니처를 맞추기 위해 받되 스펙에 싣지 않는다 —
    `ChapterPromptAssets`에 `source_digest` 필드가 없고, 이 kind의 digest 동일성은
    포트 반환값 레벨에서만 비교한다(설계 §5.2).
    """

    assets = _parse_chapter_assets(payload)
    if key != assets.chapter_asset_id:
        raise ValueError(
            f"chapter asset key {key!r} differs from chapterAssetId "
            f"{assets.chapter_asset_id!r}"
        )
    return assets


def _parse_chapter_assets(payload: dict[str, Any]) -> ChapterPromptAssets:
    actual = frozenset(payload)
    if actual != _CHAPTER_ASSET_FIELDS:
        missing = sorted(_CHAPTER_ASSET_FIELDS - actual)
        unknown = sorted(actual - _CHAPTER_ASSET_FIELDS)
        raise ValueError(f"chapter asset fields differ; missing={missing}, unknown={unknown}")
    activity_candidates = tuple(
        _parse_activity_candidate(raw) for raw in payload["activityCandidates"]
    )
    return ChapterPromptAssets(
        chapter_asset_id=payload["chapterAssetId"],
        chapter_id=payload["chapterId"],
        scene_facts=tuple(payload["sceneFacts"]),
        relationship_canon=tuple(payload["relationshipCanon"]),
        activity_candidates=activity_candidates,
    )


def _parse_activity_candidate(raw: object) -> ActivityCandidate:
    if not isinstance(raw, dict):
        raise ValueError("activity candidate must be an object")
    actual = frozenset(raw)
    if actual != _ACTIVITY_CANDIDATE_FIELDS:
        missing = sorted(_ACTIVITY_CANDIDATE_FIELDS - actual)
        unknown = sorted(actual - _ACTIVITY_CANDIDATE_FIELDS)
        raise ValueError(f"activity candidate fields differ; missing={missing}, unknown={unknown}")
    return ActivityCandidate(
        candidate_id=raw["candidateId"],
        title=raw["title"],
        canon=raw["canon"],
        is_default=bool(raw["isDefault"]),
    )


__all__ = [
    "ActivityCandidate",
    "ChapterPromptAssets",
    "load_chapter_assets",
    "parse_chapter_assets",
]
