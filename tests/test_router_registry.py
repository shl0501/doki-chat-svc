import pytest

from relationship_quest_chat.domain.chapter.contract import TerminalActionType
from relationship_quest_chat.domain.chapter.mutual_interest_router import (
    MUTUAL_INTEREST_ROUTER_VERSION,
)
from relationship_quest_chat.domain.chapter.proposal_router import ProposalRoute
from relationship_quest_chat.domain.chapter.router_registry import router_for


def test_first_meeting_router_registered() -> None:
    router = router_for(TerminalActionType.USER_PROPOSE_ACTIVITY)
    decision = router.route("다음에 같이 뮤지컬 보러 가실래요?")
    assert decision.route is ProposalRoute.FINAL_PROPOSAL


def test_mutual_interest_router_registered() -> None:
    router = router_for(TerminalActionType.USER_CONFIRM_MUTUAL_INTEREST)
    assert router.version == MUTUAL_INTEREST_ROUTER_VERSION
    decision = router.route(
        "서윤 씨, 저 오늘 확실해졌어요. 서윤 씨한테 마음이 가요. 우리 더 자주 봐요."
    )
    assert decision.route is ProposalRoute.FINAL_PROPOSAL


def test_router_for_raises_key_error_when_action_is_unregistered() -> None:
    with pytest.raises(KeyError):
        router_for(TerminalActionType.USER_CONFESS)
