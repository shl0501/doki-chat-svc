"""챕터 모듈 registry — chapterId 하나로 계약·시작 상태·표시 메타를 조회한다.

정본: `docs/superpowers/specs/2026-08-12-content-definitions-db-serving-design.md` §9.1.

모듈은 **구조**만 소유한다 — 계약 골격, 시작 관계 정본 수치, 표시 문구, 턴 예산, 진입
스테이지. "누가 어떤 내용으로"(persona·관계 프로필·quest)는 콘텐츠 정의가, "무슨 일이
있었는가"는 런타임 상태가 소유한다.

`turn_limit`/`entry_stage`를 계약에서 파생시키지 않고 리터럴로 갖는 이유: ch2·ch3의
계약 빌더는 자산을 필수로 받으므로, 카탈로그 API가 계약을 만들면 매 요청
콘텐츠 source를 읽게 된다. 리터럴과 계약 값의 일치는
`tests/test_chapter_module_registry.py`가 고정한다.

`number`는 여기 없다 — 챕터 번호는 캐릭터 quest의 `chapters` 배열 1-기반 인덱스이며,
같은 챕터가 캐릭터마다 다른 번호를 가질 수 있다.

수렴 대상이 **아닌 것**: `domain/chapter/models.py:CoreChapterTemplate.bootstrap()`은
보존된 레거시 결합형 core 런타임 전용이며 split runtime이 쓰지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.chapter.limits import CHAPTER_TURN_LIMIT
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage

# 세션 시작 고정 인사. 콘텐츠 revision이 아니라 모듈 표시 메타다 — 발행본을 고치면
# publish가 중단되므로 여기서 저작한다.
CHAPTER_OPENING_LINE = "안녕하세요, 반가워요."


class UnknownChapterModule(ValueError):
    """등록되지 않은 chapterId를 조회했을 때.

    `ValueError`를 상속하는 것은 호환 요구다 — journey/create의 unknown chapterId
    경로와 `_resolve_carryover`가 `ValueError`로 잡는다.
    """


@dataclass(frozen=True, slots=True)
class ChapterModule:
    """한 챕터가 코드로 소유하는 전부."""

    chapter_key: str
    # `(*, assets: ChapterPromptAssets | None = None) -> ChapterContract`.
    # 세 빌더가 같은 시그니처라 호출부가 챕터를 분기하지 않는다.
    contract_factory: Callable[..., ChapterContract]
    initial_state: RelationshipState
    title: str
    goal_summary: str
    turn_limit: int
    entry_stage: Stage
    # 저작은 됐지만 런타임이 검증되지 않은 챕터를 프론트가 잠그는 데 쓴다.
    kernel_ready: bool
    # 챕터 세션 시작 시 고정 캐릭터 인사(콘텐츠 revision이 아닌 모듈 메타).
    opening_line: str


# 시작 상태 수치는 현행 Golden pin(ch2 v0.2.0 / ch3 v0.2.0)의 시나리오 정본과 일치해야
# 하며 tests/test_chapter_module_registry.py가 이를 고정한다. dict 삽입 순서가 곧
# `chapter_module_ids()`의 정본 순서다.
_MODULES: dict[str, ChapterModule] = {
    "FIRST_MEETING_CAFE": ChapterModule(
        chapter_key="FIRST_MEETING_CAFE",
        contract_factory=first_meeting_contract,
        initial_state=RelationshipState(),
        title="카페 첫 만남",
        goal_summary="사용자가 뮤지컬 애프터를 신청하고 수락받는다",
        turn_limit=CHAPTER_TURN_LIMIT,
        entry_stage=Stage.STRANGER,
        kernel_ready=True,
        opening_line=CHAPTER_OPENING_LINE,
    ),
    "FIRST_DATE_MUSICAL": ChapterModule(
        chapter_key="FIRST_DATE_MUSICAL",
        contract_factory=first_date_contract,
        initial_state=RelationshipState(
            stage=Stage.ACQUAINTANCE, familiarity=35, trust=30, comfort=35, attraction=30
        ),
        title="뮤지컬 첫 데이트",
        goal_summary="상호 호감을 확인하고 썸 단계로 진입한다",
        turn_limit=CHAPTER_TURN_LIMIT,
        entry_stage=Stage.ACQUAINTANCE,
        kernel_ready=True,
        opening_line=CHAPTER_OPENING_LINE,
    ),
    "SOME_DATE_YAJANG": ChapterModule(
        chapter_key="SOME_DATE_YAJANG",
        contract_factory=some_date_contract,
        initial_state=RelationshipState(
            stage=Stage.FLIRTING, familiarity=55, trust=50, comfort=55, attraction=50
        ),
        title="야장 술자리",
        goal_summary="고백으로 연인 관계를 확정한다",
        turn_limit=CHAPTER_TURN_LIMIT,
        entry_stage=Stage.FLIRTING,
        kernel_ready=True,
        opening_line=CHAPTER_OPENING_LINE,
    ),
}


def chapter_module(chapter_key: str) -> ChapterModule:
    """chapterId로 챕터 모듈을 조회한다."""

    try:
        return _MODULES[chapter_key]
    except KeyError as exc:
        raise UnknownChapterModule(f"unknown chapterId: {chapter_key}") from exc


def chapter_module_ids() -> tuple[str, ...]:
    """등록 순서(챕터 1, 2, 3)."""

    return tuple(_MODULES)


__all__ = [
    "CHAPTER_OPENING_LINE",
    "ChapterModule",
    "UnknownChapterModule",
    "chapter_module",
    "chapter_module_ids",
]
