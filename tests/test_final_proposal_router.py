from __future__ import annotations

import pytest

from relationship_quest_chat.domain.chapter.proposal_router import (
    FinalProposalRouter,
    ProposalRoute,
)
from relationship_quest_chat.domain.objective.models import ObjectiveActivity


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
        "뮤지컬 좋아하세요?",
        "다음에 볼 만한 뮤지컬 추천해 주세요.",
        "언젠가 같이 보면 좋겠네요.",
        "친구가 다음에 같이 뮤지컬 보러 가자고 했어요.",
        "저는 뮤지컬보다 연극을 더 좋아해요.",
    ],
)
def test_router_keeps_questions_mentions_and_wishes_as_normal_chat(message: str) -> None:
    decision = FinalProposalRouter().route(message)

    assert decision.route is ProposalRoute.NORMAL_CHAT
    assert decision.activity is None
    assert decision.evidence is None
