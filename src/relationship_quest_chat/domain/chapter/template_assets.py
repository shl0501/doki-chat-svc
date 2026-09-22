from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from relationship_quest_chat.domain.content.locale_field import without_locale

_CHAPTER_ASSET_REQUIRED_FIELDS = frozenset(
    {"chapterAssetId", "chapterId", "sceneFacts", "relationshipCanon", "activityCandidates"}
)
#: 선택 필드 — 기존에 발행된 revision payload(파일·DB 컴파일본)가 이 필드 없이도 그대로
#: 파싱되어야 하므로 필수 집합에 넣지 않는다. 행동 제약을 장면 상태 서술과 분리해
#: 프롬프트에서 별도 블록으로 렌더하기 위한 자리다.
_CHAPTER_ASSET_OPTIONAL_FIELDS = frozenset({"sceneBoundaries"})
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
    chapter_key: str
    scene_facts: tuple[str, ...]
    relationship_canon: tuple[str, ...]
    activity_candidates: tuple[ActivityCandidate, ...]
    #: 장면 안에서 캐릭터가 지키는 행동 제약. `scene_facts`(세계 상태 서술)와 인식적
    #: 역할이 달라 칸을 나눈다 — 렌더러가 이 튜플을 [SCENE_BOUNDARIES] 블록으로 뭉쳐
    #: 내야 제약의 구속력이 사실 서술 사이에서 희석되지 않는다.
    scene_boundaries: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.chapter_asset_id.strip() or not self.chapter_key.strip():
            raise ValueError("chapter asset identity fields must not be empty")
        default_count = sum(1 for candidate in self.activity_candidates if candidate.is_default)
        if self.activity_candidates and default_count != 1:
            raise ValueError(
                "chapter assets with activity candidates require exactly one default candidate"
            )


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
    payload = without_locale(payload)

    assets = _parse_chapter_assets(payload)
    if key != assets.chapter_asset_id:
        raise ValueError(
            f"chapter asset key {key!r} differs from chapterAssetId "
            f"{assets.chapter_asset_id!r}"
        )
    return assets


def _parse_chapter_assets(payload: dict[str, Any]) -> ChapterPromptAssets:
    actual = frozenset(payload)
    allowed = _CHAPTER_ASSET_REQUIRED_FIELDS | _CHAPTER_ASSET_OPTIONAL_FIELDS
    if not (_CHAPTER_ASSET_REQUIRED_FIELDS <= actual <= allowed):
        missing = sorted(_CHAPTER_ASSET_REQUIRED_FIELDS - actual)
        unknown = sorted(actual - allowed)
        raise ValueError(f"chapter asset fields differ; missing={missing}, unknown={unknown}")
    activity_candidates = tuple(
        _parse_activity_candidate(raw) for raw in payload["activityCandidates"]
    )
    return ChapterPromptAssets(
        chapter_asset_id=payload["chapterAssetId"],
        chapter_key=payload["chapterId"],
        scene_facts=tuple(payload["sceneFacts"]),
        scene_boundaries=tuple(payload.get("sceneBoundaries", ())),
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
    "parse_chapter_assets",
]
