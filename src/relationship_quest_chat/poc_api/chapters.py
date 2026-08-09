"""POC chapter catalog — contract, canonical start state, display meta per chapter."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from relationship_quest_chat.domain.chapter.contract import (
    ChapterContract,
    first_date_contract,
    first_meeting_contract,
    some_date_contract,
)
from relationship_quest_chat.domain.relationship.models import RelationshipState, Stage


@dataclass(frozen=True, slots=True)
class PocChapterSpec:
    chapter_id: str
    contract_factory: Callable[[], ChapterContract]
    initial_state: RelationshipState
    title: str
    goal_summary: str


# 시작 상태 수치는 현행 Golden pin(ch2 v0.2.0 / ch3 v0.2.0)의 시나리오 정본과
# 일치해야 하며 tests/test_poc_chapter_catalog.py가 이를 고정한다.
CHAPTERS: dict[str, PocChapterSpec] = {
    "FIRST_MEETING_CAFE": PocChapterSpec(
        chapter_id="FIRST_MEETING_CAFE",
        contract_factory=first_meeting_contract,
        initial_state=RelationshipState(),
        title="카페 첫 만남",
        goal_summary="사용자가 뮤지컬 애프터를 신청하고 수락받는다",
    ),
    "FIRST_DATE_MUSICAL": PocChapterSpec(
        chapter_id="FIRST_DATE_MUSICAL",
        contract_factory=first_date_contract,
        initial_state=RelationshipState(
            stage=Stage.ACQUAINTANCE, familiarity=35, trust=30, comfort=35, attraction=30
        ),
        title="뮤지컬 첫 데이트",
        goal_summary="상호 호감을 확인하고 썸 단계로 진입한다",
    ),
    "SOME_DATE_YAJANG": PocChapterSpec(
        chapter_id="SOME_DATE_YAJANG",
        contract_factory=some_date_contract,
        initial_state=RelationshipState(
            stage=Stage.FLIRTING, familiarity=55, trust=50, comfort=55, attraction=50
        ),
        title="야장 술자리",
        goal_summary="고백으로 연인 관계를 확정한다",
    ),
}


def chapter_spec(chapter_id: str) -> PocChapterSpec:
    try:
        return CHAPTERS[chapter_id]
    except KeyError as exc:
        raise ValueError(f"unknown chapterId: {chapter_id}") from exc
