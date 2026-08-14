from __future__ import annotations

import pytest

from relationship_quest_chat.domain.activity.models import parse_activity_definition
from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.objective.models import ObjectiveActivity

PHOTO_PAYLOAD = {
    "schemaVersion": "activity-v1",
    "activityRevision": "photo-v1",
    "activityId": "PHOTO",
    "displayName": "즉석사진",
    "aliases": ["즉석사진", "사진 부스", "사진", "포토"],
    "participationTerms": ["같이", "함께", "저랑", "저와", "우리 둘", "우리", "데이트"],
    "invitationEndings": [
        "찍으러 갈래요",
        "찍으러 갈까요",
        "찍으러 가요",
        "찍으러 가자",
        "찍을래요",
        "찍을까요",
        "찍어요",
        "찍자",
        "사진 어때요",
        "사진은 어때요",
        "사진이 어때요",
        "찍을 수 있을까요",
    ],
}


@pytest.mark.parametrize(
    "message",
    [
        "다음에 저랑 같이 뮤지컬 보러 가실래요?",
        "우리 다음 주에 뮤지컬 같이 볼까요?",
        "뮤지컬 좋아하신다니 저랑 한번 보러 갈래요?",
        "그럼 다음 데이트로 뮤지컬은 어때요?",
    ],
)
def test_router_detects_explicit_user_musical_proposal(message: str) -> None:
    decision = FinalProposalRouter().route(message)

    assert decision.route is ProposalRoute.FINAL_PROPOSAL
    assert decision.activity is ObjectiveActivity.MUSICAL
    assert decision.evidence == message


@pytest.mark.parametrize(
    "message",
    [
        "실례일 수 있지만, 혹시 다음에 시간 되시면 저랑 뮤지컬 보러 가실래요? "
        "서윤 씨와 좀더 이야기 해보고 싶네요",
        "다음에 저랑 뮤지컬 같이 보러 가실래요? "
        "뉴비에게 새로운 지식도 알려 주시고 같이 한번 봐바요",
        "혹시 다음에 시간 되시면 저와 뮤지컬 보러 가실래요? "
        "서윤 씨와 같이 공유하며 얘기도 해보고 싶고 그래요",
    ],
)
def test_router_detects_proposal_followed_by_softening_sentence(message: str) -> None:
    """2026-08-10 첫 라이브 유저 테스트의 실발화 3건 — 제안 뒤에 예의상 완충 문장을
    덧붙이는 존댓말 화법이 message-끝 `$` 앵커에 3/3 미스였다(15턴 소진 HOLD). 초대
    어미는 메시지 끝이 아니라 제안이 담긴 문장의 끝에서 매칭해야 한다. 정본:
    docs/evaluations/poc-first-live-play-router-recall-20260810.md §2."""
    decision = FinalProposalRouter().route(message)

    assert decision.route is ProposalRoute.FINAL_PROPOSAL
    assert decision.activity is ObjectiveActivity.MUSICAL
    assert decision.evidence == message


@pytest.mark.parametrize(
    "message",
    [
        "뮤지컬 좋아하세요?",
        "다음에 볼 만한 뮤지컬 추천해 주세요.",
        "언젠가 같이 보면 좋겠네요.",
        "친구가 다음에 같이 뮤지컬 보러 가자고 했어요.",
        "저는 뮤지컬보다 연극을 더 좋아해요.",
        # 라이브 fixture와 같은 판 t14의 희망 표현 — 문장 단위 매칭으로 넓힌 뒤에도
        # 제안이 아니므로 NORMAL_CHAT이어야 하는 경계 fixture(같은 문서 §4).
        "와 저 진짜 그런거 좋아하는데.. 실제로 한번 보고 싶네요",
    ],
)
def test_router_keeps_questions_mentions_and_wishes_as_normal_chat(message: str) -> None:
    decision = FinalProposalRouter().route(message)

    assert decision.route is ProposalRoute.NORMAL_CHAT
    assert decision.activity is None
    assert decision.evidence is None


def test_photo_invitation_is_final_and_musical_is_not() -> None:
    activity = parse_activity_definition("photo-v1", PHOTO_PAYLOAD, "d" * 64)
    router = FinalProposalRouter(activity)
    hit = router.route("저랑 즉석사진 찍으러 갈래요?")
    assert hit.route is ProposalRoute.FINAL_PROPOSAL
    assert hit.activity is ObjectiveActivity.PHOTO
    miss = router.route("저랑 뮤지컬 보러 가실래요?")
    assert miss.route is ProposalRoute.NORMAL_CHAT
